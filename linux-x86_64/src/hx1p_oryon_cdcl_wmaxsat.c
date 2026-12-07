#include "hx1p_cpu.h"

#include <stdlib.h>
#include <string.h>

/* r2 layout. Clause ids 1..hard_entries reference the shared, read-only formula literals;
   ids above hard_entries are learned clauses whose literals live in a per-worker pool.
   Watched literals are tracked by position, so original literal arrays are never reordered. */
typedef struct {
    uint32_t base;
    uint32_t size;
    uint32_t positions[2];
    uint32_t links[2];
} clause_t;

#define LUBY_UNIT 128u
/* Ablation switches for research builds only. Both default to 0, which is the r2.1 behavior. */
#ifndef HX1P_ABLATE_NO_RESTART
#define HX1P_ABLATE_NO_RESTART 0
#endif
#ifndef HX1P_ABLATE_NO_REDUCE
#define HX1P_ABLATE_NO_REDUCE 0
#endif
#define KEEP_GLUE 2u
#define CLAUSE_DECAY (1.0 / 0.999)

typedef struct {
    hx1p_arena_t *arena;
    const hx1p_wcnf_t *formula;
    hx1p_search_result_t result;
    clause_t *clauses;
    uint32_t clause_count;
    uint32_t clause_limit;
    uint32_t hard_entries;
    bool reduce_enabled;
    int32_t *pool;
    size_t pool_used;
    size_t pool_capacity;
    float *clause_activity;   /* learned ordinal (id - hard_entries - 1) */
    uint32_t *glue;
    uint64_t *sort_keys;
    uint32_t *remap;
    double clause_step;
    uint32_t *level_stamp;
    uint32_t stamp;
    uint32_t *watch_heads;
    int8_t *values;
    int8_t *phases;
    bool pin_phases;
    int8_t *marks;
    uint32_t *levels;
    uint32_t *reasons;
    double *activity;
    double activity_step;
    uint32_t *heap;
    uint32_t *positions;
    uint32_t heap_size;
    int32_t *trail;
    uint32_t trail_size;
    uint32_t propagated;
    uint32_t *decisions;
    uint32_t depth;
    int32_t *scratch;
    int32_t *learned;
    int8_t *hint;
    const hx1p_soft_index_t *soft;
    uint32_t *nonfalse;       /* per soft ordinal: literals not currently false */
    hx1p_u128_t falsified;    /* exact weight of soft clauses with every literal false */
} solver_t;

static size_t lit_index(int32_t lit)
{
    return 2 * (size_t)hx1p_var(lit) + (lit < 0 ? 1u : 0u);
}

static hx1p_u128_t cost_sub(hx1p_u128_t a, uint64_t value)
{
    uint64_t borrow = a.lo < value ? 1u : 0u;
    return (hx1p_u128_t){a.lo - value, a.hi - borrow};
}

static const int32_t *lits(const solver_t *s, uint32_t id)
{
    const clause_t *row = &s->clauses[id];
    return id <= s->hard_entries ? s->formula->literals + row->base : s->pool + row->base;
}

static bool higher(const solver_t *s, uint32_t a, uint32_t b)
{
    return s->activity[a] > s->activity[b] || (s->activity[a] == s->activity[b] && a < b);
}

static void swap_heap(solver_t *s, uint32_t a, uint32_t b)
{
    uint32_t tmp = s->heap[a];
    s->heap[a] = s->heap[b];
    s->heap[b] = tmp;
    s->positions[s->heap[a]] = a;
    s->positions[s->heap[b]] = b;
}

static void sift_up(solver_t *s, uint32_t index)
{
    while (index > 1 && higher(s, s->heap[index], s->heap[index / 2])) {
        swap_heap(s, index, index / 2);
        index /= 2;
    }
}

static void sift_down(solver_t *s, uint32_t index)
{
    while (index <= s->heap_size / 2) {
        uint32_t child = index * 2;
        if (child < s->heap_size && higher(s, s->heap[child + 1], s->heap[child])) {
            ++child;
        }
        if (!higher(s, s->heap[child], s->heap[index])) {
            break;
        }
        swap_heap(s, index, child);
        index = child;
    }
}

static void soft_falsify(solver_t *s, int32_t false_literal)
{
    const size_t index = lit_index(false_literal);
    for (uint32_t k = s->soft->heads[index]; k < s->soft->heads[index + 1]; ++k) {
        const uint32_t c = s->soft->occ[k];
        if (--s->nonfalse[c] == 0) {
            /* The parser already checks that the total possible cost fits. */
            (void)hx1p_cost_add(s->falsified, s->formula->rows[s->soft->rows[c]].weight, &s->falsified);
        }
    }
}

static void soft_restore(solver_t *s, int32_t false_literal)
{
    const size_t index = lit_index(false_literal);
    for (uint32_t k = s->soft->heads[index]; k < s->soft->heads[index + 1]; ++k) {
        const uint32_t c = s->soft->occ[k];
        if (s->nonfalse[c]++ == 0) {
            s->falsified = cost_sub(s->falsified, s->formula->rows[s->soft->rows[c]].weight);
        }
    }
}

static void assign(solver_t *s, int32_t lit, uint32_t reason)
{
    uint32_t var = hx1p_var(lit);
    uint32_t index = s->positions[var];
    swap_heap(s, index, s->heap_size);
    --s->heap_size;
    s->positions[var] = 0;
    if (index <= s->heap_size) {
        uint32_t replacement = s->heap[index];
        sift_up(s, index);
        sift_down(s, s->positions[replacement]);
    }
    s->values[var] = lit > 0 ? 1 : -1;
    if (!s->pin_phases) {
        s->phases[var] = s->values[var];
    }
    s->levels[var] = s->depth;
    s->reasons[var] = reason;
    s->trail[s->trail_size++] = lit;
    soft_falsify(s, -lit);
}

static void backtrack(solver_t *s, uint32_t depth)
{
    uint32_t end = s->decisions[depth];
    while (s->trail_size > end) {
        int32_t lit = s->trail[--s->trail_size];
        uint32_t var = hx1p_var(lit);
        soft_restore(s, -lit);
        s->values[var] = 0;
        s->positions[var] = ++s->heap_size;
        s->heap[s->heap_size] = var;
        sift_up(s, s->heap_size);
    }
    s->propagated = end;
    s->depth = depth;
}

static void watch(solver_t *s, uint32_t id, uint32_t slot)
{
    clause_t *row = &s->clauses[id];
    size_t index = lit_index(lits(s, id)[row->positions[slot]]);
    uint32_t previous = s->watch_heads[index];
    s->watch_heads[index] = id * 2 + slot;
    row->links[slot] = previous;
}

static void rebuild_watches(solver_t *s)
{
    memset(s->watch_heads, 0, 2 * ((size_t)s->formula->variables + 1) * sizeof(uint32_t));
    for (uint32_t id = 1; id <= s->clause_count; ++id) {
        if (s->clauses[id].size > 1) {
            watch(s, id, 0);
            watch(s, id, 1);
        }
    }
}

/* Delete the less active half of the unlocked learned clauses with glue above KEEP_GLUE, then
   compact the pool and renumber. Locked clauses (reasons of assigned literals) always survive. */
static bool reduce_db(solver_t *s)
{
    const uint32_t learned = s->clause_count - s->hard_entries;
    if (learned < 2) {
        return false;
    }
    memset(s->remap, 0, (size_t)learned * sizeof(uint32_t));
    for (uint32_t i = 0; i < s->trail_size; ++i) {
        uint32_t reason = s->reasons[hx1p_var(s->trail[i])];
        if (reason > s->hard_entries) {
            s->remap[reason - s->hard_entries - 1] = 1;   /* locked */
        }
    }
    /* Tier 1 protects low-glue clauses; if that frees too little, tier 2 considers every unlocked one. */
    uint32_t candidates = 0;
    for (uint32_t tier = 0; tier < 2 && candidates < learned / 4u + 2u; ++tier) {
        candidates = 0;
        for (uint32_t k = 0; k < learned; ++k) {
            if (s->remap[k] == 0 && (tier == 1 || s->glue[k] > KEEP_GLUE)) {
                uint32_t bits;
                memcpy(&bits, &s->clause_activity[k], sizeof(bits));   /* non-negative floats order as integers */
                s->sort_keys[candidates++] = ((uint64_t)bits << 32) | k;
            }
        }
    }
    if (candidates < 2) {
        return false;
    }
    /* Partial order is enough: select the lower half by activity with a full sort of keys. */
    for (uint32_t gap = candidates / 2; gap > 0; gap /= 2) {   /* shell sort: no comparator context needed */
        for (uint32_t i = gap; i < candidates; ++i) {
            uint64_t key = s->sort_keys[i];
            uint32_t j = i;
            for (; j >= gap && s->sort_keys[j - gap] > key; j -= gap) {
                s->sort_keys[j] = s->sort_keys[j - gap];
            }
            s->sort_keys[j] = key;
        }
    }
    for (uint32_t i = 0; i < candidates / 2; ++i) {
        s->remap[(uint32_t)s->sort_keys[i]] = UINT32_MAX;   /* deleted */
    }
    uint32_t next = s->hard_entries;
    size_t write = 0;
    for (uint32_t k = 0; k < learned; ++k) {
        const uint32_t id = s->hard_entries + 1 + k;
        if (s->remap[k] == UINT32_MAX) {
            continue;
        }
        clause_t row = s->clauses[id];
        memmove(s->pool + write, s->pool + row.base, (size_t)row.size * sizeof(int32_t));
        row.base = (uint32_t)write;
        write += row.size;
        ++next;
        s->clauses[next] = row;
        s->clause_activity[next - s->hard_entries - 1] = s->clause_activity[k];
        s->glue[next - s->hard_entries - 1] = s->glue[k];
        s->remap[k] = next;
    }
    for (uint32_t i = 0; i < s->trail_size; ++i) {
        uint32_t var = hx1p_var(s->trail[i]);
        if (s->reasons[var] > s->hard_entries) {
            s->reasons[var] = s->remap[s->reasons[var] - s->hard_entries - 1];
        }
    }
    s->clause_count = next;
    s->pool_used = write;
    rebuild_watches(s);
    ++s->result.reductions;
    return true;
}

static uint32_t compute_glue(solver_t *s, const int32_t *literals, uint32_t size)
{
    if (++s->stamp == 0) {
        memset(s->level_stamp, 0, ((size_t)s->formula->variables + 1) * sizeof(uint32_t));
        s->stamp = 1;
    }
    uint32_t glue = 0;
    for (uint32_t i = 0; i < size; ++i) {
        uint32_t level = s->levels[hx1p_var(literals[i])];
        if (s->level_stamp[level] != s->stamp) {
            s->level_stamp[level] = s->stamp;
            ++glue;
        }
    }
    return glue;
}

static uint32_t add_learned(solver_t *s, const int32_t *literals, uint32_t size)
{
    for (int attempt = 0; attempt < 2; ++attempt) {
        if (s->clause_count < s->clause_limit && size <= s->pool_capacity - s->pool_used) {
            uint32_t id = ++s->clause_count;
            memcpy(s->pool + s->pool_used, literals, (size_t)size * sizeof(int32_t));
            s->clauses[id] = (clause_t){.base = (uint32_t)s->pool_used, .size = size, .positions = {0, 1}};
            s->pool_used += size;
            s->clause_activity[id - s->hard_entries - 1] = (float)s->clause_step;
            s->glue[id - s->hard_entries - 1] = compute_glue(s, literals, size);
            if (size > 1) {
                watch(s, id, 0);
                watch(s, id, 1);
            }
            return id;
        }
        if (attempt == 0 && (!s->reduce_enabled || !reduce_db(s))) {
            return 0;
        }
    }
    return 0;
}

static void bump_clause(solver_t *s, uint32_t id)
{
    if (id <= s->hard_entries) {
        return;
    }
    float *a = &s->clause_activity[id - s->hard_entries - 1];
    *a += (float)s->clause_step;
    if (*a > 1e20f) {
        for (uint32_t k = 0; k < s->clause_count - s->hard_entries; ++k) {
            s->clause_activity[k] *= 1e-20f;
        }
        s->clause_step *= 1e-20;
    }
}

static uint32_t propagate(solver_t *s)
{
    while (s->propagated < s->trail_size) {
        int32_t false_literal = -s->trail[s->propagated++];
        uint32_t *link = &s->watch_heads[lit_index(false_literal)];
        while (*link != 0) {
            uint32_t id = *link / 2;
            uint32_t slot = *link & 1u;
            clause_t *row = &s->clauses[id];
            const int32_t *literal = lits(s, id);
            uint32_t other_index = row->positions[slot ^ 1u];
            int32_t other = literal[other_index];
            int other_value = hx1p_value(other, s->values);
            if (other_value > 0) {
                link = &row->links[slot];
                continue;
            }
            uint32_t alternative = 0;
            while (alternative < row->size && (alternative == other_index ||
                   hx1p_value(literal[alternative], s->values) < 0)) {
                ++alternative;
            }
            if (alternative < row->size) {
                *link = row->links[slot];
                row->positions[slot] = alternative;
                watch(s, id, slot);
                continue;
            }
            if (other_value < 0) {
                return id;
            }
            assign(s, other, id);
            link = &row->links[slot];
        }
    }
    return 0;
}

static void bump(solver_t *s, uint32_t var)
{
    s->activity[var] += s->activity_step;
    if (s->activity[var] > 1e100) {
        for (uint32_t i = 1; i <= s->formula->variables; ++i) {
            s->activity[i] *= 1e-100;
        }
        s->activity_step *= 1e-100;
    }
    if (s->positions[var] != 0) {
        sift_up(s, s->positions[var]);
    }
}

static uint32_t analyze(solver_t *s, const int32_t *conflict, uint32_t size, uint32_t conflict_id, uint32_t *jump)
{
    int32_t selected = 0;
    uint32_t outstanding = 0;
    uint32_t length = 1;
    uint32_t trail_index = s->trail_size;
    bump_clause(s, conflict_id);
    do {
        for (uint32_t i = 0; i < size; ++i) {
            int32_t lit = conflict[i];
            uint32_t var = hx1p_var(lit);
            if (lit != selected && s->levels[var] != 0 && s->marks[var] == 0) {
                s->marks[var] = 1;
                bump(s, var);
                if (s->levels[var] == s->depth) {
                    ++outstanding;
                } else {
                    s->learned[length++] = lit;
                }
            }
        }
        if (outstanding == 0) {
            return 0;
        }
        do {
            if (trail_index == 0) {
                return 0;
            }
            selected = s->trail[--trail_index];
        } while (s->marks[hx1p_var(selected)] == 0);
        uint32_t var = hx1p_var(selected);
        s->marks[var] = 0;
        --outstanding;
        if (outstanding != 0) {
            uint32_t reason = s->reasons[var];
            if (reason == 0) {
                return 0;
            }
            bump_clause(s, reason);
            conflict = lits(s, reason);
            size = s->clauses[reason].size;
        }
    } while (outstanding != 0);

    s->learned[0] = -selected;
    *jump = 0;
    uint32_t highest = 1;
    for (uint32_t i = 1; i < length; ++i) {
        uint32_t var = hx1p_var(s->learned[i]);
        s->marks[var] = 0;
        if (s->levels[var] > *jump) {
            *jump = s->levels[var];
            highest = i;
        }
    }
    if (length > 1) {
        int32_t first_reason = s->learned[1];
        s->learned[1] = s->learned[highest];
        s->learned[highest] = first_reason;
    }
    s->activity_step *= 1.05;
    s->clause_step *= CLAUSE_DECAY;
    if (s->clause_step > 1e20) {   /* keep new activities inside float range */
        for (uint32_t k = 0; k < s->clause_count - s->hard_entries; ++k) {
            s->clause_activity[k] *= 1e-20f;
        }
        s->clause_step *= 1e-20;
    }
    return length;
}

static size_t round64(size_t bytes)
{
    return (bytes + 63u) & ~(size_t)63u;
}

static uint32_t count_hard(const hx1p_wcnf_t *formula)
{
    uint32_t hard = 0;
    for (uint32_t i = 0; i < formula->clauses; ++i) {
        hard += formula->rows[i].weight == 0 ? 1u : 0u;
    }
    return hard;
}

size_t hx1p_soft_index_bytes(const hx1p_wcnf_t *formula)
{
    size_t soft = 0, soft_literals = 0;
    for (uint32_t i = 0; i < formula->clauses; ++i) {
        if (formula->rows[i].weight != 0) {
            ++soft;
            soft_literals += formula->rows[i].count;
        }
    }
    const size_t heads = 2 * ((size_t)formula->variables + 1) + 1;
    return round64(soft * 4u) + round64(heads * 4u) + round64(soft_literals * 4u) + 256u;
}

bool hx1p_soft_index_build(const hx1p_wcnf_t *formula, hx1p_arena_t *arena, hx1p_soft_index_t *out)
{
    *out = (hx1p_soft_index_t){0};
    size_t soft_literals = 0;
    for (uint32_t i = 0; i < formula->clauses; ++i) {
        if (formula->rows[i].weight != 0) {
            ++out->soft_count;
            soft_literals += formula->rows[i].count;
        }
    }
    if (soft_literals > UINT32_MAX) {
        return false;
    }
    const size_t heads = 2 * ((size_t)formula->variables + 1) + 1;
    out->rows = hx1p_arena_alloc(arena, out->soft_count + 1u, sizeof(uint32_t), 64);
    out->heads = hx1p_arena_alloc(arena, heads, sizeof(uint32_t), 64);
    out->occ = hx1p_arena_alloc(arena, soft_literals + 1u, sizeof(uint32_t), 64);
    if (out->rows == NULL || out->heads == NULL || out->occ == NULL) {
        return false;
    }
    memset(out->heads, 0, heads * sizeof(uint32_t));
    uint32_t c = 0;
    for (uint32_t i = 0; i < formula->clauses; ++i) {
        hx1p_clause_t row = formula->rows[i];
        if (row.weight == 0) {
            continue;
        }
        out->rows[c++] = i;
        for (uint32_t j = 0; j < row.count; ++j) {
            ++out->heads[lit_index(formula->literals[row.offset + j]) + 1];
        }
    }
    for (size_t l = 1; l < heads; ++l) {
        out->heads[l] += out->heads[l - 1];
    }
    /* Fill with a moving cursor per literal, reusing heads shifted by one slot. */
    for (c = 0; c < out->soft_count; ++c) {
        hx1p_clause_t row = formula->rows[out->rows[c]];
        for (uint32_t j = 0; j < row.count; ++j) {
            out->occ[out->heads[lit_index(formula->literals[row.offset + j])]++] = c;
        }
    }
    for (size_t l = heads - 1; l > 0; --l) {
        out->heads[l] = out->heads[l - 1];
    }
    out->heads[0] = 0;
    return true;
}

static size_t fixed_bytes(const hx1p_wcnf_t *formula, uint32_t hard, uint32_t soft)
{
    const size_t v = (size_t)formula->variables + 1;
    return round64(((size_t)hard + 1) * sizeof(clause_t)) + round64(2 * v * 4) + 4 * round64(v) +
           9 * round64(v * 4) + round64(v * 8) + round64(((size_t)soft + 1) * 4) + 64u * 24u;
}

#define LEARNED_ENTRY_BYTES (sizeof(clause_t) + sizeof(float) + 4u + 8u + 4u)
#define MIN_LEARNED 1024u

size_t hx1p_cpu_min_bytes(const hx1p_wcnf_t *formula)
{
    uint32_t hard = count_hard(formula);
    size_t pool = 8 * ((size_t)formula->variables + 1);
    if (pool < 65536) pool = 65536;
    return fixed_bytes(formula, hard, formula->clauses - hard) + MIN_LEARNED * LEARNED_ENTRY_BYTES + pool * 4;
}

static size_t available(const hx1p_arena_t *arena)
{
    const size_t guard = arena->borrowed ? 0u : 2u * 4096u;
    const size_t usable = arena->reserved_bytes - guard - sizeof(uint64_t);
    return usable > arena->used_bytes + 4096u ? usable - arena->used_bytes - 4096u : 0;
}

static bool init(solver_t *s, const hx1p_search_hooks_t *hooks)
{
    size_t variables = (size_t)s->formula->variables + 1;
    uint32_t hard = count_hard(s->formula);
    if (hard > UINT32_MAX / 2 - 65537u) {
        return false;
    }
    if (hooks != NULL && hooks->soft != NULL) {
        s->soft = hooks->soft;
    } else {
        hx1p_soft_index_t *own = hx1p_arena_alloc(s->arena, 1, sizeof(*own), _Alignof(hx1p_soft_index_t));
        if (own == NULL || !hx1p_soft_index_build(s->formula, s->arena, own)) {
            return false;
        }
        s->soft = own;
    }
    const size_t fixed = fixed_bytes(s->formula, hard, s->soft->soft_count);
    const size_t room = available(s->arena);
    if (room <= fixed) {
        return false;
    }
    /* One eighth of the remaining room holds learned-clause records; the rest holds their literals. */
    const size_t learned_room = room - fixed;
    size_t cap = hooks != NULL && hooks->max_learned != 0 ? hooks->max_learned : 65536u;
    size_t learned = learned_room / 8u / LEARNED_ENTRY_BYTES;
    if (learned > cap) learned = cap;
    if (learned < (cap < 64u ? cap : 64u)) {
        return false;
    }
    /* Capacities forced below 64 (solver-control builds) keep r1 stop-at-capacity semantics,
       so the partitioned-proof path stays exercisable. */
    s->reduce_enabled = HX1P_ABLATE_NO_REDUCE ? false : learned >= 64u;
    s->pool_capacity = (learned_room - learned * LEARNED_ENTRY_BYTES - 1024u) / sizeof(int32_t);
    if (s->pool_capacity > UINT32_MAX) {
        s->pool_capacity = UINT32_MAX;   /* clause bases are 32-bit offsets */
    }
    if (s->pool_capacity < variables) {
        return false;   /* cannot hold even one maximal learned clause */
    }
    s->result.learned_capacity = (uint32_t)learned;
    s->clause_limit = hard + (uint32_t)learned;
#define ALLOC(field, count, type) \
    s->field = hx1p_arena_alloc(s->arena, (count), sizeof(type), _Alignof(type)); \
    if (s->field == NULL) { return false; }
    ALLOC(clauses, (size_t)s->clause_limit + 1, clause_t);
    ALLOC(clause_activity, learned, float);
    ALLOC(glue, learned, uint32_t);
    ALLOC(sort_keys, learned, uint64_t);
    ALLOC(remap, learned, uint32_t);
    ALLOC(pool, s->pool_capacity, int32_t);
    ALLOC(watch_heads, 2 * variables, uint32_t);
    ALLOC(values, variables, int8_t);
    ALLOC(phases, variables, int8_t);
    ALLOC(marks, variables, int8_t);
    ALLOC(levels, variables, uint32_t);
    ALLOC(reasons, variables, uint32_t);
    ALLOC(activity, variables, double);
    ALLOC(heap, variables, uint32_t);
    ALLOC(positions, variables, uint32_t);
    ALLOC(trail, variables, int32_t);
    ALLOC(decisions, variables, uint32_t);
    ALLOC(scratch, variables, int32_t);
    ALLOC(learned, variables, int32_t);
    ALLOC(hint, variables, int8_t);
    ALLOC(level_stamp, variables, uint32_t);
    ALLOC(nonfalse, (size_t)s->soft->soft_count + 1, uint32_t);
#undef ALLOC
    s->activity_step = 1.0;
    s->clause_step = 1.0;
    s->heap_size = s->formula->variables;
    for (uint32_t i = 1; i <= s->heap_size; ++i) {
        s->heap[i] = i;
        s->positions[i] = i;
        s->phases[i] = -1;
    }
    s->falsified = (hx1p_u128_t){0};
    for (uint32_t c = 0; c < s->soft->soft_count; ++c) {
        hx1p_clause_t row = s->formula->rows[s->soft->rows[c]];
        s->nonfalse[c] = row.count;
        if (row.count == 0) {
            (void)hx1p_cost_add(s->falsified, row.weight, &s->falsified);
        }
    }
    return true;
}

static bool seed_hard(solver_t *s)
{
    if (!hx1p_hard_up(s->formula, s->marks)) {
        s->result.status = HX1P_UNSAT;
        return false;
    }
    for (uint32_t i = 1; i <= s->formula->variables; ++i) {
        if (s->marks[i] != 0) {
            assign(s, s->marks[i] > 0 ? (int32_t)i : -(int32_t)i, 0);
            s->marks[i] = 0;
        }
    }
    s->propagated = s->trail_size;
    /* Original hard clauses are referenced in place. Satisfied clauses get an empty entry. */
    for (uint32_t i = 0; i < s->formula->clauses; ++i) {
        hx1p_clause_t row = s->formula->rows[i];
        if (row.weight != 0) {
            continue;
        }
        const int32_t *literal = s->formula->literals + row.offset;
        uint32_t first = UINT32_MAX, second = UINT32_MAX;
        bool satisfied = false;
        for (uint32_t j = 0; j < row.count && !satisfied; ++j) {
            int value = hx1p_value(literal[j], s->values);
            if (value > 0) {
                satisfied = true;
            } else if (value == 0) {
                if (first == UINT32_MAX) {
                    first = j;
                } else if (second == UINT32_MAX && literal[j] != literal[first]) {
                    second = j;
                }
            }
        }
        uint32_t id = ++s->clause_count;
        s->clauses[id] = (clause_t){.base = row.offset, .size = 0};
        if (satisfied) {
            continue;
        }
        if (first == UINT32_MAX) {
            s->result.status = HX1P_UNSAT;   /* every literal false at level 0 */
            return false;
        }
        if (second == UINT32_MAX) {
            s->clauses[id].size = row.count;
            s->hard_entries = s->clause_count;
            assign(s, literal[first], id);   /* missed unit: imply at level 0 */
            continue;
        }
        s->clauses[id] = (clause_t){.base = row.offset, .size = row.count, .positions = {first, second}};
    }
    s->hard_entries = s->clause_count;
    for (uint32_t id = 1; id <= s->hard_entries; ++id) {
        if (s->clauses[id].size > 1 && s->clauses[id].positions[0] != s->clauses[id].positions[1]) {
            watch(s, id, 0);
            watch(s, id, 1);
        } else {
            s->clauses[id].size = 0;   /* satisfied, or a level-0 unit already assigned */
        }
    }
    return true;
}

/* strict_cutoff asks for a model strictly cheaper than the cutoff. */
static bool below_cutoff(const hx1p_u128_t *cutoff, hx1p_u128_t cost)
{
    return cutoff == NULL || hx1p_cost_cmp(cost, *cutoff) < 0;
}

static void ingest_incumbent(solver_t *s, int8_t *assignment, const hx1p_search_hooks_t *hooks)
{
    hx1p_u128_t hint_cost;
    if (hooks->incumbent == NULL || !hooks->incumbent(hooks->context, s->hint, &hint_cost)) {
        return;
    }
    hx1p_u128_t actual;
    if (!hx1p_exact_witness(s->formula, s->hint, &actual) || hx1p_cost_cmp(actual, hint_cost) != 0) {
        return;
    }
    /* An offer that does not beat the cutoff must not become the incumbent.
       Otherwise a root bound of the cutoff promotes that worse cost to OPTIMUM. */
    if (!below_cutoff(hooks->strict_cutoff, actual)) {
        return;
    }
    memcpy(s->phases, s->hint, (size_t)s->formula->variables + 1);
    s->pin_phases = true;
    if (s->result.status != HX1P_FEASIBLE || hx1p_cost_cmp(actual, s->result.cost) < 0) {
        s->result.status = HX1P_FEASIBLE;
        s->result.cost = actual;
        memcpy(assignment, s->hint, (size_t)s->formula->variables + 1);
    }
}


static void ingest_phase_guidance(solver_t *s, const hx1p_search_hooks_t *hooks)
{
    if (hooks->phase_guidance == NULL || !hooks->phase_guidance(hooks->context, s->hint)) {
        return;
    }
    for (uint32_t v = 1; v <= s->formula->variables; ++v) {
        int8_t g = s->hint[v];
        if (g == 1 || g == -1) {
            s->phases[v] = g;
            if (s->positions[v] != 0) {
                s->activity[v] += s->activity_step * 0.5;
                if (s->activity[v] > 1e100) {
                    for (uint32_t i = 1; i <= s->formula->variables; ++i) {
                        s->activity[i] *= 1e-100;
                    }
                    s->activity_step *= 1e-100;
                }
                sift_up(s, s->positions[v]);
            }
        }
    }
}

uint64_t hx1p_luby(uint64_t i)
{
    /* Luby et al. 1993, index 0: 1, 1, 2, 1, 1, 2, 4, ... */
    uint64_t size = 1, seq = 0;
    while (size < i + 1) { ++seq; size = 2 * size + 1; }
    uint64_t x = i;
    while (size - 1 != x) { size = (size - 1) >> 1; --seq; x %= size; }
    return (uint64_t)1 << seq;
}

hx1p_search_result_t hx1p_cpu_solve_hooked(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                                        int8_t *assignment, const hx1p_search_hooks_t *hooks)
{
    solver_t s = {.arena = arena, .formula = formula};
    const hx1p_u128_t *cutoff = hooks == NULL ? NULL : hooks->strict_cutoff;
    if (!init(&s, hooks)) {
        s.result.resource_limit = true;
        return s.result;
    }
    if (hooks != NULL) {
        uint64_t phase_seed = hooks->seed;
        for (uint32_t i = 1; i <= formula->variables; ++i) {
            phase_seed += UINT64_C(0x9e3779b97f4a7c15);
            uint64_t bits = (phase_seed ^ (phase_seed >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
            bits = (bits ^ (bits >> 27)) * UINT64_C(0x94d049bb133111eb);
            s.phases[i] = (bits >> 63) != 0 ? 1 : -1;
        }
        if (hooks->assumptions != NULL) {
            for (uint32_t i = 1; i <= formula->variables; ++i) {
                if (hooks->assumptions[i] == 1 || hooks->assumptions[i] == -1) {
                    s.marks[i] = hooks->assumptions[i];
                    ++s.result.assumptions_applied;
                }
            }
        }
    }
    if (!seed_hard(&s)) {
        return s.result;
    }
    uint64_t restart_index = 0, conflicts_since_restart = 0;
    uint64_t restart_limit = HX1P_ABLATE_NO_RESTART ? UINT64_MAX : LUBY_UNIT * hx1p_luby(restart_index);
    for (;;) {
        if (hooks != NULL) {
            if (hooks->stop != NULL && hooks->stop(hooks->context)) {
                return s.result;
            }
            if (hooks->assumptions == NULL) {
                ingest_incumbent(&s, assignment, hooks);
                ingest_phase_guidance(&s, hooks);
            }
        }
        uint32_t conflict = propagate(&s);
        const int32_t *literals = NULL;
        uint32_t count = 0;
        if (conflict != 0) {
            literals = lits(&s, conflict);
            count = s.clauses[conflict].size;
        } else {
            const hx1p_u128_t bound = s.falsified;   /* O(1): maintained by assign/backtrack */
            bool above_cutoff = cutoff != NULL && hx1p_cost_cmp(bound, *cutoff) >= 0;
            if (s.heap_size == 0 && !above_cutoff &&
                (s.result.status != HX1P_FEASIBLE || hx1p_cost_cmp(bound, s.result.cost) < 0)) {
                s.result.status = HX1P_FEASIBLE;
                s.result.cost = bound;
                memcpy(assignment, s.values, (size_t)formula->variables + 1);
                if (hooks != NULL && hooks->incumbent != NULL) {
                    memcpy(s.phases, s.values, (size_t)formula->variables + 1);
                    s.pin_phases = true;
                }
                if (hooks != NULL && hooks->candidate != NULL) {
                    hooks->candidate(hooks->context, assignment, bound);
                }
            }
            if (s.result.status == HX1P_FEASIBLE && s.result.cost.lo == 0 && s.result.cost.hi == 0 &&
                below_cutoff(cutoff, s.result.cost)) {
                s.result.status = HX1P_OPTIMUM;
                return s.result;
            }
            if (above_cutoff || (s.result.status == HX1P_FEASIBLE && hx1p_cost_cmp(bound, s.result.cost) >= 0)) {
                /* The decision prefix implies this bound under all learned clauses. A
                   stronger incumbent preserves every earlier objective conflict. */
                for (uint32_t i = 0; i < s.depth; ++i) {
                    s.scratch[i] = -s.trail[s.decisions[i]];
                }
                literals = s.scratch;
                count = s.depth;
                conflict = 0;
            }
        }
        if (literals != NULL) {
            ++s.result.conflicts;
            if (s.depth == 0) {
                /* A feasible cost that is not strictly under the cutoff does not answer the
                   restricted query. That UNSAT result is not an original-formula proof. */
                bool proven = s.result.status == HX1P_FEASIBLE && below_cutoff(cutoff, s.result.cost);
                s.result.status = proven ? HX1P_OPTIMUM : HX1P_UNSAT;
                return s.result;
            }
            uint32_t jump;
            uint32_t size = analyze(&s, literals, count, conflict, &jump);
            uint32_t id = size == 0 ? 0 : add_learned(&s, s.learned, size);
            if (id == 0) {
                s.result.resource_limit = true;
                return s.result;
            }
            ++s.result.learned;
            backtrack(&s, jump);
            assign(&s, s.learned[0], id);
            if (++conflicts_since_restart >= restart_limit && s.depth > 0) {
                backtrack(&s, 0);
                conflicts_since_restart = 0;
                restart_limit = LUBY_UNIT * hx1p_luby(++restart_index);
                ++s.result.restarts;
            }
            continue;
        }
        uint32_t var = s.heap[1];
        s.decisions[s.depth++] = s.trail_size;
        ++s.result.decisions;
        assign(&s, s.phases[var] > 0 ? (int32_t)var : -(int32_t)var, 0);
    }
}

hx1p_search_result_t hx1p_cpu_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena, int8_t *assignment)
{
    return hx1p_cpu_solve_hooked(formula, arena, assignment, NULL);
}
