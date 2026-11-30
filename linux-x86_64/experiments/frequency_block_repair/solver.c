/* Share the frozen hard seed, exact unary tables, single moves and final original-rule verifier. */
#include "../frequency_repair/solver.c"

struct block_metrics {
    struct repair_metrics single;
    uint64_t block_calls, block_checks, block_moves;
};

/* One anchor at a time. Zero marks an empty hard list; stored arc IDs are one-based. */
struct shared_edges {
    amount co, adjacent;
    uint32_t first, count;
};
struct block_search {
    struct repair *r;
    struct block_metrics *m;
    struct shared_edges *shared;
    uint32_t *partners, *next_arc, count;
    uint64_t rng;
};
struct two_move { uint32_t v, u, x, y; amount score; };

static enum status initialize_blocks(struct block_search *b) {
    struct search *s = b->r->s;
    b->shared = allocate(s,s->n,sizeof(*b->shared));
    b->partners = allocate(s,s->n,sizeof(*b->partners));
    b->next_arc = allocate(s,s->arcs,sizeof(*b->next_arc));
    return b->shared && b->partners && b->next_arc ? FEASIBLE : RESOURCE_LIMIT;
}

static struct shared_edges *touch_partner(struct block_search *b, uint32_t u) {
    struct shared_edges *e = b->shared + u;
    if (!e->first && !e->co && !e->adjacent) b->partners[b->count++] = u;
    return e;
}

static enum status set_anchor(struct block_search *b, uint32_t v) {
    struct repair *r = b->r;
    unsigned work = 0;
    while (b->count) {
        if (!(++work & 1023u) && expired(r->s)) return UNKNOWN;
        b->shared[b->partners[--b->count]] = (struct shared_edges){0};
    }
    for (uint32_t a = r->s->heads[v]; a != NONE; a = r->s->arc[a].next) {
        if (!(++work & 1023u) && expired(r->s)) return UNKNOWN;
        struct shared_edges *e = touch_partner(b,r->s->arc[a].to);
        b->next_arc[a] = e->first;
        e->first = a+1;
        ++e->count;
    }
    for (uint32_t a = r->first[v]; a != NONE; a = r->links[a].next) {
        if (!(++work & 1023u) && expired(r->s)) return UNKNOWN;
        const struct penalty *p = r->terms + r->links[a].id;
        if (!p->co && !p->adjacent) continue;
        struct shared_edges *e = touch_partner(b,p->left == v ? p->right : p->left);
        e->co += p->co;
        e->adjacent += p->adjacent;
    }
    return FEASIBLE;
}

static amount shared_cost(const struct shared_edges *e, uint32_t x, uint32_t y) {
    uint32_t gap = x >= y ? x-y : y-x;
    return gap == 0 ? e->co : gap == 1 ? e->adjacent : 0;
}

/* INFEASIBLE here rejects only this move. Neither intermediate assignment has to be legal. */
static enum status joint_score(struct block_search *b, uint32_t v, uint32_t u,
                               uint32_t x, uint32_t y, amount *score) {
    struct repair *r = b->r;
    const struct shared_edges *e = b->shared+u;
    uint32_t a = r->current[v], c = r->current[u];
    if (v == u || x == a || y == c) return INFEASIBLE;
    uint32_t ix = index_of(r,v,x), iy = index_of(r,u,y);
    if (ix == NONE || iy == NONE || r->bad[ix] > e->count || r->bad[iy] > e->count)
        return INFEASIBLE;
    uint32_t internal_x = 0, internal_y = 0;
    for (uint32_t id = e->first, work = 0; id; id = b->next_arc[id-1]) {
        if (!(++work & 1023u) && expired(r->s)) return UNKNOWN;
        const struct arc *arc = r->s->arc + id-1;
        if (!allowed(x,y,arc->relation,arc->distance)) return INFEASIBLE;
        internal_x += !allowed(x,c,arc->relation,arc->distance);
        internal_y += !allowed(a,y,arc->relation,arc->distance);
    }
    if (internal_x != r->bad[ix] || internal_y != r->bad[iy]) return INFEASIBLE;

    amount first = r->total - r->unary[index_of(r,v,a)] + r->unary[ix];
    /* Under provisional v=x, substitute x for a in u's two unary sums.
       All shared rows are aggregated. Self rows are constant and never enter the tables. */
    amount at_old = r->unary[index_of(r,u,c)] - shared_cost(e,a,c) + shared_cost(e,x,c);
    amount at_new = r->unary[iy] - shared_cost(e,a,y) + shared_cost(e,x,y);
    *score = first - at_old + at_new;
    return FEASIBLE;
}

static enum status consider(struct block_search *b, struct two_move *best, uint32_t v, uint32_t u,
                            uint32_t x, uint32_t y) {
    struct repair *r = b->r;
    if (!(++b->m->block_checks & 255u) && expired(r->s)) return UNKNOWN;
    amount score;
    enum status st = joint_score(b,v,u,x,y,&score);
    if (st == UNKNOWN) return UNKNOWN;
    if (st == FEASIBLE && (best->v == NONE || score < best->score)) {
        bool taboo = r->tabu[index_of(r,v,x)] > r->m->moves || r->tabu[index_of(r,u,y)] > r->m->moves;
        if (!taboo || score < r->best_cost) *best = (struct two_move){v,u,x,y,score};
    }
    return FEASIBLE;
}

/* Independent streams keep an unaccepted pair proposal from perturbing single-move ordering. */
static uint64_t pair_random(struct block_search *b) {
    uint64_t x = b->rng;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    return b->rng = x;
}

static enum status inspect_pair(struct block_search *b, uint32_t v, uint32_t u, struct two_move *best) {
    struct repair *r = b->r;
    struct search *s = r->s;
    uint32_t nv = s->offsets[v+1]-s->offsets[v], nu = s->offsets[u+1]-s->offsets[u];
    if (nv < 2 || nu < 2) return FEASIBLE;
    if (consider(b,best,v,u,r->current[u],r->current[v]) == UNKNOWN) return UNKNOWN;
    uint32_t first = (uint32_t)(pair_random(b) % nv), second = (uint32_t)(pair_random(b) % nu);
    for (uint32_t i = 0; i < nv && i < 12; ++i) {
        uint32_t x = position(s,s->labels[s->offsets[v]+(first+i)%nv]);
        if (x == r->current[v]) continue;
        /* Include a joint shift to the same label, even if u's sampled slice omits it. */
        if (consider(b,best,v,u,x,x) == UNKNOWN) return UNKNOWN;
        for (uint32_t j = 0; j < nu && j < 12; ++j) {
            uint32_t y = position(s,s->labels[s->offsets[u]+(second+j)%nu]);
            if (y != r->current[u] && consider(b,best,v,u,x,y) == UNKNOWN) return UNKNOWN;
        }
    }
    return FEASIBLE;
}

/* Noninteracting radios have independent cost deltas and hard legality.
   Prioritize charged anchors and partners with a hard rule or a currently paid edge. */
static enum status choose_block(struct block_search *b, struct two_move *best) {
    struct repair *r = b->r;
    struct search *s = r->s;
    uint32_t start = (uint32_t)(pair_random(b) % s->n), anchors = 0;
    ++b->m->block_calls;
    best->v = NONE;
    for (uint32_t pass = 0; pass < 2; ++pass) {
        for (uint32_t i = 0; i < s->n; ++i) {
            if (!(i & 31u) && expired(s)) return UNKNOWN;
            uint32_t v = (start+i)%s->n;
            if (s->offsets[v+1]-s->offsets[v] < 2) continue;
            bool charged = r->unary[index_of(r,v,r->current[v])] != 0;
            if (charged != (pass == 0)) continue;
            if (set_anchor(b,v) == UNKNOWN) return UNKNOWN;
            if (!b->count) continue;
            uint32_t offset = (uint32_t)(pair_random(b) % b->count), tried = 0;
            for (uint32_t kind = 0; kind < 2 && tried < 8; ++kind) {
                for (uint32_t j = 0; j < b->count && tried < 8; ++j) {
                    if (!(j & 127u) && expired(s)) return UNKNOWN;
                    uint32_t u = b->partners[(offset+j)%b->count];
                    struct shared_edges *e = b->shared + u;
                    bool priority = e->count || shared_cost(e,r->current[v],r->current[u]);
                    if (priority != (kind == 0) || s->offsets[u+1]-s->offsets[u] < 2) continue;
                    if (inspect_pair(b,v,u,best) == UNKNOWN) return UNKNOWN;
                    ++tried;
                }
            }
            if (tried && ++anchors >= 6) return FEASIBLE;
        }
    }
    return FEASIBLE;
}

/* Both updates touch only private scratch. On timeout the caller can access only
   the last complete best checkpoint. Commit tabu and logical move counters once. */
static enum status commit_block(struct block_search *b, const struct two_move *m) {
    struct repair *r = b->r;
    uint64_t steps = r->m->moves, uphill = r->m->uphill_moves;
    amount old_total = r->total;
    uint32_t first = index_of(r,m->v,r->current[m->v]), second = index_of(r,m->u,r->current[m->u]);
    enum status st = move_to(r,m->v,m->x);
    if (st == FEASIBLE) st = move_to(r,m->u,m->y);
    r->m->moves = steps;
    r->m->uphill_moves = uphill;
    if (st != FEASIBLE) return st;
    if (r->total != m->score) return INVALID;
    ++r->m->moves;
    r->m->uphill_moves += r->total > old_total;
    ++b->m->block_moves;
    uint64_t until = r->m->moves + 2 + pair_random(b)%7;
    r->tabu[first] = until;
    r->tabu[second] = until;
    return FEASIBLE;
}

static enum status search_with_blocks(struct block_search *b, uint32_t count, const struct rule *rules,
                                      uint32_t m, uint64_t budget, bool enabled) {
    struct repair *r = b->r;
    struct search *s = r->s;
    enum status st = search(s);
    if (st != FEASIBLE) return st;
    r->current = allocate(s,s->n,sizeof(*r->current));
    r->best = allocate(s,s->n,sizeof(*r->best));
    if (!r->current || !r->best) return RESOURCE_LIMIT;
    for (uint32_t v = 0; v < s->n; ++v) r->current[v] = s->lowest[v];
    st = check_assignment(r,rules,m,&r->total);
    if (st != FEASIBLE) return st;
    r->m->seed_complete = 1;
    r->m->initial_cost_lo = (uint64_t)r->total;
    r->m->initial_cost_hi = (uint64_t)(r->total >> 64);
    set_best(r);
    if (r->total > budget) {
        undo(s,0);
        st = initialize_tables(r,count);
        if (st != FEASIBLE) return st;
        if (enabled) {
            st = initialize_blocks(b);
            if (st != FEASIBLE) return st;
        }
    }
    uint64_t stale = 0;
    while (r->total > budget) {
        if (expired(s)) return UNKNOWN;
        struct move single;
        st = choose_move(r,stale,&single);
        if (st != FEASIBLE && expired(s)) return UNKNOWN;
        struct two_move pair = {.v=NONE};
        if (enabled && (st != FEASIBLE || (stale >= 12 && (stale-12)%8 == 0))) {
            if (choose_block(b,&pair) == UNKNOWN) return UNKNOWN;
        }
        if (pair.v != NONE && (st != FEASIBLE || pair.score <= single.cost)) {
            st = commit_block(b,&pair);
        } else if (st == FEASIBLE) {
            uint32_t old = index_of(r,single.v,r->current[single.v]);
            st = move_to(r,single.v,single.x);
            if (st == FEASIBLE) {
                if (r->total != single.cost) return INVALID;
                r->tabu[old] = r->m->moves + 2 + random_word(r)%7;
            }
        } else return UNKNOWN;
        if (st != FEASIBLE) return st;
        if (r->total < r->best_cost) {
            set_best(r);
            ++r->m->improvements;
            stale = 0;
        } else ++stale;
    }
    amount verified;
    st = check_assignment(r,rules,m,&verified);
    if (st != FEASIBLE) return st;
    return verified == r->total && verified <= budget ? FEASIBLE : INVALID;
}

int block_frequency_solve(uint32_t n, const uint32_t *offsets, const int32_t *labels, uint32_t count,
                          const struct rule *rules, uint32_t m, const struct penalty *terms, uint32_t p,
                          uint64_t budget, uint64_t deadline, size_t limit, uint32_t enabled,
                          int32_t *plan, struct block_metrics *metrics) {
    if (!metrics) return INVALID;
    *metrics = (struct block_metrics){.single.hard.arena_limit_bytes=limit};
    if (enabled>1 || limit>MAX_ARENA || budget>INT64_MAX || !offsets || offsets[0] || offsets[n]!=count ||
        (n && !plan) || (count && !labels) || (m && !rules) || (p && !terms) ||
        m>UINT32_MAX/2 || p>UINT32_MAX/2) return INVALID;
    struct search s = {.n=n,.offsets=offsets,.labels=labels,.limit=limit,.deadline=deadline,.metrics=&metrics->single.hard};
    if (expired(&s)) return UNKNOWN;
    if (!n) return m || p ? INVALID : FEASIBLE;
    if (!limit || !(s.arena=malloc(limit))) return RESOURCE_LIMIT;
    enum status result = initialize(&s,count,rules,m);
    if (result == FEASIBLE) {
        amount constant = 0;
        for (uint32_t i=0; i<p; ++i) {
            if (!(i & 1023u) && expired(&s)) { result=UNKNOWN; break; }
            const struct penalty *e=terms+i;
            if (e->left>=n || e->right>=n || e->co>INT64_MAX || e->adjacent>INT64_MAX) { result=INVALID; break; }
            if (e->left==e->right) constant+=e->co;
        }
        if (result==FEASIBLE && constant>budget) result=INFEASIBLE;
        if (result==FEASIBLE) {
            struct repair r = {.s=&s,.m=&metrics->single,.terms=terms,.term_count=p,.rng=UINT64_C(0x51e771ab5f43c912)};
            struct block_search b = {.r=&r,.m=metrics,.rng=UINT64_C(0x756bee1c9da4f82b)};
            result = search_with_blocks(&b,count,rules,m,budget,enabled != 0);
            if (r.m->seed_complete)
                for (uint32_t v=0; v<n; ++v) plan[v]=(int32_t)((int64_t)s.base+r.best[v]);
        }
    }
    free(s.arena);
    return expired(&s) ? UNKNOWN : result;
}
