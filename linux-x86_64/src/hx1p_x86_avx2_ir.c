#include "hx1p_numeric.h"

#include <immintrin.h>
#include <math.h>

#if !defined(__AVX2__)
#error The Linux x86_64 refinement backend must be compiled with AVX2 enabled.
#endif

enum {
    HX1P_IR_MAX_SWEEPS = 24,
    HX1P_JACOBI_MAX_SWEEPS = 48
};

static bool matrix_size_valid(size_t n)
{
    return n != 0 && n <= SIZE_MAX / sizeof(hx1p_complex64_t) / n;
}

static bool fits_fp16(double x)
{
    return isfinite(x) && fabs(x) <= HX1P_FP16_MAX;
}

bool hx1p_equilibrate_fp16(
    size_t n,
    const hx1p_complex64_t * restrict h,
    const hx1p_complex64_t * restrict b,
    double * restrict d,
    hx1p_complex64_t * restrict scaled_h,
    hx1p_complex64_t * restrict scaled_b)
{
    if (!matrix_size_valid(n) || !h || !b || !d || !scaled_h || !scaled_b) {
        return false;
    }
    for (size_t i = 0; i < n; ++i) {
        const hx1p_complex64_t diag = h[i * n + i];
        if (!(diag.re > 0.0) || !isfinite(diag.re) || diag.im != 0.0) {
            return false;
        }
        d[i] = sqrt(diag.re);
    }
    for (size_t i = 0; i < n; ++i) {
        scaled_b[i] = (hx1p_complex64_t){b[i].re / d[i], b[i].im / d[i]};
        if (!fits_fp16(scaled_b[i].re) || !fits_fp16(scaled_b[i].im)) {
            return false;
        }
        for (size_t j = i; j < n; ++j) {
            const hx1p_complex64_t a = h[i * n + j];
            const hx1p_complex64_t transposed = h[j * n + i];
            if (a.re != transposed.re || a.im != -transposed.im) {
                return false;
            }
            const hx1p_complex64_t scaled = {(a.re / d[i]) / d[j], (a.im / d[i]) / d[j]};
            if (!fits_fp16(scaled.re) || !fits_fp16(scaled.im)) {
                return false;
            }
            scaled_h[i * n + j] = scaled;
            if (j != i) {
                scaled_h[j * n + i] = (hx1p_complex64_t){scaled.re, -scaled.im};
            }
        }
    }
    return true;
}

/* Native AVX2 FP64 complex row dot-product: processes 2 complex64 (4 FP64 lanes) per YMM step. */
static hx1p_complex64_t avx2_residual_row(
    size_t n,
    const hx1p_complex64_t * restrict row,
    const hx1p_complex64_t * restrict solution,
    hx1p_complex64_t rhs)
{
    __m256d acc_re_im = _mm256_setzero_pd();
    const __m256d sign_mask = _mm256_set_pd(1.0, -1.0, 1.0, -1.0);
    size_t j = 0;
    for (; j + 2 <= n; j += 2) {
        const __m256d a = _mm256_loadu_pd((const double *)&row[j]);
        const __m256d x = _mm256_loadu_pd((const double *)&solution[j]);
        /* Duplicate real parts [xr0, xr0, xr1, xr1, ...] and imag parts [xi0, xi0, ...] */
        const __m256d x_re = _mm256_movedup_pd(x);
        const __m256d x_im = _mm256_permute_pd(x, 0xF);
        const __m256d a_swap = _mm256_permute_pd(a, 0x5);
        const __m256d real_term = _mm256_mul_pd(a, x_re);
        const __m256d imag_term = _mm256_mul_pd(_mm256_mul_pd(a_swap, x_im), sign_mask);
        acc_re_im = _mm256_add_pd(acc_re_im, _mm256_add_pd(real_term, imag_term));
    }
    _Alignas(64) double lanes[4];
    _mm256_store_pd(lanes, acc_re_im);
    double prod_re = lanes[0] + lanes[2];
    double prod_im = lanes[1] + lanes[3];
    for (; j < n; ++j) {
        prod_re += row[j].re * solution[j].re - row[j].im * solution[j].im;
        prod_im += row[j].re * solution[j].im + row[j].im * solution[j].re;
    }
    return (hx1p_complex64_t){rhs.re - prod_re, rhs.im - prod_im};
}

static bool calculate_residual(
    size_t n,
    const hx1p_complex64_t * restrict h,
    const hx1p_complex64_t * restrict b,
    const hx1p_complex64_t * restrict solution,
    hx1p_complex64_t * restrict residual,
    double b_norm,
    double *relative,
    double *l2)
{
    double worst = 0.0;
    double residual_l2 = 0.0;
    for (size_t i = 0; i < n; ++i) {
        residual[i] = avx2_residual_row(n, &h[i * n], solution, b[i]);
        const double magnitude = hypot(residual[i].re, residual[i].im);
        if (!isfinite(magnitude)) {
            return false;
        }
        worst = fmax(worst, magnitude);
        if (l2) {
            residual_l2 = hypot(residual_l2, magnitude);
        }
    }
    *relative = b_norm == 0.0 ? worst : worst / b_norm;
    if (l2) {
        *l2 = residual_l2;
    }
    return isfinite(*relative) && isfinite(residual_l2);
}

static hx1p_ir_status_t jacobi_refine(
    size_t n,
    const hx1p_complex64_t * restrict h,
    const hx1p_complex64_t * restrict b,
    hx1p_complex64_t * restrict solution,
    hx1p_complex64_t * restrict residual,
    double b_norm,
    hx1p_ir_result_t *result)
{
    for (size_t i = 0; i < n; ++i) {
        solution[i] = (hx1p_complex64_t){0.0, 0.0};
        residual[i] = b[i];
    }
    for (unsigned sweep = 0; sweep < HX1P_JACOBI_MAX_SWEEPS; ++sweep) {
        for (size_t i = 0; i < n; ++i) {
            const double diagonal = h[i * n + i].re;
            solution[i].re += (2.0 / 3.0) * (residual[i].re / diagonal);
            solution[i].im += (2.0 / 3.0) * (residual[i].im / diagonal);
        }
        ++result->jacobi_sweeps;
        if (!calculate_residual(n, h, b, solution, residual, b_norm, &result->relative_residual, NULL)) {
            return HX1P_IR_NONFINITE;
        }
        if (result->relative_residual < HX1P_IR_RELATIVE_LIMIT) {
            return HX1P_IR_CONVERGED;
        }
    }
    return HX1P_IR_NOT_CONVERGED;
}

hx1p_ir_status_t hx1p_oryon_ir_solve(
    size_t n,
    const hx1p_complex64_t * restrict h,
    const hx1p_complex64_t * restrict b,
    const double * restrict d,
    const hx1p_complex32_t * restrict inverse_scaled_h,
    hx1p_complex64_t * restrict solution,
    hx1p_complex64_t * restrict residual,
    hx1p_ir_result_t * restrict result)
{
    if (result) {
        *result = (hx1p_ir_result_t){-1.0, 0, 0};
    }
    if (!matrix_size_valid(n) || !h || !b || !d || !inverse_scaled_h ||
        !solution || !residual || !result) {
        return HX1P_IR_INVALID_INPUT;
    }
    double b_norm = 0.0;
    for (size_t i = 0; i < n; ++i) {
        const double diagonal = h[i * n + i].re;
        const double magnitude = hypot(b[i].re, b[i].im);
        if (!(diagonal > 0.0) || !isfinite(diagonal) || h[i * n + i].im != 0.0 ||
            d[i] != sqrt(diagonal) || !isfinite(magnitude)) {
            return HX1P_IR_INVALID_INPUT;
        }
        solution[i] = (hx1p_complex64_t){0.0, 0.0};
        b_norm = fmax(b_norm, magnitude);
    }
    double residual_l2 = 0.0;
    if (!calculate_residual(
        n, h, b, solution, residual, b_norm, &result->relative_residual, &residual_l2)) {
        return HX1P_IR_NONFINITE;
    }
    if (result->relative_residual < HX1P_IR_RELATIVE_LIMIT) {
        return HX1P_IR_CONVERGED;
    }
    for (unsigned sweep = 0; sweep < HX1P_IR_MAX_SWEEPS; ++sweep) {
        const double previous_l2 = residual_l2;
        for (size_t i = 0; i < n; ++i) {
            hx1p_complex64_t correction = {0.0, 0.0};
            for (size_t j = 0; j < n; ++j) {
                const hx1p_complex32_t p = inverse_scaled_h[i * n + j];
                const double rr = residual[j].re / d[j];
                const double ri = residual[j].im / d[j];
                correction.re += (double)p.re * rr - (double)p.im * ri;
                correction.im += (double)p.re * ri + (double)p.im * rr;
            }
            solution[i].re += correction.re / d[i];
            solution[i].im += correction.im / d[i];
        }
        ++result->sweeps;
        if (!calculate_residual(
            n, h, b, solution, residual, b_norm, &result->relative_residual, &residual_l2)) {
            return HX1P_IR_NONFINITE;
        }
        if (result->relative_residual < HX1P_IR_RELATIVE_LIMIT) {
            return HX1P_IR_CONVERGED;
        }
        if (residual_l2 > sqrt(0.95) * previous_l2) {
            break;
        }
    }
    return jacobi_refine(n, h, b, solution, residual, b_norm, result);
}

uint64_t hx1p_chain_splitmix64(uint64_t seed, uint64_t chain_id, uint64_t coordinate)
{
    uint64_t z = seed + UINT64_C(0x9e3779b97f4a7c15) * (chain_id + 1) +
                 UINT64_C(0xbf58476d1ce4e5b9) * (coordinate + 1);
    z = (z ^ (z >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    z = (z ^ (z >> 27)) * UINT64_C(0x94d049bb133111eb);
    return z ^ (z >> 31);
}

bool hx1p_chain_consider(hx1p_chain_winner_t *winner, hx1p_u128_t cost, uint64_t chain_id)
{
    const int comparison = winner->found ? hx1p_cost_cmp(cost, winner->cost) : -1;
    if (comparison < 0 || (comparison == 0 && chain_id < winner->chain_id)) {
        *winner = (hx1p_chain_winner_t){true, cost, chain_id};
        return true;
    }
    return false;
}
