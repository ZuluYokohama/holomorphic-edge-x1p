#ifndef BOUNDARY_MAP_H
#define BOUNDARY_MAP_H
#include "hx1p_opencl.h"
#include "hx1p_wcnf.h"
#define BM_BLOCK 16
#define BM_CORE 8
#define BM_LIMIT 256

typedef struct {
    unsigned n, blocks, memberships, sweeps, steps, dispatches;
    double band_radius, partition_error, residual;
    uint64_t elapsed_ns, kernel_ns, local_ns;
    bool ok;
} bm_result;

bool bm_gpu_open(hx1p_opencl_t *device);
bool bm_solve(const hx1p_wcnf_t *formula, unsigned limit, hx1p_arena_t *arena, bool diagonal,
              hx1p_opencl_t *device, double *solution, bm_result *result);
void bm_json(const bm_result *result);
#endif
