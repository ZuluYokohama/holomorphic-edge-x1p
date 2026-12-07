#include "hx1p_cpu.h"

#include <string.h>

typedef struct {
    int32_t *literals;
    uint32_t size;
    uint32_t positions[2];
    uint32_t links[2];
} clause_t;

typedef struct {
    hx1p_arena_t *arena;
    const hx1p_wcnf_t *formula;
    hx1p_search_result_t result;
    clause_t *clauses;
    uint32_t clause_count;
    uint32_t clause_limit;
    uint32_t *watch_heads;
    int8_t *values;
    int8_t *phases;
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
    uint32_t *soft_rows;
    uint32_t soft_count;
    bool pin_phases;
} solver_t;

static size_t lit_index(int32_t lit)
{
    return 2 * (size_t)hx1p_var(lit) + (lit < 0 ? 1u : 0u);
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
}

static void backtrack(solver_t *s, uint32_t depth)
{
    uint32_t end = s->decisions[depth];
    while (s->trail_size > end) {
        uint32_t var = hx1p_var(s->trail[--s->trail_size]);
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
    size_t index = lit_index(row->literals[row->positions[slot]]);
    row->links[slot] = id * 2 + slot;
    uint32_t previous = s->watch_heads[index];
    s->watch_heads[index] = row->links[slot];
    row->links[slot] = previous;
}

static uint32_t add_clause(solver_t *s, const int32_t *literals, uint32_t size)
{
    if (s->clause_count >= s->clause_limit) {
        return 0;
    }
    int32_t *storage = hx1p_arena_alloc(s->arena, size, sizeof(*storage), _Alignof(int32_t));
    if (storage == NULL) {
        return 0;
    }
    memcpy(storage, literals, (size_t)size * sizeof(*storage));
    uint32_t id = ++s->clause_count;
    s->clauses[id] = (clause_t){.literals = storage, .size = size, .positions = {0, 1}};
    if (size > 1) {
        watch(s, id, 0);
        watch(s, id, 1);
    }
    return id;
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
            uint32_t other_index = row->positions[slot ^ 1u];
            int32_t other = row->literals[other_index];
            int other_value = hx1p_value(other, s->values);
            if (other_value > 0) {
                link = &row->links[slot];
                continue;
            }
            uint32_t alternative = 0;
            while (alternative < row->size && (alternative == other_index ||
                   hx1p_value(row->literals[alternative], s->values) < 0)) {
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
}

static uint32_t analyze(solver_t *s, const int32_t *conflict, uint32_t size, uint32_t *jump)
{
    int32_t selected = 0;
    uint32_t outstanding = 0;
    uint32_t length = 1;
    uint32_t trail_index = s->trail_size;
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
            conflict = s->clauses[reason].literals;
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
    return length;
}

static hx1p_u128_t lower_bound(const solver_t *s)
{
    hx1p_u128_t sum = {0};
    for (uint32_t k = 0; k < s->soft_count; ++k) {
        hx1p_clause_t row = s->formula->rows[s->soft_rows[k]];
        bool open = false;
        for (uint32_t j = 0; j < row.count && !open; ++j) {
            open = hx1p_value(s->formula->literals[row.offset + j], s->values) >= 0;
        }
        if (!open) {
            /* The parser already checks that the total possible cost fits. */
            (void)hx1p_cost_add(sum, row.weight, &sum);
        }
    }
    return sum;
}

static bool init(solver_t *s, uint32_t max_learned)
{
    size_t variables = (size_t)s->formula->variables + 1;
    uint32_t hard = 0;
    for (uint32_t i = 0; i < s->formula->clauses; ++i) {
        hard += s->formula->rows[i].weight == 0 ? 1u : 0u;
    }
    if (hard > UINT32_MAX / 2 - 65537u) {
        return false;
    }
    size_t learned_limit = 1024 + variables * 32;
    if (max_learned != 0) {
        /* Admit the table before reserving it. Learned literal rows share the remaining arena. */
        const size_t table_budget = s->arena->reserved_bytes / 4 / sizeof(clause_t);
        const size_t admitted = table_budget > hard ? table_budget - hard : 0;
        learned_limit = max_learned < admitted ? max_learned : admitted;
    }
    s->result.learned_capacity = learned_limit > 65536 ? 65536 : (uint32_t)learned_limit;
    s->clause_limit = hard + s->result.learned_capacity;
#define ALLOC(field, count, type) \
    s->field = hx1p_arena_alloc(s->arena, (count), sizeof(type), _Alignof(type)); \
    if (s->field == NULL) { return false; }
    ALLOC(clauses, (size_t)s->clause_limit + 1, clause_t);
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
    uint32_t soft = s->formula->clauses - hard;
    s->soft_count = soft;
    if (soft > 0) {
        ALLOC(soft_rows, soft, uint32_t);
        uint32_t idx = 0;
        for (uint32_t i = 0; i < s->formula->clauses; ++i) {
            if (s->formula->rows[i].weight != 0) {
                s->soft_rows[idx++] = i;
            }
        }
    }
#undef ALLOC
    s->activity_step = 1.0;
    s->heap_size = s->formula->variables;
    for (uint32_t i = 1; i <= s->heap_size; ++i) {
        s->heap[i] = i;
        s->positions[i] = i;
        s->phases[i] = -1;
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
    for (uint32_t i = 0; i < s->formula->clauses; ++i) {
        hx1p_clause_t row = s->formula->rows[i];
        if (row.weight != 0) {
            continue;
        }
        bool satisfied = false;
        uint32_t count = 0;
        for (uint32_t j = 0; j < row.count; ++j) {
            int32_t lit = s->formula->literals[row.offset + j];
            uint32_t var = hx1p_var(lit);
            int value = hx1p_value(lit, s->values);
            int8_t sign = lit > 0 ? 1 : -1;
            if (value > 0 || s->marks[var] == -sign) {
                satisfied = true;
                break;
            }
            if (value == 0 && s->marks[var] == 0) {
                s->marks[var] = sign;
                s->scratch[count++] = lit;
            }
        }
        for (uint32_t j = 0; j < count; ++j) {
            s->marks[hx1p_var(s->scratch[j])] = 0;
        }
        if (!satisfied && add_clause(s, s->scratch, count) == 0) {
            s->result.resource_limit = true;
            return false;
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
       Otherwise a root bound of `cutoff` promotes that worse cost to OPTIMUM. */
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

hx1p_search_result_t hx1p_cpu_solve_hooked(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                                        int8_t *assignment, const hx1p_search_hooks_t *hooks)
{
    solver_t s = {.arena = arena, .formula = formula};
    const hx1p_u128_t *cutoff = hooks == NULL ? NULL : hooks->strict_cutoff;
    if (!init(&s, hooks == NULL ? 0 : hooks->max_learned)) {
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
            literals = s.clauses[conflict].literals;
            count = s.clauses[conflict].size;
        } else {
            hx1p_u128_t bound = lower_bound(&s);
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
            }
        }
        if (literals != NULL) {
            ++s.result.conflicts;
            if (s.depth == 0) {
                /* Feasible cost that is not strictly under the cutoff does not answer the
                   restricted query. That UNSAT result is not an original-formula proof. */
                bool proven = s.result.status == HX1P_FEASIBLE && below_cutoff(cutoff, s.result.cost);
                s.result.status = proven ? HX1P_OPTIMUM : HX1P_UNSAT;
                return s.result;
            }
            uint32_t jump;
            uint32_t size = analyze(&s, literals, count, &jump);
            uint32_t id = size == 0 ? 0 : add_clause(&s, s.learned, size);
            if (id == 0) {
                s.result.resource_limit = true;
                return s.result;
            }
            ++s.result.learned;
            backtrack(&s, jump);
            assign(&s, s.learned[0], id);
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
