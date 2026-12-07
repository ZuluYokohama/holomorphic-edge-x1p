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
} hx1p_search_result_t;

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
} hx1p_search_hooks_t;

/* assignment has variables + 1 entries. The solver never modifies the WCNF. */
hx1p_search_result_t hx1p_cpu_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena, int8_t *assignment);
hx1p_search_result_t hx1p_cpu_solve_hooked(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                                        int8_t *assignment, const hx1p_search_hooks_t *hooks);

#endif
