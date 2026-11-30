/* This file is included after the bounded allocator and penalty definitions. */
struct edge_key { uint32_t left, right, kind; int32_t gap; };
struct entry {
    struct edge_key key;
    uint32_t next[2];
    amount co, adjacent;
};
struct incidence {
    struct search *s;
    struct entry *records;
    uint32_t *slots, *head, *degree;
    uint32_t count, capacity;
};
enum { COST_EDGE = 3 };

static uint64_t hash_word(uint64_t x) {
    x ^= x >> 30; x *= UINT64_C(0xbf58476d1ce4e5b9);
    x ^= x >> 27; x *= UINT64_C(0x94d049bb133111eb);
    return x ^ (x >> 31);
}

/* A hash selects a bucket. Equality compares every key field and both exact sums. */
static int lookup(struct incidence *map, struct edge_key key, bool create, struct entry **result) {
    uint64_t hash = hash_word(((uint64_t)key.left << 32) | key.right);
    hash ^= hash_word(((uint64_t)key.kind << 32) | (uint32_t)key.gap);
    uint32_t slot = (uint32_t)hash & (map->capacity-1);
    for (uint32_t steps = 0;; ++steps) {
        if ((steps & 1023u) == 1023u && expired(map->s)) return UNKNOWN;
        uint32_t id = map->slots[slot];
        if (!id) {
            if (!create) { *result = NULL; return FEASIBLE; }
            id = ++map->count;
            map->slots[slot] = id;
            struct entry *e = &map->records[id-1];
            e->key = key;
            e->next[0] = map->head[key.left];
            e->next[1] = map->head[key.right];
            map->head[key.left] = map->head[key.right] = id;
            ++map->degree[key.left]; ++map->degree[key.right];
            *result = e;
            return FEASIBLE;
        }
        struct entry *e = &map->records[id-1];
        if (e->key.left == key.left && e->key.right == key.right &&
            e->key.kind == key.kind && e->key.gap == key.gap) { *result = e; return FEASIBLE; }
        slot = (slot+1) & (map->capacity-1);
    }
}

static struct edge_key edge_key(uint32_t u, uint32_t v, uint32_t kind, int32_t gap) {
    return (struct edge_key){u < v ? u : v, u < v ? v : u, kind, gap};
}

static enum status populate(struct incidence *map, const struct rule *rules, uint32_t m,
                            const struct penalty *costs, uint32_t p) {
    for (uint32_t i=0; i<m; ++i) {
        if (!(i & 1023u) && expired(map->s)) return UNKNOWN;
        const struct rule *r = &rules[i];
        if (r->left == r->right) continue; /* constant true or whole instance infeasible */
        struct entry *entry;
        int status = lookup(map,edge_key(r->left,r->right,(uint32_t)r->relation,r->distance),true,&entry);
        if (status != FEASIBLE) return status;
    }
    for (uint32_t i=0; i<p; ++i) {
        if (!(i & 1023u) && expired(map->s)) return UNKNOWN;
        const struct penalty *c = &costs[i];
        if (c->left == c->right || (!c->co && !c->adjacent)) continue;
        struct entry *e;
        int status = lookup(map,edge_key(c->left,c->right,COST_EDGE,0),true,&e);
        if (status != FEASIBLE) return status;
        /* At most 2^32 rows of less than 2^63 per coefficient; each sum is below 2^95. */
        e->co += c->co; e->adjacent += c->adjacent;
    }
    return FEASIBLE;
}

static enum status are_twins(struct incidence *map, uint32_t u, uint32_t v, bool *equal) {
    struct search *s = map->s;
    *equal = false;
    if (map->degree[u] != map->degree[v] || s->size[u] != s->size[v] ||
        s->lowest[u] != s->lowest[v] || s->highest[u] != s->highest[v]) return FEASIBLE;
    if (memcmp(domain(s,u),domain(s,v),sizeof(uint64_t)*s->words)) return FEASIBLE;
    /* Equal degree and a shared symmetric mutual edge leave equal external counts.
       Exact matches for every external entry at u therefore also cover all at v. */
    uint32_t work = 0;
    for (uint32_t id = map->head[u]; id;) {
        if (!(++work & 1023u) && expired(s)) return UNKNOWN;
        struct entry *e = &map->records[id-1];
        unsigned side = e->key.left != u;
        uint32_t other = side ? e->key.left : e->key.right;
        id = e->next[side];
        if (other == v) continue;
        struct entry *match;
        int status = lookup(map,edge_key(v,other,e->key.kind,e->key.gap),false,&match);
        if (status != FEASIBLE) return status;
        if (!match || match->co != e->co || match->adjacent != e->adjacent) return FEASIBLE;
    }
    *equal = true;
    return FEASIBLE;
}

static uint64_t monotonic_time(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec;
}

static enum status add_order_constraints(struct search *s, const struct rule *rules, uint32_t m,
                                          const struct penalty *costs, uint32_t p, uint32_t *prev,
                                          struct repair_metrics *metrics) {
    uint64_t began = monotonic_time();
    /* Construction already checked the raw endpoints and external predicate vocabulary.
       Original domains are intact: no asymmetric branch or propagation has run. */
    size_t mark = s->used;
    uint64_t max_entries = (uint64_t)m + p, cap = 1;
    while (cap < 2*max_entries) cap <<= 1;
    if (cap > UINT32_MAX) return RESOURCE_LIMIT;
    struct incidence map = {.s=s,.capacity=(uint32_t)cap};
    map.records = allocate(s,max_entries,sizeof(*map.records));
    map.slots = allocate(s,cap,sizeof(*map.slots));
    map.head = allocate(s,s->n,sizeof(*map.head));
    map.degree = allocate(s,s->n,sizeof(*map.degree));
    uint32_t *tail = allocate(s,s->n,sizeof(*tail));
    uint32_t *size = allocate(s,s->n,sizeof(*size));
    if (!map.records || !map.slots || !map.head || !map.degree || !tail || !size) return RESOURCE_LIMIT;
    enum status status = populate(&map,rules,m,costs,p);
    if (status != FEASIBLE) return status;
    uint32_t work = 0;
    for (uint32_t v = 0; v < s->n; ++v) {
        if (expired(s)) return UNKNOWN;
        prev[v] = NONE;
        for (uint32_t rep = 0; rep < v; ++rep) {
            if (!(++work & 1023u) && expired(s)) return UNKNOWN;
            if (!size[rep]) continue;
            bool equal;
            status = are_twins(&map,rep,v,&equal);
            if (status != FEASIBLE) return status;
            if (!equal) continue;
            prev[v] = tail[rep];
            tail[rep] = v;
            metrics->interchangeable_pairs += size[rep];
            if (size[rep] == 1) ++metrics->nontrivial_classes;
            ++size[rep];
            if (size[rep] > metrics->largest_class) metrics->largest_class = size[rep];
            ++metrics->order_arcs;
            break;
        }
        if (prev[v] == NONE) {
            size[v] = 1; tail[v] = v;
            if (!metrics->largest_class) metrics->largest_class = 1;
        }
    }
    s->used = mark; /* Preserve measured high-water mark; reuse the scratch for repair. */
    while (s->pending) (void)dequeue(s);
    s->read = s->write = 0;
    for (uint32_t v=0; v<s->n; ++v) if (prev[v] != NONE) {
        uint32_t u = prev[v], a = s->arcs;
        s->arc[a] = (struct arc){u,v,s->heads[u],LE,0};
        s->arc[a+1] = (struct arc){v,u,s->heads[v],GE,0};
        s->heads[u]=a; s->heads[v]=a+1;
        ++s->degree[u]; ++s->degree[v];
        s->arcs += 2;
    }
    for (uint32_t a=0; a<s->arcs; ++a) enqueue(s,a);
    metrics->preprocessing_ns = monotonic_time()-began;
    return expired(s) ? UNKNOWN : FEASIBLE;
}
