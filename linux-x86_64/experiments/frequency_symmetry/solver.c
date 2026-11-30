/* The feasibility seed and repair share Shift's arena and monotonic deadline. */
#include "hard.c"

typedef unsigned __int128 amount;
struct penalty { uint32_t left, right; uint64_t co, adjacent; };
struct repair_metrics {
    struct metrics hard;
    uint64_t seed_complete, moves, uphill_moves, improvements, candidate_checks;
    uint64_t initial_cost_lo, initial_cost_hi, best_cost_lo, best_cost_hi;
    uint64_t interchangeable_pairs, order_arcs, nontrivial_classes, largest_class, preprocessing_ns;
};
struct link { uint32_t id, next; };
struct repair {
    struct search *s;
    struct repair_metrics *m;
    const struct penalty *terms;
    uint32_t term_count;
    uint32_t *first, *rank, *bad, *current, *best;
    uint64_t *tabu;
    struct link *links;
    amount *unary;
    amount total, best_cost;
    uint64_t rng;
};

/* Labels are positions on the signed physical channel axis used by Shift.
   Rank in the restored original bitset maps holes to compact per-value storage. */
static uint32_t index_of(const struct repair *r, uint32_t var, int64_t x) {
    if (x < 0 || (uint64_t)x >= (uint64_t)r->s->words * 64) return NONE;
    size_t word = (size_t)var * r->s->words + (uint32_t)x / 64;
    uint64_t mask = r->s->domains[word];
    uint64_t bit = UINT64_C(1) << ((uint32_t)x % 64);
    return mask & bit ? r->rank[word] + (uint32_t)__builtin_popcountll(mask & (bit - 1)) : NONE;
}

static bool allowed(uint32_t a, uint32_t b, int32_t op, int32_t d) {
    if (op == LE) return a <= b;
    if (op == GE) return a >= b;
    int64_t delta = (int64_t)a - b;
    if (delta < 0) delta = -delta;
    return op == 0 ? delta == d : op == 1 ? delta > d : delta != d;
}

static uint64_t charge(const struct penalty *p, uint32_t a, uint32_t b) {
    uint32_t d = a >= b ? a-b : b-a;
    return d == 0 ? p->co : d == 1 ? p->adjacent : 0;
}

static void update_slot(struct repair *r, uint32_t v, int64_t at, uint64_t weight, bool add) {
    uint32_t idx = index_of(r, v, at);
    if (idx != NONE) {
        if (add) r->unary[idx] += weight;
        else r->unary[idx] -= weight;
    }
}

static void update_cost(struct repair *r, uint32_t v, uint32_t neighbor, const struct penalty *p, bool add) {
    if (p->co) update_slot(r, v, neighbor, p->co, add);
    if (p->adjacent) {
        update_slot(r, v, (int64_t)neighbor - 1, p->adjacent, add);
        update_slot(r, v, (int64_t)neighbor + 1, p->adjacent, add);
    }
}

static enum status initialize_tables(struct repair *r, uint32_t count) {
    struct search *s = r->s;
    size_t words = (size_t)s->words * s->n;
    r->rank = allocate(s, words, sizeof(*r->rank));
    r->unary = allocate(s, count, sizeof(*r->unary));
    r->bad = allocate(s, count, sizeof(*r->bad));
    r->tabu = allocate(s, count, sizeof(*r->tabu));
    r->first = allocate(s, s->n, sizeof(*r->first));
    r->links = allocate(s, (size_t)r->term_count * 2, sizeof(*r->links));
    if (!r->rank || !r->unary || !r->bad || !r->tabu || !r->first || !r->links) return RESOURCE_LIMIT;
    uint32_t next = 0;
    for (size_t w = 0; w < words; ++w) {
        if (!(w & 8191u) && expired(s)) return UNKNOWN;
        r->rank[w] = next;
        next += (uint32_t)__builtin_popcountll(s->domains[w]);
    }
    for (uint32_t v = 0; v < s->n; ++v) r->first[v] = NONE;
    for (uint32_t i = 0; i < r->term_count; ++i) {
        if (!(i & 511u) && expired(s)) return UNKNOWN;
        const struct penalty *p = r->terms + i;
        if (p->left == p->right) continue; /* constant already in total */
        r->links[2*i] = (struct link){i, r->first[p->left]};
        r->links[2*i + 1] = (struct link){i, r->first[p->right]};
        r->first[p->left] = 2*i;
        r->first[p->right] = 2*i+1;
        update_cost(r, p->left, r->current[p->right], p, true);
        update_cost(r, p->right, r->current[p->left], p, true);
    }
    uint32_t work = 0;
    for (uint32_t a = 0; a < s->arcs; ++a) {
        const struct arc *arc = s->arc + a;
        for (uint32_t i=s->offsets[arc->from]; i<s->offsets[arc->from+1]; ++i) {
            if (!(++work & 4095u) && expired(s)) return UNKNOWN;
            uint32_t x = position(s, s->labels[i]);
            if (!allowed(x, r->current[arc->to], arc->relation, arc->distance))
                ++r->bad[index_of(r, arc->from, x)];
        }
    }
    return FEASIBLE;
}

/* Exactly one endpoint changes. Only the opposite endpoint's unary sum and
   hard violation counts can change. Duplicate rules/penalties remain additive. */
static enum status move_to(struct repair *r, uint32_t v, uint32_t next) {
    struct search *s = r->s;
    uint32_t old = r->current[v], work = 0;
    uint32_t before = index_of(r,v,old), after = index_of(r,v,next);
    amount next_cost = r->total - r->unary[before] + r->unary[after];
    r->m->uphill_moves += next_cost > r->total;
    r->total = next_cost;
    r->current[v] = next;
    for (uint32_t id = r->first[v]; id != NONE; id = r->links[id].next) {
        if (!(++work & 511u) && expired(s)) return UNKNOWN;
        const struct penalty *p = r->terms + r->links[id].id;
        uint32_t other = v == p->left ? p->right : p->left;
        update_cost(r, other, old, p, false);
        update_cost(r, other, next, p, true);
    }
    for (uint32_t a = s->heads[v]; a != NONE; a = s->arc[a].next) {
        const struct arc *arc = s->arc + a;
        for (uint32_t i = s->offsets[arc->to]; i < s->offsets[arc->to+1]; ++i) {
            if (!(++work & 4095u) && expired(s)) return UNKNOWN;
            uint32_t x = position(s,s->labels[i]);
            bool was = allowed(old, x, arc->relation, arc->distance);
            bool now = allowed(next, x, arc->relation, arc->distance);
            if (was != now) {
                uint32_t index = index_of(r,arc->to,x);
                if (was) ++r->bad[index]; else --r->bad[index];
            }
        }
    }
    ++r->m->moves;
    return FEASIBLE;
}

static uint64_t random_word(struct repair *r) {
    uint64_t x = r->rng;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    return r->rng = x;
}

struct move { amount cost; uint32_t v, x; };
/* The scan looks for a downhill move in a changing neighborhood. When none
   exists, a least-cost admissible sideways/uphill step diversifies the search.
   After stagnation a short perturbation also considers currently uncharged radios. */
static enum status choose_move(struct repair *r, uint64_t stale, struct move *move) {
    struct search *s = r->s;
    bool perturb = stale >= 24 && stale % 24 < 3;
    uint32_t start = (uint32_t)(random_word(r) % s->n), charged = 0;
    move->v = NONE;
    for (uint32_t pass = 0; pass < 2; ++pass) {
        for (uint32_t j = 0; j < s->n; ++j) {
            if (!(j & 31u) && expired(s)) return UNKNOWN;
            uint32_t v = (start + j) % s->n;
            if (s->offsets[v+1] - s->offsets[v] <= 1) continue;
            uint32_t old = r->current[v];
            amount now = r->unary[index_of(r,v,old)];
            if (!perturb && (pass == 0) != (now != 0)) continue;
            uint32_t size = s->offsets[v+1] - s->offsets[v];
            uint32_t rotate = (uint32_t)(random_word(r) % size);
            for (uint32_t z = 0; z < size; ++z) {
                if (!(++r->m->candidate_checks & 4095u) && expired(s)) return UNKNOWN;
                uint32_t x = position(s,s->labels[s->offsets[v] + (rotate+z)%size]);
                if (x == old) continue;
                uint32_t index = index_of(r, v, x);
                if (r->bad[index]) continue;
                amount score = r->total - now + r->unary[index];
                if (r->tabu[index] > r->m->moves && score >= r->best_cost) continue;
                if (move->v == NONE || score < move->cost)
                    *move = (struct move){score,v,x};
            }
            ++charged;
            if (move->v != NONE && ((perturb && charged >= 2) || (charged >= 12 && move->cost < r->total)))
                return FEASIBLE;
        }
        if (move->v != NONE || perturb) break;
    }
    return move->v == NONE ? UNKNOWN : FEASIBLE;
}

/* These checks deliberately traverse the original rules and weights, independent
   of the incremental candidate tables. No over-budget assignment crosses the ABI. */
static enum status check_assignment(struct repair *r, const struct rule *rules, uint32_t m, amount *score) {
    struct search *s = r->s;
    *score = 0;
    for (uint32_t v=0; v<s->n; ++v) {
        bool found=false;
        for (uint32_t i=s->offsets[v]; i<s->offsets[v+1]; ++i) {
            if (!(i & 4095u) && expired(s)) return UNKNOWN;
            if (position(s,s->labels[i]) == r->current[v]) { found=true; break; }
        }
        if (!found) return INVALID;
    }
    for (uint32_t i = 0; i < m; ++i) {
        if (!(i & 1023u) && expired(s)) return UNKNOWN;
        const struct rule *p = rules+i;
        if (!allowed(r->current[p->left],r->current[p->right],p->relation,p->distance)) return INVALID;
    }
    for (uint32_t i = 0; i < r->term_count; ++i) {
        if (!(i & 1023u) && expired(s)) return UNKNOWN;
        const struct penalty *p = r->terms+i;
        *score += charge(p,r->current[p->left],r->current[p->right]);
    }
    return FEASIBLE;
}

static void set_best(struct repair *r) {
    r->best_cost = r->total;
    r->m->best_cost_hi = (uint64_t)(r->total >> 64);
    r->m->best_cost_lo = (uint64_t)r->total;
    memcpy(r->best,r->current,r->s->n*sizeof(*r->best));
}

static enum status repair_search(struct repair *r, uint32_t count, const struct rule *rules,
                                 uint32_t m, uint64_t budget) {
    struct search *s = r->s;
    enum status status = search(s);
    if (status != FEASIBLE) return status;
    r->current = allocate(s,s->n,sizeof(*r->current));
    r->best = allocate(s,s->n,sizeof(*r->best));
    if (!r->current || !r->best) return RESOURCE_LIMIT;
    for (uint32_t v = 0; v < s->n; ++v) r->current[v] = s->lowest[v];
    status = check_assignment(r, rules, m, &r->total);
    if (status != FEASIBLE) return status;
    r->m->seed_complete = 1;
    r->m->initial_cost_lo = (uint64_t)r->total;
    r->m->initial_cost_hi = (uint64_t)(r->total >> 64);
    set_best(r);
    if (r->total > budget) {
        undo(s,0);
        status = initialize_tables(r,count);
        if (status != FEASIBLE) return status;
    }
    uint64_t stale = 0;
    while (r->total > budget) {
        if (expired(s)) return UNKNOWN;
        struct move move;
        status = choose_move(r,stale,&move);
        if (status != FEASIBLE) return status;
        uint32_t old = index_of(r,move.v,r->current[move.v]);
        status = move_to(r,move.v,move.x);
        if (status != FEASIBLE) return status;
        if (move.cost != r->total) return INVALID;
        r->tabu[old] = r->m->moves + 2 + random_word(r)%7;
        if (r->total < r->best_cost) {
            set_best(r);
            ++r->m->improvements;
            stale = 0;
        } else ++stale;
    }
    amount verified = 0;
    status = check_assignment(r,rules,m,&verified);
    if (status != FEASIBLE) return status;
    if (verified != r->total || verified > budget) return INVALID;
    return FEASIBLE;
}

#include "reduction.c"

int symmetry_frequency_solve(uint32_t n, const uint32_t *offsets, const int32_t *labels, uint32_t count,
                           const struct rule *rules, uint32_t m, const struct penalty *terms, uint32_t p,
                           uint64_t budget, uint64_t deadline, size_t limit, uint32_t symmetry,
                           int32_t *plan, uint32_t *predecessor, struct repair_metrics *metrics) {
    if (!metrics) return INVALID;
    *metrics = (struct repair_metrics){.hard.arena_limit_bytes=limit};
    if (symmetry>1 || limit>MAX_ARENA || budget>INT64_MAX || !offsets || offsets[0] || offsets[n]!=count ||
        (n && (!plan || !predecessor)) || (count && !labels) || (m && !rules) || (p && !terms) ||
        (uint64_t)m + n > UINT32_MAX/2 || p>UINT32_MAX/2) return INVALID;
    struct search s = {.n=n,.offsets=offsets,.labels=labels,.limit=limit,.deadline=deadline,.metrics=&metrics->hard};
    if (expired(&s)) return UNKNOWN;
    if (!n) return m || p ? INVALID : FEASIBLE;
    if (!limit || !(s.arena=malloc(limit))) return RESOURCE_LIMIT;
    enum status result = initialize(&s,count,rules,m);
    if (result == FEASIBLE) {
        amount constant=0;
        for (uint32_t i=0; i<p; ++i) {
            if (!(i & 1023u) && expired(&s)) { result=UNKNOWN; break; }
            const struct penalty *e=terms+i;
            if (e->left>=n || e->right>=n || e->co>INT64_MAX || e->adjacent>INT64_MAX) { result=INVALID; break; }
            if (e->left==e->right) constant+=e->co;
        }
        if (result==FEASIBLE && symmetry) result = add_order_constraints(&s,rules,m,terms,p,predecessor,metrics);
        if (result==FEASIBLE && constant>budget) result=INFEASIBLE;
        if (result==FEASIBLE) {
            struct repair r={.s=&s,.m=metrics,.terms=terms,.term_count=p,.rng=UINT64_C(0x51e771ab5f43c912)};
            result=repair_search(&r,count,rules,m,budget);
            /* Saved best is independent of an interrupted in-progress move. The
               raw output buffer doubles as an opt-in, private diagnostic receipt. */
            if (metrics->seed_complete)
                for (uint32_t v=0; v<n; ++v) plan[v]=(int32_t)((int64_t)s.base+r.best[v]);
        }
    }
    free(s.arena);
    return expired(&s) ? UNKNOWN : result;
}
