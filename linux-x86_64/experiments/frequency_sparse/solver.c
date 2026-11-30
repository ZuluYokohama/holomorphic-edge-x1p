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
    uint64_t pair_tables, max_row_forbidden, support_rows_tested, intersection_columns;
    uint64_t cardinality_skips, forced_keeps, floor_failures, peak_retune_floor;
    uint64_t lcv_neighbor_counts, lcv_cache_reads;
};
struct forbidden { uint32_t u; int32_t x; uint32_t v; int32_t y; };
struct arc {
    uint32_t from, to, next;
    uint32_t max_forbidden;
    uint64_t *forbidden;      /* Forbidden target bits, indexed by source-local value. */
};
struct change { uint32_t variable; uint64_t previous; };
struct frame { uint32_t variable; bool scores_ready; uint64_t choices; size_t mark; };
struct search {
    uint8_t *arena;
    size_t used, limit, trail_size;
    uint32_t n, arcs, read, write, pending;
    uint64_t deadline;
    struct metrics *metrics;
    uint32_t *heads, *degree, *queue;
    uint8_t *queued;
    uint64_t *domains, *prior;
    uint64_t floor, cap;
    bool intersection, cache_lcv;
    const uint32_t *offsets;
    uint64_t *scores;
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
    if ((s->domains[variable] & s->prior[variable]) && !(domain & s->prior[variable])) {
        ++s->floor;
        if (s->floor > s->metrics->peak_retune_floor) s->metrics->peak_retune_floor = s->floor;
    }
    s->domains[variable] = domain;
    for (uint32_t a = s->heads[variable]; a != NONE; a = s->arc[a].next)
        enqueue(s, a ^ 1u);
}

/* Paired arc records are transposes of the same forbidden binary table. */
static uint64_t revised(struct search *s, uint32_t id) {
    const struct arc *a = s->arc + id;
    uint64_t source = s->domains[a->from], target = s->domains[a->to];
    if (s->intersection) {
        if ((uint32_t)__builtin_popcountll(target) > a->max_forbidden) {
            ++s->metrics->cardinality_skips;
            return source;
        }
        uint64_t unsupported = source;
        const uint64_t *columns = s->arc[id ^ 1u].forbidden;
        while (target && unsupported) {
            ++s->metrics->intersection_columns;
            unsupported &= columns[__builtin_ctzll(target)];
            target &= target-1;
        }
        return source & ~unsupported;
    }
    uint64_t keep = 0;
    while (source) {
        ++s->metrics->support_rows_tested;
        uint64_t bit = source & -source;
        if (~a->forbidden[__builtin_ctzll(bit)] & target) keep |= bit;
        source ^= bit;
    }
    return keep;
}

static enum status propagate(struct search *s) {
    bool fixed_keeps = false;
    for (;;) {
        if (s->floor > s->cap) {
            ++s->metrics->floor_failures;
            return INFEASIBLE;
        }
        if (!fixed_keeps && s->floor == s->cap) {
            fixed_keeps = true;
            for (uint32_t v=0; v<s->n; ++v) {
                if (!(v & 4095u) && expired(s)) return UNKNOWN;
                if ((s->domains[v] & s->prior[v]) && s->domains[v] != s->prior[v]) {
                    ++s->metrics->forced_keeps;
                    narrow(s,v,s->prior[v]);
                }
            }
        }
        if (!s->pending) return FEASIBLE;
        if (!(s->metrics->arc_revisions & 127u) && expired(s)) return UNKNOWN;
        uint32_t id = dequeue(s);
        ++s->metrics->arc_revisions;
        uint32_t u=s->arc[id].from;
        uint64_t keep = revised(s,id);
        if (!keep) return INFEASIBLE;
        if (keep != s->domains[u]) narrow(s,u,keep);
    }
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

static uint64_t choose_value(struct search *s, struct frame *f) {
    uint32_t variable=f->variable;
    uint64_t choices=f->choices;
    if (choices & s->prior[variable]) return s->prior[variable];
    uint64_t best = 0, most_support = 0;
    while (choices) {
        uint64_t bit = choices & -choices;
        unsigned position = (unsigned)__builtin_ctzll(bit);
        uint64_t count = 0;
        if (f->scores_ready) {
            count = s->scores[s->offsets[variable]+position];
            ++s->metrics->lcv_cache_reads;
        } else {
            for (uint32_t a = s->heads[variable]; a != NONE; a = s->arc[a].next) {
                count += (unsigned)__builtin_popcountll(~s->arc[a].forbidden[position] & s->domains[s->arc[a].to]);
                ++s->metrics->lcv_neighbor_counts;
            }
            if (s->cache_lcv) s->scores[s->offsets[variable]+position]=count;
        }
        if (!best || count > most_support) {
            most_support = count;
            best = bit;
        }
        choices ^= bit;
        if (expired(s)) return 0;
    }
    /* Every descendant sees this variable assigned. Only this frame can write its
       score segment until the frame is popped. Its trail mark restores the same
       neighbor domains before each sibling; untried choices are a subset. */
    f->scores_ready=s->cache_lcv;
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
            s->frames[depth++] = (struct frame){.variable=variable,.choices=s->domains[variable],.mark=s->trail_size};
        }
        /* A failed arc may leave pending work tied to the abandoned child. */
        while (s->pending) (void)dequeue(s);
        while (depth) {
            struct frame *f = &s->frames[depth - 1];
            while (s->trail_size > f->mark) {
                struct change c = s->trail[--s->trail_size];
                if ((c.previous & s->prior[c.variable]) && !(s->domains[c.variable] & s->prior[c.variable])) --s->floor;
                s->domains[c.variable] = c.previous;
            }
            if (f->choices) {
                uint64_t bit = choose_value(s,f);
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

static uint64_t local_bit(const int32_t *labels, uint32_t start, uint32_t end, int32_t x) {
    for (uint32_t i=start;i<end;++i) if (labels[i]==x) return UINT64_C(1) << (i-start);
    return 0;
}

static uint64_t mix(uint64_t x) {
    x ^= x >> 30; x *= UINT64_C(0xbf58476d1ce4e5b9);
    x ^= x >> 27; x *= UINT64_C(0x94d049bb133111eb);
    return x ^ (x >> 31);
}

static enum status initialize(struct search *s, const uint32_t *offsets, const int32_t *labels,
                              uint32_t count, const int32_t *priors, const struct forbidden *rows,
                              uint32_t row_count) {
    uint64_t max_pairs=(uint64_t)s->n*(s->n-1u)/2;
    if (max_pairs>row_count) max_pairs=row_count;
    uint64_t capacity=1;
    while (capacity<2*max_pairs) capacity<<=1;
    if (max_pairs>UINT32_MAX/2 || capacity>UINT32_MAX) return RESOURCE_LIMIT;
    uint32_t *index=allocate(s,capacity,sizeof(*index));
    s->heads=allocate(s,s->n,sizeof(*s->heads));
    s->degree=allocate(s,s->n,sizeof(*s->degree));
    s->domains=allocate(s,s->n,sizeof(*s->domains));
    s->prior=allocate(s,s->n,sizeof(*s->prior));
    s->frames=allocate(s,s->n,sizeof(*s->frames));
    s->trail=allocate(s,count,sizeof(*s->trail));
    s->offsets=offsets;
    if (s->cache_lcv && !(s->scores=allocate(s,count,sizeof(*s->scores)))) return RESOURCE_LIMIT;
    s->arc=allocate(s,2*max_pairs,sizeof(*s->arc));
    s->queue=allocate(s,2*max_pairs,sizeof(*s->queue));
    s->queued=allocate(s,2*max_pairs,sizeof(*s->queued));
    if (!index || !s->heads || !s->degree || !s->domains || !s->prior || !s->frames ||
        !s->trail || !s->arc || !s->queue || !s->queued) return RESOURCE_LIMIT;
    for (uint32_t v=0;v<s->n;++v) {
        if (!(v & 127u) && expired(s)) return UNKNOWN;
        if (offsets[v]>offsets[v+1] || offsets[v+1]>count) return INVALID;
        uint32_t width=offsets[v+1]-offsets[v];
        if (width>64) return RESOURCE_LIMIT;
        s->heads[v]=NONE;
        s->domains[v]=all_values(width);
        s->prior[v]=local_bit(labels,offsets[v],offsets[v+1],priors[v]);
        for (uint32_t i=offsets[v];i<offsets[v+1];++i)
            if (local_bit(labels,offsets[v],i,labels[i])) return INVALID;
    }
    for (uint32_t i=0;i<row_count;++i) {
        if (!(i & 255u) && expired(s)) return UNKNOWN;
        struct forbidden t=rows[i];
        if (t.u>=s->n || t.v>=s->n) return INVALID;
        if (t.u>t.v) t=(struct forbidden){t.v,t.y,t.u,t.x};
        uint64_t left=local_bit(labels,offsets[t.u],offsets[t.u+1],t.x);
        uint64_t right=local_bit(labels,offsets[t.v],offsets[t.v+1],t.y);
        if (!left || !right) continue; /* Impossible tuple was already absent. */
        if (t.u==t.v) {
            if (left==right) s->domains[t.u]&=~left;
            continue;
        }
        uint32_t slot=(uint32_t)mix(((uint64_t)t.u<<32) | t.v) & (uint32_t)(capacity-1);
        uint32_t probes=0;
        while (index[slot]) {
            const struct arc *a=s->arc+index[slot]-1;
            if (a->from==t.u && a->to==t.v) break;
            if (!(++probes & 1023u) && expired(s)) return UNKNOWN;
            slot=(slot+1) & (uint32_t)(capacity-1);
        }
        if (!index[slot]) {
            uint32_t a=s->arcs;
            uint64_t *forward=allocate(s,offsets[t.u+1]-offsets[t.u],sizeof(uint64_t));
            uint64_t *reverse=allocate(s,offsets[t.v+1]-offsets[t.v],sizeof(uint64_t));
            if (!forward || !reverse) return RESOURCE_LIMIT;
            s->arc[a]=(struct arc){t.u,t.v,s->heads[t.u],0,forward};
            s->arc[a+1]=(struct arc){t.v,t.u,s->heads[t.v],0,reverse};
            s->heads[t.u]=a; s->heads[t.v]=a+1;
            ++s->degree[t.u]; ++s->degree[t.v];
            index[slot]=a+1; s->arcs+=2;
        }
        struct arc *a=s->arc+index[slot]-1;
        a[0].forbidden[__builtin_ctzll(left)]|=right;
        a[1].forbidden[__builtin_ctzll(right)]|=left;
    }
    for (uint32_t v=0;v<s->n;++v) {
        if (!s->domains[v]) return INFEASIBLE;
        s->floor+=!(s->domains[v] & s->prior[v]);
    }
    s->metrics->peak_retune_floor=s->floor;
    s->metrics->pair_tables=s->arcs/2;
    for (uint32_t id=0;id<s->arcs;++id) {
        if (!(id & 255u) && expired(s)) return UNKNOWN;
        struct arc *a=s->arc+id;
        uint32_t width=offsets[a->from+1]-offsets[a->from];
        for (uint32_t x=0;x<width;++x) {
            uint32_t bad=(uint32_t)__builtin_popcountll(a->forbidden[x]);
            if (bad>a->max_forbidden) a->max_forbidden=bad;
        }
        if (a->max_forbidden>s->metrics->max_row_forbidden) s->metrics->max_row_forbidden=a->max_forbidden;
        enqueue(s,id);
    }
    return FEASIBLE;
}

int sparse_frequency_solve(uint32_t n, const uint32_t *offsets, const int32_t *labels, uint32_t count,
                           const int32_t *prior, const struct forbidden *rows,uint32_t m,int64_t cap,
                           uint64_t deadline,size_t limit,uint32_t mode,int32_t *plan,struct metrics *metrics) {
    if (!metrics) return INVALID;
    *metrics=(struct metrics){.arena_limit_bytes=limit};
    if (limit>MAX_ARENA || mode>3 || !offsets || offsets[0] || offsets[n]!=count ||
        (n && (!prior || !plan)) || (count && !labels) || (m && !rows)) return INVALID;
    struct search s={.n=n,.limit=limit,.deadline=deadline,.metrics=metrics,.intersection=(mode&1u)!=0,.cache_lcv=(mode&2u)!=0,.cap=(uint64_t)cap};
    if (expired(&s)) return UNKNOWN;
    if (!n) return m ? INVALID : cap<0 ? INFEASIBLE : FEASIBLE;
    if (!limit || !(s.arena=malloc(limit))) return RESOURCE_LIMIT;
    enum status result=initialize(&s,offsets,labels,count,prior,rows,m);
    if (result==FEASIBLE && cap<0) result=INFEASIBLE;
    if (result==FEASIBLE) result=search(&s);
    if (result==FEASIBLE) for (uint32_t v=0;v<n;++v)
        plan[v]=labels[offsets[v]+(unsigned)__builtin_ctzll(s.domains[v])];
    free(s.arena);
    return expired(&s) ? UNKNOWN : result;
}
