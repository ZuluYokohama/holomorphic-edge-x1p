#ifndef HX1P_NUMERIC_H
#define HX1P_NUMERIC_H

#include "hx1p_types.h"

#define HX1P_IR_RELATIVE_LIMIT 1e-12
#define HX1P_FP16_MAX 65504.0

typedef struct {
    double re;
    double im;
} hx1p_complex64_t;

typedef struct {
    float re;
    float im;
} hx1p_complex32_t;

typedef struct {
    double relative_residual;
    unsigned sweeps;
    unsigned jacobi_sweeps;
} hx1p_ir_result_t;

typedef enum {
    HX1P_IR_CONVERGED = 0,
    HX1P_IR_NOT_CONVERGED,
    HX1P_IR_INVALID_INPUT,
    HX1P_IR_NONFINITE
} hx1p_ir_status_t;

/*
 * Compute d[i] = sqrt(H[i,i]), scaled_H = H / (d[i] * d[j]),
 * and scaled_b = b / d. Matrices are square and row-major. The scaled
 * entries must fit the finite FP16 range. All arrays must be disjoint.
 */
bool hx1p_equilibrate_fp16(
    size_t n,
    const hx1p_complex64_t * __restrict h,
    const hx1p_complex64_t * __restrict b,
    double * __restrict d,
    hx1p_complex64_t * __restrict scaled_h,
    hx1p_complex64_t * __restrict scaled_b);

/*
 * Refine using a low-precision approximate inverse of scaled_H and the
 * diagonal scale from equilibration. Solution and residual use the original
 * system's units. The caller supplies separate n-element writable arrays.
 */
hx1p_ir_status_t hx1p_oryon_ir_solve(
    size_t n,
    const hx1p_complex64_t * __restrict h,
    const hx1p_complex64_t * __restrict b,
    const double * __restrict d,
    const hx1p_complex32_t * __restrict inverse_scaled_h,
    hx1p_complex64_t * __restrict solution,
    hx1p_complex64_t * __restrict residual,
    hx1p_ir_result_t * __restrict result);

typedef struct {
    bool found;
    hx1p_u128_t cost;
    uint64_t chain_id;
} hx1p_chain_winner_t;

uint64_t hx1p_chain_splitmix64(uint64_t seed, uint64_t chain_id, uint64_t coordinate);
bool hx1p_chain_consider(hx1p_chain_winner_t *winner, hx1p_u128_t cost, uint64_t chain_id);

#endif
