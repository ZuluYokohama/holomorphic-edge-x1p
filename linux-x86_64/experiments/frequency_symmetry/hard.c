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
struct arc { uint32_t from, to, next; int32_t relation, distance; };
struct change { uint32_t index; uint64_t previous; };
struct frame { uint32_t variable; size_t mark; };
struct search {
    uint8_t *arena;
    size_t used, limit, trail_size;
    uint32_t n, arcs, read, write, pending, words;
    int32_t base;
    uint64_t deadline;
    struct metrics *metrics;
    uint32_t *heads, *degree, *queue, *size, *lowest, *highest;
    const uint32_t *offsets;
    const int32_t *labels;
    uint8_t *queued;
    uint64_t *domains, *choices;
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
    if (s->used > s->metrics->arena_used_bytes) s->metrics->arena_used_bytes = s->used;
    void *result = s->arena + offset;
    memset(result, 0, count * size);
    return result;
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

static uint64_t *domain(const struct search *s, uint32_t v) {
    return s->domains + (size_t)v * s->words;
}

static uint32_t position(const struct search *s, int32_t label) {
    return (uint32_t)((int64_t)label - s->base);
}

static void keep_word(struct search *s, uint32_t var, uint32_t word, uint64_t kept) {
    uint32_t index = var * s->words + word;
    uint64_t old = s->domains[index];
    if (old == kept) return;
    s->trail[s->trail_size++] = (struct change){index, old};
    s->size[var] -= (unsigned)__builtin_popcountll(old ^ kept);
    s->domains[index] = kept;
}

static void update_bounds(struct search *s, uint32_t var) {
    uint64_t *bits = domain(s, var);
    uint32_t first = s->lowest[var] / 64, last = s->highest[var] / 64;
    while (!bits[first]) ++first;
    while (!bits[last]) --last;
    s->lowest[var] = first * 64 + (unsigned)__builtin_ctzll(bits[first]);
    s->highest[var] = last * 64 + 63u - (unsigned)__builtin_clzll(bits[last]);
}

static void undo(struct search *s, size_t mark) {
    while (s->trail_size > mark) {
        struct change old = s->trail[--s->trail_size];
        uint32_t var = old.index / s->words, start = (old.index % s->words) * 64;
        uint32_t lo = start + (unsigned)__builtin_ctzll(old.previous);
        uint32_t hi = start + 63u - (unsigned)__builtin_clzll(old.previous);
        if (!s->size[var] || lo < s->lowest[var]) s->lowest[var] = lo;
        if (!s->size[var] || hi > s->highest[var]) s->highest[var] = hi;
        s->size[var] += (unsigned)__builtin_popcountll(s->domains[old.index] ^ old.previous);
        s->domains[old.index] = old.previous;
    }
}

static bool changed(struct search *s, uint32_t var) {
    unsigned work = 0;
    for (uint32_t a = s->heads[var]; a != NONE; a = s->arc[a].next) {
        if (!(++work & 1023u) && expired(s)) return false;
        enqueue(s, a ^ 1u);
    }
    return true;
}

/* The inclusive interval [lo, hi] is clipped to this 64-frequency word. */
static uint64_t interval_word(uint32_t word, uint32_t lo, uint32_t hi) {
    uint64_t left = word == lo / 64 ? UINT64_MAX << (lo % 64) : UINT64_MAX;
    uint64_t right = word == hi / 64 ? UINT64_MAX >> (63u - hi % 64) : UINT64_MAX;
    return left & right;
}

static uint64_t same_distance(const uint64_t *other, uint32_t words, uint32_t word,
                              uint32_t whole, uint32_t bits) {
    uint64_t mask = 0;
    if (word >= whole) {
        mask |= other[word - whole] << bits;
        if (bits && word > whole) mask |= other[word - whole - 1] >> (64 - bits);
    }
    if (word + whole < words) {
        mask |= other[word + whole] >> bits;
        if (bits && word + whole + 1 < words) mask |= other[word + whole + 1] << (64 - bits);
    }
    return mask;
}

/* Private directed constraints introduced only after checking a transposition. */
enum order_relation { LE = 3, GE = 4 };
static unsigned ordered_support(const struct search *s, const struct arc *a, uint32_t x) {
    uint32_t v = a->to, lo = s->lowest[v], hi = s->highest[v];
    if (a->relation == LE && x > lo) lo = x;
    if (a->relation == GE && x < hi) hi = x;
    if (lo > hi) return 0;
    if (lo == s->lowest[v] && hi == s->highest[v]) return s->size[v];
    uint32_t count = 0;
    for (uint32_t w = lo / 64; w <= hi / 64; ++w) {
        if ((w & 4095u) == 4095u && expired(s)) return UINT32_MAX;
        count += (uint32_t)__builtin_popcountll(domain(s,v)[w] & interval_word(w,lo,hi));
    }
    return count;
}

static enum status revise(struct search *s, const struct arc *a) {
    uint32_t u = a->from, v = a->to, before = s->size[u];
    uint64_t *left = domain(s, u), *right = domain(s, v);
    if (a->relation == LE || a->relation == GE) {
        uint32_t lo = s->lowest[u], hi = s->highest[u];
        if (a->relation == LE && s->highest[v] < hi) hi = s->highest[v];
        if (a->relation == GE && s->lowest[v] > lo) lo = s->lowest[v];
        if (lo > hi) return INFEASIBLE;
        for (uint32_t w = s->lowest[u]/64; w <= s->highest[u]/64; ++w) {
            if ((w & 4095u) == 4095u && expired(s)) return UNKNOWN;
            uint64_t mask = w < lo/64 || w > hi/64 ? 0 : interval_word(w,lo,hi);
            if (left[w]) keep_word(s,u,w,left[w] & mask);
        }
    } else if (a->relation == 0) {
        if (a->distance < 0) return INFEASIBLE;
        uint32_t whole = (uint32_t)a->distance / 64, bits = (uint32_t)a->distance % 64;
        for (uint32_t w = s->lowest[u] / 64; w <= s->highest[u] / 64; ++w) {
            if ((w & 4095u) == 4095u && expired(s)) return UNKNOWN;
            if (left[w]) keep_word(s, u, w, left[w] & same_distance(right, s->words, w, whole, bits));
        }
    } else if (a->relation == 2) {
        /* For != d, only x at distance d from EVERY remaining y is unsupported.
           Three distinct y cannot all be at the same distance from x on a line. */
        if (a->distance >= 0 && s->size[v] <= 2) {
            int64_t d = a->distance;
            int64_t candidates[] = {(int64_t)s->lowest[v] - d, (int64_t)s->lowest[v] + d};
            for (unsigned i = 0; i < 2; ++i) {
                int64_t x = candidates[i];
                int64_t offset = x - s->highest[v];
                if ((offset == d || offset == -d) && x >= s->lowest[u] && x <= s->highest[u]) {
                    uint32_t w = (uint32_t)x / 64;
                    keep_word(s, u, w, left[w] & ~(UINT64_C(1) << ((uint32_t)x % 64)));
                }
            }
        }
    } else {
        /* No y in V has |x-y| > d exactly when max(V)-d <= x <= min(V)+d. */
        int64_t lo = (int64_t)s->highest[v] - a->distance, hi = (int64_t)s->lowest[v] + a->distance;
        if (lo < s->lowest[u]) lo = s->lowest[u];
        if (hi > s->highest[u]) hi = s->highest[u];
        if (lo <= hi) {
            for (uint32_t w = (uint32_t)lo / 64; w <= (uint32_t)hi / 64; ++w) {
                if ((w & 4095u) == 4095u && expired(s)) return UNKNOWN;
                keep_word(s, u, w, left[w] & ~interval_word(w, (uint32_t)lo, (uint32_t)hi));
            }
        }
    }
    if (!s->size[u]) return INFEASIBLE;
    if (s->size[u] != before) {
        update_bounds(s, u);
        if (!changed(s, u)) return UNKNOWN;
    }
    return FEASIBLE;
}

static enum status propagate(struct search *s) {
    while (s->pending) {
        if (!(s->metrics->arc_revisions & 127u) && expired(s)) return UNKNOWN;
        struct arc *a = s->arc + dequeue(s);
        ++s->metrics->arc_revisions;
        enum status result = revise(s, a);
        if (result != FEASIBLE) return result;
    }
    return FEASIBLE;
}

static uint32_t branch_variable(const struct search *s) {
    uint32_t best = NONE;
    for (uint32_t i = 0; i < s->n; ++i) {
        if (s->size[i] > 1 && (best == NONE || s->size[i] < s->size[best] ||
            (s->size[i] == s->size[best] && s->degree[i] > s->degree[best]))) best = i;
    }
    return best;
}

static unsigned member(const struct search *s, uint32_t var, int64_t x) {
    if (x < s->lowest[var] || x > s->highest[var]) return 0;
    return (unsigned)((domain(s, var)[(uint32_t)x / 64] >> ((uint32_t)x % 64)) & 1u);
}

static uint32_t support_count(const struct search *s, const struct arc *a, uint32_t x) {
    uint32_t v = a->to;
    int64_t d = a->distance;
    if (a->relation == LE || a->relation == GE) return ordered_support(s,a,x);
    if (a->relation != 1) {
        uint32_t equal = d < 0 ? 0 : member(s, v, (int64_t)x - d) + (d ? member(s, v, (int64_t)x + d) : 0);
        return a->relation == 0 ? equal : s->size[v] - equal;
    }
    int64_t lo = (int64_t)x - d, hi = (int64_t)x + d;
    if (lo < s->lowest[v]) lo = s->lowest[v];
    if (hi > s->highest[v]) hi = s->highest[v];
    if (lo > hi) return s->size[v];
    if (lo == s->lowest[v] && hi == s->highest[v]) return 0;
    uint32_t count = s->size[v];
    const uint64_t *bits = domain(s, v);
    for (uint32_t w = (uint32_t)lo / 64; w <= (uint32_t)hi / 64; ++w) {
        if ((w & 4095u) == 4095u && expired(s)) return UINT32_MAX;
        count -= (unsigned)__builtin_popcountll(bits[w] & interval_word(w, (uint32_t)lo, (uint32_t)hi));
    }
    return count;
}

/* Preserve input label order for tied support counts. */
static int choose_value(const struct search *s, uint32_t var, const uint64_t *choices, uint32_t *best) {
    bool found = false;
    uint64_t most_support = 0;
    for (uint32_t i = s->offsets[var]; i < s->offsets[var + 1]; ++i) {
        if (!(i & 1023u) && expired(s)) return -1;
        uint32_t x = position(s, s->labels[i]);
        if (!(choices[x / 64] & (UINT64_C(1) << (x % 64)))) continue;
        uint64_t count = 0;
        unsigned arcs_inspected = 0;
        for (uint32_t a = s->heads[var]; a != NONE; a = s->arc[a].next) {
            if (!(++arcs_inspected & 1023u) && expired(s)) return -1;
            uint32_t supported = support_count(s, s->arc + a, x);
            if (supported == UINT32_MAX) return -1;
            count += supported;
        }
        if (!found || count > most_support) {
            *best = x;
            most_support = count;
            found = true;
        }
    }
    return found;
}

static bool assign(struct search *s, uint32_t var, uint32_t x) {
    for (uint32_t w = s->lowest[var] / 64; w <= s->highest[var] / 64; ++w) {
        if ((w & 4095u) == 4095u && expired(s)) return false;
        keep_word(s, var, w, w == x / 64 ? UINT64_C(1) << (x % 64) : 0);
    }
    s->lowest[var] = s->highest[var] = x;
    return changed(s, var);
}

static enum status search(struct search *s) {
    size_t depth = 0;
    for (;;) {
        if (expired(s)) return UNKNOWN;
        enum status result = propagate(s);
        if (result == UNKNOWN) return UNKNOWN;
        if (result == FEASIBLE) {
            uint32_t var = branch_variable(s);
            if (var == NONE) return FEASIBLE;
            memcpy(s->choices + depth * s->words, domain(s, var), s->words * sizeof(uint64_t));
            s->frames[depth++] = (struct frame){var, s->trail_size};
        }
        while (s->pending) (void)dequeue(s);
        while (depth) {
            struct frame *f = s->frames + depth - 1;
            undo(s, f->mark);
            uint64_t *candidates = s->choices + (depth - 1) * s->words;
            uint32_t x = 0;
            int selected = choose_value(s, f->variable, candidates, &x);
            if (selected < 0) return UNKNOWN;
            if (selected) {
                candidates[x / 64] &= ~(UINT64_C(1) << (x % 64));
                ++s->metrics->decisions;
                if (!assign(s, f->variable, x)) return UNKNOWN;
                break;
            }
            --depth;
        }
        if (!depth) return INFEASIBLE;
    }
}

static enum status initialize(struct search *s, uint32_t count, const struct rule *rules, uint32_t rule_count) {
    bool contradiction = false;
    int32_t low = INT32_MAX, high = INT32_MIN;
    for (uint32_t i = 0; i < count; ++i) {
        if (!(i & 8191u) && expired(s)) return UNKNOWN;
        if (s->labels[i] < low) low = s->labels[i];
        if (s->labels[i] > high) high = s->labels[i];
    }
    s->base = low;
    s->words = count ? (uint32_t)(((int64_t)high - low) / 64 + 1) : 1;
    if ((uint64_t)s->words * s->n > s->limit / sizeof(uint64_t)) return RESOURCE_LIMIT;
    size_t blocks = (size_t)s->words * s->n;
    s->domains = allocate(s, blocks, sizeof(*s->domains));
    s->choices = allocate(s, blocks, sizeof(*s->choices));
    s->heads = allocate(s, s->n, sizeof(*s->heads));
    s->degree = allocate(s, s->n, sizeof(*s->degree));
    s->size = allocate(s, s->n, sizeof(*s->size));
    s->lowest = allocate(s, s->n, sizeof(*s->lowest));
    s->highest = allocate(s, s->n, sizeof(*s->highest));
    s->frames = allocate(s, s->n, sizeof(*s->frames));
    s->trail = allocate(s, count, sizeof(*s->trail));
    s->arc = allocate(s, (size_t)2 * (rule_count + (size_t)s->n), sizeof(*s->arc));
    s->queue = allocate(s, (size_t)2 * (rule_count + (size_t)s->n), sizeof(*s->queue));
    s->queued = allocate(s, (size_t)2 * (rule_count + (size_t)s->n), sizeof(*s->queued));
    if (!s->domains || !s->choices || !s->heads || !s->degree || !s->size || !s->lowest || !s->highest ||
        !s->frames || !s->trail || !s->arc || !s->queue || !s->queued) return RESOURCE_LIMIT;
    for (uint32_t v = 0; v < s->n; ++v) {
        if (s->offsets[v] > s->offsets[v + 1] || s->offsets[v + 1] > count) return INVALID;
        s->heads[v] = NONE;
        s->size[v] = s->offsets[v + 1] - s->offsets[v];
        s->lowest[v] = UINT32_MAX;
        if (!s->size[v]) contradiction = true;
        for (uint32_t i = s->offsets[v]; i < s->offsets[v + 1]; ++i) {
            if (!(i & 8191u) && expired(s)) return UNKNOWN;
            uint32_t x = position(s, s->labels[i]);
            uint64_t bit = UINT64_C(1) << (x % 64);
            if (domain(s, v)[x / 64] & bit) return INVALID;
            domain(s, v)[x / 64] |= bit;
            if (x < s->lowest[v]) s->lowest[v] = x;
            if (x > s->highest[v]) s->highest[v] = x;
        }
    }
    for (uint32_t i = 0; i < rule_count; ++i) {
        if (!(i & 127u) && expired(s)) return UNKNOWN;
        struct rule r = rules[i];
        if (r.left >= s->n || r.right >= s->n || (r.relation < 0 || r.relation > 2)) return INVALID;
        if (r.left == r.right) {
            bool accepts_zero = r.relation == 0 ? r.distance == 0 :
                                r.relation == 1 ? 0 > r.distance : r.distance != 0;
            if (!accepts_zero) contradiction = true;
            continue;
        }
        uint32_t a = s->arcs;
        s->arc[a] = (struct arc){r.left, r.right, s->heads[r.left], r.relation, r.distance};
        s->arc[a + 1] = (struct arc){r.right, r.left, s->heads[r.right], r.relation, r.distance};
        s->heads[r.left] = a;
        s->heads[r.right] = a + 1;
        ++s->degree[r.left];
        ++s->degree[r.right];
        s->arcs += 2;
    }
    if (contradiction) return INFEASIBLE;
    for (uint32_t a = 0; a < s->arcs; ++a) enqueue(s, a);
    return FEASIBLE;
}

