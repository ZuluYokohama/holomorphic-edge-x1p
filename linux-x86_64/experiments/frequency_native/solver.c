#define _POSIX_C_SOURCE 200809L
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MAX_ARENA (64u * 1024u * 1024u)
#define NONE UINT32_MAX

enum status { FEASIBLE, INFEASIBLE, UNKNOWN, RESOURCE_LIMIT, INVALID };
struct metrics {
    uint64_t decisions, arc_revisions, arena_used_bytes, arena_limit_bytes;
};
struct rule { uint32_t left, right; int32_t relation, distance; };
struct arc {
    uint32_t from, to, next;
    uint64_t *support;        /* Local values of 'to' supporting each local value of 'from'. */
};
struct change { uint32_t variable; uint64_t previous; };
struct frame { uint32_t variable; uint64_t choices; size_t mark; };
struct search {
    uint8_t *arena;
    size_t used, limit, trail_size;
    uint32_t n, arcs, read, write, pending;
    uint64_t deadline;
    struct metrics *metrics;
    uint32_t *heads, *degree, *queue;
    uint8_t *queued;
    uint64_t *domains;
    struct arc *arc;
    struct change *trail;
    struct frame *frames;
};

static bool expired(const struct search *s) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0) return true;
    return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec >= s->deadline;
}

static void *allocate(struct search *s, size_t count, size_t size) {
    /* All stored types have alignment at most that of max_align_t on supported Linux hosts. */
    const size_t alignment = _Alignof(max_align_t);
    size_t offset = (s->used + alignment - 1) / alignment * alignment;
    if (offset > s->limit || count > (s->limit - offset) / size) return NULL;
    s->used = offset + count * size;
    s->metrics->arena_used_bytes = s->used;
    void *result = s->arena + offset;
    memset(result, 0, count * size);
    return result;
}

static uint64_t all_values(uint32_t count) {
    return count == 64 ? UINT64_MAX : (UINT64_C(1) << count) - 1;
}

static void enqueue(struct search *s, uint32_t id) {
    if (s->queued[id]) return;
    s->queued[id] = 1;
    s->queue[s->write] = id;
    if (++s->write == s->arcs) s->write = 0;
    ++s->pending;
}

static uint32_t dequeue(struct search *s) {
    uint32_t id = s->queue[s->read];
    if (++s->read == s->arcs) s->read = 0;
    --s->pending;
    s->queued[id] = 0;
    return id;
}

static void narrow(struct search *s, uint32_t variable, uint64_t domain) {
    /* Each change removes at least one value along the current search path. */
    s->trail[s->trail_size++] = (struct change){variable, s->domains[variable]};
    s->domains[variable] = domain;
    for (uint32_t a = s->heads[variable]; a != NONE; a = s->arc[a].next)
        enqueue(s, a ^ 1u);
}

static enum status propagate(struct search *s) {
    while (s->pending) {
        if (!(s->metrics->arc_revisions & 127u) && expired(s)) return UNKNOWN;
        struct arc *a = s->arc + dequeue(s);
        ++s->metrics->arc_revisions;
        uint64_t mask = s->domains[a->from], keep = 0;
        while (mask) {
            uint64_t bit = mask & -mask;
            if (a->support[__builtin_ctzll(bit)] & s->domains[a->to]) keep |= bit;
            mask ^= bit;
        }
        if (!keep) return INFEASIBLE;
        if (keep != s->domains[a->from]) narrow(s, a->from, keep);
    }
    return FEASIBLE; /* The current domains are arc-consistent. */
}

static uint32_t branch_variable(const struct search *s) {
    uint32_t best = NONE;
    int fewest = 65;
    for (uint32_t i = 0; i < s->n; ++i) {
        int count = __builtin_popcountll(s->domains[i]);
        if (count > 1 && (count < fewest || (count == fewest && s->degree[i] > s->degree[best]))) {
            best = i;
            fewest = count;
        }
    }
    return best;
}

static uint64_t choose_value(struct search *s, uint32_t variable, uint64_t choices) {
    uint64_t best = 0, most_support = 0;
    while (choices) {
        uint64_t bit = choices & -choices;
        unsigned position = (unsigned)__builtin_ctzll(bit);
        uint64_t count = 0;
        for (uint32_t a = s->heads[variable]; a != NONE; a = s->arc[a].next)
            count += (unsigned)__builtin_popcountll(s->arc[a].support[position] & s->domains[s->arc[a].to]);
        if (!best || count > most_support) {
            most_support = count;
            best = bit;
        }
        choices ^= bit;
        if (expired(s)) return 0;
    }
    return best;
}

static enum status search(struct search *s) {
    size_t depth = 0;
    for (;;) {
        if (expired(s)) return UNKNOWN;
        enum status result = propagate(s);
        if (result == UNKNOWN) return UNKNOWN;
        if (result == FEASIBLE) {
            uint32_t variable = branch_variable(s);
            if (variable == NONE) return FEASIBLE;
            s->frames[depth++] = (struct frame){variable, s->domains[variable], s->trail_size};
        }
        /* A failed arc may leave pending work tied to the abandoned child. */
        while (s->pending) (void)dequeue(s);
        while (depth) {
            struct frame *f = &s->frames[depth - 1];
            while (s->trail_size > f->mark) {
                struct change c = s->trail[--s->trail_size];
                s->domains[c.variable] = c.previous;
            }
            if (f->choices) {
                uint64_t bit = choose_value(s, f->variable, f->choices);
                if (!bit) return UNKNOWN;
                f->choices ^= bit;
                ++s->metrics->decisions;
                narrow(s, f->variable, bit);
                break;
            }
            --depth;
        }
        if (!depth) return INFEASIBLE;
    }
}

static enum status initialize(struct search *s, const uint32_t *offsets, const int32_t *labels,
                              uint32_t count, const struct rule *rules, uint32_t rule_count) {
    s->heads = allocate(s, s->n, sizeof(*s->heads));
    s->degree = allocate(s, s->n, sizeof(*s->degree));
    s->domains = allocate(s, s->n, sizeof(*s->domains));
    s->frames = allocate(s, s->n, sizeof(*s->frames));
    s->trail = allocate(s, count, sizeof(*s->trail));
    s->arc = allocate(s, (size_t)2 * rule_count, sizeof(*s->arc));
    s->queue = allocate(s, (size_t)2 * rule_count, sizeof(*s->queue));
    s->queued = allocate(s, (size_t)2 * rule_count, sizeof(*s->queued));
    if (!s->heads || !s->degree || !s->domains || !s->frames || !s->trail ||
        !s->arc || !s->queue || !s->queued) return RESOURCE_LIMIT;
    bool contradiction = false;
    for (uint32_t v = 0; v < s->n; ++v) {
        if (offsets[v] > offsets[v + 1] || offsets[v + 1] > count) return INVALID;
        uint32_t width = offsets[v + 1] - offsets[v];
        if (width > 64) return RESOURCE_LIMIT;
        s->heads[v] = NONE;
        s->domains[v] = all_values(width);
        if (!width) contradiction = true;
    }
    for (uint32_t i = 0; i < rule_count; ++i) {
        if (!(i & 15u) && expired(s)) return UNKNOWN;
        struct rule r = rules[i];
        if (r.left >= s->n || r.right >= s->n || (r.relation != 0 && r.relation != 1)) return INVALID;
        if (r.left == r.right) {
            if (!(r.relation == 0 ? r.distance == 0 : 0 > r.distance)) contradiction = true;
            continue;
        }
        uint32_t width_l = offsets[r.left + 1] - offsets[r.left];
        uint32_t width_r = offsets[r.right + 1] - offsets[r.right];
        uint64_t *forward = allocate(s, width_l, sizeof(uint64_t));
        uint64_t *reverse = allocate(s, width_r, sizeof(uint64_t));
        if (!forward || !reverse) return RESOURCE_LIMIT;
        uint32_t a = s->arcs;
        s->arc[a] = (struct arc){r.left, r.right, s->heads[r.left], forward};
        s->arc[a + 1] = (struct arc){r.right, r.left, s->heads[r.right], reverse};
        s->heads[r.left] = a;
        s->heads[r.right] = a + 1;
        ++s->degree[r.left];
        ++s->degree[r.right];
        s->arcs += 2;
        for (uint32_t x = 0; x < width_l; ++x) {
            for (uint32_t y = 0; y < width_r; ++y) {
                int64_t delta = (int64_t)labels[offsets[r.left] + x] - labels[offsets[r.right] + y];
                if (delta < 0) delta = -delta;
                if (r.relation == 0 ? delta == r.distance : delta > r.distance) {
                    forward[x] |= UINT64_C(1) << y;
                    reverse[y] |= UINT64_C(1) << x;
                }
            }
        }
    }
    if (contradiction) return INFEASIBLE;
    for (uint32_t a = 0; a < s->arcs; ++a) enqueue(s, a);
    return FEASIBLE;
}

int frequency_solve(uint32_t n, const uint32_t *offsets, const int32_t *labels,
                    uint32_t count, const struct rule *rules, uint32_t rule_count,
                    uint64_t deadline, size_t limit, int32_t *plan, struct metrics *metrics) {
    if (!metrics) return INVALID;
    *metrics = (struct metrics){.arena_limit_bytes = limit};
    if (limit > MAX_ARENA || !offsets || offsets[0] != 0 || offsets[n] != count ||
        (n && !plan) || (count && !labels) || (rule_count && !rules) || rule_count > UINT32_MAX / 2) return INVALID;
    struct search s = {.n = n, .limit = limit, .deadline = deadline, .metrics = metrics};
    if (expired(&s)) return UNKNOWN;
    if (!n) return rule_count ? INVALID : FEASIBLE;
    if (!limit || !(s.arena = malloc(limit))) return RESOURCE_LIMIT;
    enum status result = initialize(&s, offsets, labels, count, rules, rule_count);
    if (result == FEASIBLE) result = search(&s);
    if (result == FEASIBLE)
        for (uint32_t v = 0; v < n; ++v) plan[v] = labels[offsets[v] + (unsigned)__builtin_ctzll(s.domains[v])];
    free(s.arena);
    return expired(&s) ? UNKNOWN : result;
}
