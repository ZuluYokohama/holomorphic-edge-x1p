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
/* Up to UINT32_MAX terms of at most INT64_MAX need at most 95 bits.
   Exact reversible storage avoids subtracting from a saturated accumulator. */
struct tally { uint64_t low; uint32_t high; };
struct rank { uint64_t charge, support; double estimate; };
struct weights {
    const struct penalty *terms;
    struct penalty_link *links;
    uint32_t *heads, *fixed, *value, *marks, *word_start, *dirty;
    uint8_t *paid, *marked;
    uint32_t fixed_count, dirty_count;
    uint64_t *previous, *initial, *minimum;
    struct tally *unary, minimum_sum;
    struct rank *ranks;
    uint64_t total, budget;
    struct weighted_metrics *metrics;
};

static void add_to(struct tally *sum, uint64_t cost) {
    sum->low += cost;
    sum->high += sum->low < cost;
}

static void remove_from(struct tally *sum, uint64_t cost) {
    sum->high -= sum->low < cost;
    sum->low -= cost;
}

static uint64_t clipped(struct tally sum, uint64_t budget) {
    return sum.high || sum.low > budget ? budget + 1 : sum.low;
}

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
    w->value = allocate(s, s->n, sizeof(*w->value));
    w->minimum = allocate(s, s->n, sizeof(*w->minimum));
    w->marked = allocate(s, s->n, sizeof(*w->marked));
    w->dirty = allocate(s, s->n, sizeof(*w->dirty));
    size_t blocks = (size_t)s->n * s->words;
    w->initial = allocate(s, blocks, sizeof(*w->initial));
    w->word_start = allocate(s, blocks, sizeof(*w->word_start));
    w->unary = allocate(s, s->offsets[s->n], sizeof(*w->unary));
    w->ranks = allocate(s, s->offsets[s->n], sizeof(*w->ranks));
    if (!w->links || !w->heads || !w->fixed || !w->previous || !w->marks || !w->paid ||
        !w->value || !w->minimum || !w->marked || !w->dirty || !w->initial || !w->word_start ||
        !w->unary || !w->ranks)
        return RESOURCE_LIMIT;
    /* Rank in the original domain identifies a compact unary slot even with holes or signed labels. */
    uint32_t next = 0;
    for (size_t i = 0; i < blocks; ++i) {
        if (!(i & 4095u) && expired(s)) return UNKNOWN;
        w->initial[i] = s->domains[i];
        w->word_start[i] = next;
        next += (unsigned)__builtin_popcountll(s->domains[i]);
    }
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

static uint32_t slot(const struct search *s, const struct weights *w, uint32_t v, uint32_t x) {
    size_t word = (size_t)v * s->words + x / 64;
    uint64_t bit = UINT64_C(1) << (x % 64);
    if (!(w->initial[word] & bit)) return NONE;
    return w->word_start[word] + (unsigned)__builtin_popcountll(w->initial[word] & (bit - 1));
}

static void mark_dirty(struct weights *w, uint32_t v) {
    if (!w->marked[v]) {
        w->marked[v] = 1;
        w->dirty[w->dirty_count++] = v;
    }
}

static void update_unary(const struct search *s, struct weights *w, uint32_t v,
                         int64_t x, uint64_t cost, bool add) {
    if (!cost || x < 0 || (uint64_t)x >= (uint64_t)s->words * 64) return;
    uint32_t i = slot(s, w, v, (uint32_t)x);
    if (i == NONE) return;
    if (add) add_to(w->unary + i, cost);
    else remove_from(w->unary + i, cost);
    mark_dirty(w, v);
}

static void update_neighbor(const struct search *s, struct weights *w, uint32_t v,
                            uint32_t x, const struct penalty *p, bool add) {
    update_unary(s, w, v, x, p->co, add);
    update_unary(s, w, v, (int64_t)x - 1, p->adjacent, add);
    update_unary(s, w, v, (int64_t)x + 1, p->adjacent, add);
}

/* Commit a pair exactly when its second endpoint becomes a hard-domain singleton. */
static enum status account_variable(struct search *s, struct weights *w, uint32_t v) {
    if (s->size[v] != 1 || w->paid[v]) return FEASIBLE;
    uint32_t k = w->fixed_count++;
    w->fixed[k] = v;
    w->previous[k] = w->total;
    w->paid[v] = 1;
    uint32_t x = s->lowest[v], scanned = 0;
    w->value[k] = x;
    mark_dirty(w, v);
    for (uint32_t a = w->heads[v]; a != NONE; a = w->links[a].next) {
        if (!(++scanned & 1023u) && expired(s)) return UNKNOWN;
        const struct penalty *p = w->terms + w->links[a].id;
        uint32_t u = endpoint(p, v);
        if (!w->paid[u]) {
            update_neighbor(s, w, u, x, p, true);
            continue;
        }
        ++w->metrics->fixed_pair_checks;
        uint32_t y = s->lowest[u];
        uint32_t gap = x < y ? y - x : x - y;
        uint64_t cost = gap == 0 ? p->co : gap == 1 ? p->adjacent : 0;
        w->total = capped_add(w->total, cost, w->budget);
    }
    if (w->total > w->budget) {
        ++w->metrics->budget_prunes;
        return INFEASIBLE;
    }
    return FEASIBLE;
}

static enum status account_singletons(struct search *s, struct weights *w, bool root, size_t mark) {
    size_t end = root ? s->n : s->trail_size;
    for (size_t i = root ? 0 : mark; i < end; ++i) {
        if (!(i & 1023u) && expired(s)) return UNKNOWN;
        uint32_t v = root ? (uint32_t)i : s->trail[i].index / s->words;
        mark_dirty(w, v);
        enum status result = account_variable(s, w, v);
        if (result != FEASIBLE) return result;
    }
    return FEASIBLE;
}

static bool undo_costs(struct search *s, struct weights *w, uint32_t fixed_mark, size_t hard_mark) {
    unsigned work = 0;
    for (size_t i = hard_mark; i < s->trail_size; ++i) {
        if (!(++work & 1023u) && expired(s)) return false;
        mark_dirty(w, s->trail[i].index / s->words);
    }
    while (w->fixed_count > fixed_mark) {
        uint32_t k = --w->fixed_count;
        uint32_t v = w->fixed[k];
        for (uint32_t a = w->heads[v]; a != NONE; a = w->links[a].next) {
            if (!(++work & 1023u) && expired(s)) return false;
            const struct penalty *p = w->terms + w->links[a].id;
            uint32_t u = endpoint(p, v);
            if (!w->paid[u]) update_neighbor(s, w, u, w->value[k], p, false);
        }
        w->paid[v] = 0;
        w->total = w->previous[k];
        mark_dirty(w, v);
    }
    return true;
}

/* Each unresolved variable owns its edges to fixed neighbors. Minimizing that
   whole unary table on its current hard domain cannot exceed its eventual charge.
   Edges joining two unresolved variables are nonnegative and can be left out. */
static enum status lower_bound(struct search *s, struct weights *w) {
    uint32_t work = 0;
    while (w->dirty_count) {
        uint32_t v = w->dirty[--w->dirty_count];
        w->marked[v] = 0;
        if (!(++work & 1023u) && expired(s)) return UNKNOWN;
        uint64_t best = 0;
        if (!w->paid[v]) {
            best = w->budget + 1;
            for (uint32_t word = s->lowest[v]/64; word <= s->highest[v]/64 && best; ++word) {
                if (!(++work & 1023u) && expired(s)) return UNKNOWN;
                uint64_t bits = domain(s, v)[word];
                while (bits) {
                    uint32_t x = word * 64 + (unsigned)__builtin_ctzll(bits);
                    uint64_t cost = clipped(w->unary[slot(s, w, v, x)], w->budget);
                    if (cost < best) best = cost;
                    if (!best) break;
                    bits &= bits - 1;
                }
            }
        }
        remove_from(&w->minimum_sum, w->minimum[v]);
        add_to(&w->minimum_sum, best);
        w->minimum[v] = best;
    }
    if (capped_add(w->total, clipped(w->minimum_sum, w->budget), w->budget) > w->budget) {
        ++w->metrics->budget_prunes;
        return INFEASIBLE;
    }
    return FEASIBLE;
}

/* A frame's fixed prefix and domains are restored before each sibling.
   Compute its exact charges and ordering estimates only once for that frame. */
static bool rank_choices(struct search *s, struct weights *w, uint32_t v, uint64_t *choices) {
    uint32_t work = 0;
    uint64_t remaining = w->budget - w->total - w->minimum_sum.low + w->minimum[v];
    for (uint32_t i = s->offsets[v]; i < s->offsets[v+1]; ++i) {
        if (!(++work & 1023u) && expired(s)) return false;
        uint32_t x = position(s, s->labels[i]);
        uint64_t bit = UINT64_C(1) << (x % 64);
        if (!(choices[x/64] & bit)) continue;
        uint64_t charge = clipped(w->unary[slot(s, w, v, x)], w->budget);
        if (charge > remaining) {
            choices[x/64] &= ~bit;
            ++w->metrics->budget_prunes;
            continue;
        }
        struct rank *rank = w->ranks + i;
        *rank = (struct rank){.charge=charge, .support=UINT64_MAX};
        for (uint32_t a=w->heads[v]; a!=NONE; a=w->links[a].next) {
            if (!(++work & 1023u) && expired(s)) return false;
            const struct penalty *p = w->terms + w->links[a].id;
            uint32_t u = endpoint(p,v);
            if (w->paid[u]) continue;
            unsigned equal = member(s,u,x);
            unsigned adjacent = member(s,u,(int64_t)x-1) + member(s,u,(int64_t)x+1);
            rank->estimate += ((double)p->co*equal + (double)p->adjacent*adjacent) / s->size[u];
        }
    }
    return true;
}

static int weighted_value(struct search *s, struct weights *w, uint32_t v,
                          const uint64_t *choices, uint32_t *best) {
    uint32_t work = 0;
    const struct rank *winner = NULL;
    for (uint32_t i=s->offsets[v]; i<s->offsets[v+1]; ++i) {
        if (!(++work & 1023u) && expired(s)) return -1;
        uint32_t x = position(s,s->labels[i]);
        if (!(choices[x/64] & (UINT64_C(1) << (x%64)))) continue;
        struct rank *rank = w->ranks + i;
        if (winner && (rank->charge > winner->charge ||
            (rank->charge == winner->charge && rank->estimate > winner->estimate))) continue;
        if (rank->support == UINT64_MAX) {
            rank->support = 0;
            for (uint32_t a=s->heads[v]; a!=NONE; a=s->arc[a].next) {
                if (!(++work & 1023u) && expired(s)) return -1;
                uint32_t count = support_count(s,s->arc+a,x);
                if (count == UINT32_MAX) return -1;
                rank->support += count;
            }
        }
        if (!winner || rank->charge < winner->charge ||
            rank->estimate < winner->estimate || rank->support > winner->support) {
            winner = rank;
            *best = x;
        }
    }
    return winner != NULL;
}

static enum status weighted_search(struct search *s, struct weights *w) {
    size_t depth = 0, changed_since = 0;
    bool root = true;
    for (;;) {
        if (expired(s)) return UNKNOWN;
        enum status result = propagate(s);
        if (result == FEASIBLE) result = account_singletons(s, w, root, changed_since);
        if (result == FEASIBLE) result = lower_bound(s, w);
        root = false;
        if (result == UNKNOWN) return UNKNOWN;
        if (result == FEASIBLE) {
            uint32_t v = branch_variable(s);
            if (v == NONE) return FEASIBLE;
            uint64_t *choices = s->choices + depth * s->words;
            memcpy(choices, domain(s, v), s->words * sizeof(*choices));
            if (!rank_choices(s, w, v, choices)) return UNKNOWN;
            w->marks[depth] = w->fixed_count;
            s->frames[depth++] = (struct frame){v, s->trail_size};
        }
        while (s->pending) (void)dequeue(s);
        while (depth) {
            struct frame *f = s->frames + depth - 1;
            if (!undo_costs(s, w, w->marks[depth - 1], f->mark)) return UNKNOWN;
            undo(s, f->mark);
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
    if (result == FEASIBLE && term_count) {
        result = initialize_costs(&s, &w, term_count);
        if (result == FEASIBLE) result = weighted_search(&s, &w);
    } else if (result == FEASIBLE) {
        result = search(&s);
    }
    if (result == FEASIBLE)
        for (uint32_t v=0; v<n; ++v) plan[v]=(int32_t)((int64_t)s.base + s.lowest[v]);
    free(s.arena);
    return expired(&s) ? UNKNOWN : result;
}
