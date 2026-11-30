/* Reuse Shift's bounded arena, exact hard-constraint propagation and reversible domain trail. */
#include "../frequency_shift/solver.c"

struct penalty {
    uint32_t left, right;
    uint64_t co, adjacent;
};
struct penalty_link {
    uint32_t id, next;
};
struct weighted_metrics {
    struct metrics hard;
    uint64_t budget_prunes, fixed_pair_checks;
};
struct weights {
    const struct penalty *terms;
    struct penalty_link *links;
    uint32_t *heads, *fixed, *marks;
    uint8_t *paid;
    uint32_t fixed_count;
    uint64_t *previous;
    uint64_t total, budget;
    struct weighted_metrics *metrics;
};

/* budget <= INT64_MAX, so budget+1 is an exact and representable overflow sentinel. */
static uint64_t capped_add(uint64_t a, uint64_t b, uint64_t budget) {
    return a > budget || b > budget - a ? budget + 1 : a + b;
}

static enum status initialize_costs(struct search *s, struct weights *w, uint32_t count) {
    w->links = allocate(s, (size_t)count * 2, sizeof(*w->links));
    w->heads = allocate(s, s->n, sizeof(*w->heads));
    w->fixed = allocate(s, s->n, sizeof(*w->fixed));
    w->previous = allocate(s, s->n, sizeof(*w->previous));
    w->marks = allocate(s, s->n, sizeof(*w->marks));
    w->paid = allocate(s, s->n, sizeof(*w->paid));
    if (!w->links || !w->heads || !w->fixed || !w->previous || !w->marks || !w->paid)
        return RESOURCE_LIMIT;
    for (uint32_t v = 0; v < s->n; ++v) w->heads[v] = NONE;
    for (uint32_t i = 0; i < count; ++i) {
        if (!(i & 1023u) && expired(s)) return UNKNOWN;
        struct penalty p = w->terms[i];
        if (p.left >= s->n || p.right >= s->n || p.co > INT64_MAX || p.adjacent > INT64_MAX)
            return INVALID;
        if (p.left == p.right) {
            w->total = capped_add(w->total, p.co, w->budget);
            continue;
        }
        w->links[i * 2] = (struct penalty_link){i, w->heads[p.left]};
        w->links[i * 2 + 1] = (struct penalty_link){i, w->heads[p.right]};
        w->heads[p.left] = i * 2;
        w->heads[p.right] = i * 2 + 1;
        ++s->degree[p.left];
        ++s->degree[p.right];
    }
    return w->total > w->budget ? INFEASIBLE : FEASIBLE;
}

static uint32_t endpoint(const struct penalty *p, uint32_t v) {
    return v == p->left ? p->right : p->left;
}

/* Commit a pair exactly when its second endpoint becomes a hard-domain singleton. */
static enum status account_variable(struct search *s, struct weights *w, uint32_t v) {
    if (s->size[v] != 1 || w->paid[v]) return FEASIBLE;
    uint32_t k = w->fixed_count++;
    w->fixed[k] = v;
    w->previous[k] = w->total;
    w->paid[v] = 1;
    uint32_t x = s->lowest[v], scanned = 0;
    for (uint32_t a = w->heads[v]; a != NONE; a = w->links[a].next) {
        if (!(++scanned & 1023u) && expired(s)) return UNKNOWN;
        const struct penalty *p = w->terms + w->links[a].id;
        uint32_t u = endpoint(p, v);
        if (!w->paid[u]) continue;
        ++w->metrics->fixed_pair_checks;
        uint32_t y = s->lowest[u];
        uint32_t gap = x < y ? y - x : x - y;
        uint64_t cost = gap == 0 ? p->co : gap == 1 ? p->adjacent : 0;
        w->total = capped_add(w->total, cost, w->budget);
        if (w->total > w->budget) {
            ++w->metrics->budget_prunes;
            return INFEASIBLE;
        }
    }
    return FEASIBLE;
}

static enum status account_singletons(struct search *s, struct weights *w, bool root, size_t mark) {
    size_t end = root ? s->n : s->trail_size;
    for (size_t i = root ? 0 : mark; i < end; ++i) {
        if (!(i & 1023u) && expired(s)) return UNKNOWN;
        uint32_t v = root ? (uint32_t)i : s->trail[i].index / s->words;
        enum status result = account_variable(s, w, v);
        if (result != FEASIBLE) return result;
    }
    return FEASIBLE;
}

static void undo_costs(struct weights *w, uint32_t mark) {
    while (w->fixed_count > mark) {
        uint32_t k = --w->fixed_count;
        w->paid[w->fixed[k]] = 0;
        w->total = w->previous[k];
    }
}

/* Integer comparisons alone prune. Estimated costs on non-singleton neighbours only order search. */
static int weighted_value(struct search *s, struct weights *w, uint32_t v,
                          const uint64_t *available, uint32_t *best) {
    bool found = false;
    uint64_t best_charge = 0, best_support = 0;
    double best_estimate = 0;
    unsigned scanned = 0;
    for (uint32_t i = s->offsets[v]; i < s->offsets[v + 1]; ++i) {
        if (!(i & 1023u) && expired(s)) return -1;
        uint32_t x = position(s, s->labels[i]);
        if (!(available[x / 64] & (UINT64_C(1) << (x % 64)))) continue;
        uint64_t charge = w->total;
        double estimate = 0;
        for (uint32_t a = w->heads[v]; a != NONE; a = w->links[a].next) {
            if (!(++scanned & 1023u) && expired(s)) return -1;
            const struct penalty *p = w->terms + w->links[a].id;
            uint32_t u = endpoint(p, v);
            if (w->paid[u]) {
                uint32_t y = s->lowest[u];
                uint32_t gap = x < y ? y - x : x - y;
                charge = capped_add(charge, gap == 0 ? p->co : gap == 1 ? p->adjacent : 0, w->budget);
                if (charge > w->budget) break;
            } else {
                unsigned equal = member(s, u, x);
                unsigned adjacent = member(s, u, (int64_t)x - 1) + member(s, u, (int64_t)x + 1);
                estimate += ((double)p->co * equal + (double)p->adjacent * adjacent) / s->size[u];
            }
        }
        if (charge > w->budget) {
            ++w->metrics->budget_prunes;
            continue;
        }
        if (found && (charge > best_charge || (charge == best_charge && estimate > best_estimate)))
            continue;
        uint64_t support = 0;
        for (uint32_t a = s->heads[v]; a != NONE; a = s->arc[a].next) {
            if (!(++scanned & 1023u) && expired(s)) return -1;
            uint32_t count = support_count(s, s->arc + a, x);
            if (count == UINT32_MAX) return -1;
            support += count;
        }
        if (!found || charge < best_charge || estimate < best_estimate || support > best_support) {
            found = true;
            *best = x;
            best_charge = charge;
            best_estimate = estimate;
            best_support = support;
        }
    }
    return found;
}

static enum status weighted_search(struct search *s, struct weights *w) {
    size_t depth = 0, changed_since = 0;
    bool root = true;
    for (;;) {
        if (expired(s)) return UNKNOWN;
        enum status result = propagate(s);
        if (result == FEASIBLE) result = account_singletons(s, w, root, changed_since);
        root = false;
        if (result == UNKNOWN) return UNKNOWN;
        if (result == FEASIBLE) {
            uint32_t v = branch_variable(s);
            if (v == NONE) return FEASIBLE;
            memcpy(s->choices + depth * s->words, domain(s, v), s->words * sizeof(uint64_t));
            w->marks[depth] = w->fixed_count;
            s->frames[depth++] = (struct frame){v, s->trail_size};
        }
        while (s->pending) (void)dequeue(s);
        while (depth) {
            struct frame *f = s->frames + depth - 1;
            undo(s, f->mark);
            undo_costs(w, w->marks[depth - 1]);
            uint64_t *available = s->choices + (depth - 1) * s->words;
            uint32_t x = 0;
            int selected = weighted_value(s, w, f->variable, available, &x);
            if (selected < 0) return UNKNOWN;
            if (selected) {
                available[x / 64] &= ~(UINT64_C(1) << (x % 64));
                ++s->metrics->decisions;
                changed_since = f->mark;
                if (!assign(s, f->variable, x)) return UNKNOWN;
                break;
            }
            --depth;
        }
        if (!depth) return INFEASIBLE;
    }
}

int weighted_frequency_solve(uint32_t n, const uint32_t *offsets, const int32_t *labels,
                             uint32_t count, const struct rule *rules, uint32_t rule_count,
                             const struct penalty *terms, uint32_t term_count, uint64_t budget,
                             uint64_t deadline, size_t limit, int32_t *plan, struct weighted_metrics *metrics) {
    if (!metrics) return INVALID;
    *metrics = (struct weighted_metrics){.hard = {.arena_limit_bytes = limit}};
    if (limit > MAX_ARENA || !offsets || offsets[0] != 0 || offsets[n] != count ||
        (n && !plan) || (count && !labels) || (rule_count && !rules) || (term_count && !terms) ||
        rule_count > UINT32_MAX / 2 || term_count > UINT32_MAX / 2 || budget > INT64_MAX) return INVALID;
    struct search s = {.n=n, .offsets=offsets, .labels=labels, .limit=limit, .deadline=deadline,
                       .metrics=&metrics->hard};
    struct weights w = {.terms=terms, .budget=budget, .metrics=metrics};
    if (expired(&s)) return UNKNOWN;
    if (!n) return rule_count || term_count ? INVALID : FEASIBLE;
    if (!limit || !(s.arena=malloc(limit))) return RESOURCE_LIMIT;
    enum status result = initialize(&s, count, rules, rule_count);
    if (result == FEASIBLE) result = initialize_costs(&s, &w, term_count);
    if (result == FEASIBLE) result = weighted_search(&s, &w);
    if (result == FEASIBLE)
        for (uint32_t v=0; v<n; ++v) plan[v]=(int32_t)((int64_t)s.base + s.lowest[v]);
    free(s.arena);
    return expired(&s) ? UNKNOWN : result;
}
