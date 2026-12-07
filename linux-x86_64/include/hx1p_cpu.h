#ifndef HX1P_CPU_H
#define HX1P_CPU_H

#include "hx1p_wcnf.h"

typedef struct {
    int status;
    hx1p_u128_t cost;
    uint64_t decisions;
    uint64_t conflicts;
    uint64_t learned;
    uint32_t assumptions_applied;
    uint32_t learned_capacity;
    bool resource_limit;
    /* r2.1: learned-clause database reductions and Luby restarts inside one search. */
    uint64_t reductions;
    uint64_t restarts;
} hx1p_search_result_t;

/* Read-only soft-clause occurrence index. occ[heads[l] .. heads[l + 1]) lists the
   soft ordinals that contain literal index l. */
typedef struct {
    uint32_t soft_count;
    uint32_t *rows;   /* soft ordinal -> formula row */
    uint32_t *heads;  /* 2 * (variables + 1) + 1 entries */
    uint32_t *occ;
} hx1p_soft_index_t;

typedef struct {
    void *context;
    uint64_t seed;
    bool (*stop)(void *context);
    void (*candidate)(void *context, const int8_t *assignment, hx1p_u128_t cost);
    bool (*incumbent)(void *context, int8_t *assignment, hx1p_u128_t *cost);
    bool (*phase_guidance)(void *context, int8_t *guidance);
    const int8_t *assumptions;
    /* Restricted query: is there a model whose cost is strictly below this value?
       A model at or above the cutoff is not an answer. HX1P_UNSAT from that query
       means nothing improves on the cutoff; it is not an original-formula proof. */
    const hx1p_u128_t *strict_cutoff;
    uint32_t max_learned;
    /* Optional shared index; when NULL the solver builds a private one in its arena. */
    const hx1p_soft_index_t *soft;
} hx1p_search_hooks_t;

size_t hx1p_soft_index_bytes(const hx1p_wcnf_t *formula);
bool hx1p_soft_index_build(const hx1p_wcnf_t *formula, hx1p_arena_t *arena, hx1p_soft_index_t *out);
/* Smallest arena slice in which one worker can start a search (shared index excluded). */
size_t hx1p_cpu_min_bytes(const hx1p_wcnf_t *formula);
/* Luby restart sequence at index 0: 1, 1, 2, 1, 1, 2, 4, ... */
uint64_t hx1p_luby(uint64_t index);

/* assignment has variables + 1 entries. The solver never modifies the WCNF. */
hx1p_search_result_t hx1p_cpu_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena, int8_t *assignment);
hx1p_search_result_t hx1p_cpu_solve_hooked(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                                        int8_t *assignment, const hx1p_search_hooks_t *hooks);

#endif
