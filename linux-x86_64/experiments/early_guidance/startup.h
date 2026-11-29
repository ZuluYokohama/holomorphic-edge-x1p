#ifndef EARLY_GUIDANCE_STARTUP_H
#define EARLY_GUIDANCE_STARTUP_H

#include "hx1p_cpu.h"
#include "map.h"

typedef struct {
    unsigned variable;
    int seed_sign;
    int proposal_sign;
} early_selection;

typedef struct {
    const char *mode;
    hx1p_arena_t *scratch;
    uint64_t origin_ns, prep_start_ns, prep_end_ns;
    bool prepared, failed;
    unsigned free_variables, selected_count, changed_signs;
    early_selection selected[BM_LIMIT];
    int8_t live_seed_sign[BM_LIMIT + 1]; /* zero after another writer owns the sign */
    unsigned first_variable;
    int first_seed_sign, first_sign;
    uint64_t first_decision, first_ticks;
} early_startup;

bool early_valid_mode(const char *name);
bool early_prepare(early_startup *startup, const hx1p_wcnf_t *formula,
                   const int8_t *values, int8_t *phases, unsigned free_variables);
void early_json(const early_startup *startup);
hx1p_search_result_t early_cpu_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                                     int8_t *assignment, const hx1p_search_hooks_t *hooks,
                                     early_startup *startup);

#endif
