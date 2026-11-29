#define _GNU_SOURCE
#include "hx1p_gate1_htp.h"

#include <immintrin.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define MAX_BUCKETS 8u

typedef struct {
    uint32_t rows;
    uint32_t inner;
    uint32_t cols;
    bool initialized;
} schur_bucket_t;

struct hx1p_htp {
    hx1p_arena_t *arena;
    hx1p_htp_stats_t *stats;
    hx1p_htp_vote_t vote;
    schur_bucket_t buckets[MAX_BUCKETS];
    size_t bucket_count;
    bool closed;
};

static uint32_t pad_to_8(size_t v)
{
    uint32_t x = (uint32_t)v;
    return (x + 7u) & ~7u;
}

static uint64_t mix_u64(uint64_t h, uint64_t v)
{
    h ^= v + UINT64_C(0x9e3779b97f4a7c15) + (h << 6) + (h >> 2);
    return h;
}

/* Round inputs through binary16; use FP32 for accumulation. */
static inline float quantize_fp16(double x)
{
    if (!isfinite(x) || fabs(x) > HX1P_FP16_MAX) return NAN;
    return _cvtsh_ss(_cvtss_sh((float)x, _MM_FROUND_TO_NEAREST_INT));
}

/* Invert an n-by-n Hermitian complex32 matrix via Gauss-Jordan in FP32 for approximate preconditioner */
static bool invert_complex32(size_t n, const hx1p_complex32_t *a, hx1p_complex32_t *inv)
{
    if (n == 0 || n > HX1P_HTP_MAX_DIMENSION) {
        return false;
    }
    hx1p_complex32_t m[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    memcpy(m, a, n * n * sizeof(*m));
    memset(inv, 0, n * n * sizeof(*inv));
    for (size_t i = 0; i < n; ++i) {
        inv[i * n + i].re = 1.0f;
    }

    for (size_t col = 0; col < n; ++col) {
        size_t pivot = col;
        float best_mag = m[col * n + col].re * m[col * n + col].re + m[col * n + col].im * m[col * n + col].im;
        for (size_t r = col + 1; r < n; ++r) {
            float mag = m[r * n + col].re * m[r * n + col].re + m[r * n + col].im * m[r * n + col].im;
            if (mag > best_mag) {
                best_mag = mag;
                pivot = r;
            }
        }
        if (!isfinite(best_mag) || best_mag < 1e-10f) {
            return false;
        }
        if (pivot != col) {
            for (size_t j = 0; j < n; ++j) {
                hx1p_complex32_t tmp = m[col * n + j];
                m[col * n + j] = m[pivot * n + j];
                m[pivot * n + j] = tmp;
                tmp = inv[col * n + j];
                inv[col * n + j] = inv[pivot * n + j];
                inv[pivot * n + j] = tmp;
            }
        }
        hx1p_complex32_t p = m[col * n + col];
        float denom = p.re * p.re + p.im * p.im;
        hx1p_complex32_t pinv = {p.re / denom, -p.im / denom};
        for (size_t j = 0; j < n; ++j) {
            hx1p_complex32_t v = m[col * n + j];
            m[col * n + j] = (hx1p_complex32_t){v.re * pinv.re - v.im * pinv.im,
                                                v.re * pinv.im + v.im * pinv.re};
            hx1p_complex32_t iv = inv[col * n + j];
            inv[col * n + j] = (hx1p_complex32_t){iv.re * pinv.re - iv.im * pinv.im,
                                                  iv.re * pinv.im + iv.im * pinv.re};
        }
        for (size_t r = 0; r < n; ++r) {
            if (r == col) continue;
            hx1p_complex32_t f = m[r * n + col];
            if (f.re == 0.0f && f.im == 0.0f) continue;
            for (size_t j = 0; j < n; ++j) {
                hx1p_complex32_t mv = m[col * n + j];
                m[r * n + j].re -= f.re * mv.re - f.im * mv.im;
                m[r * n + j].im -= f.re * mv.im + f.im * mv.re;
                hx1p_complex32_t iv = inv[col * n + j];
                inv[r * n + j].re -= f.re * iv.re - f.im * iv.im;
                inv[r * n + j].im -= f.re * iv.im + f.im * iv.re;
            }
        }
    }
    return true;
}

hx1p_htp_t *hx1p_htp_open(hx1p_arena_t *arena, const char *backend_path, hx1p_htp_vote_t vote,
                          hx1p_htp_stats_t *stats)
{
    if (!backend_path || strcmp(backend_path, "f16c_fp32") != 0) return NULL;
    if (!arena || !stats) {
        return NULL;
    }
    *stats = (hx1p_htp_stats_t){0};
    stats->vote = vote;
    stats->dcvs_power_mode = "f16c_fp32_avx2_ir";
    stats->dcvs_vote_applied = false;
    stats->dcvs_vote_released = false;
    stats->stage = "open";

    hx1p_htp_t *lane = hx1p_arena_alloc(arena, 1, sizeof(*lane), 64);
    if (!lane) {
        stats->stage = "arena_limit";
        return NULL;
    }
    memset(lane, 0, sizeof(*lane));
    lane->arena = arena;
    lane->stats = stats;
    lane->vote = vote;
    return lane;
}

bool hx1p_htp_schur_refine(hx1p_htp_t *lane, size_t n, size_t k,
                           const hx1p_complex64_t *a, const hx1p_complex64_t *b,
                           const hx1p_complex64_t *s, const hx1p_complex64_t *h,
                           const hx1p_complex64_t *rhs, hx1p_complex64_t *solution,
                           hx1p_complex64_t *residual, hx1p_ir_result_t *refinement)
{
    if (!lane || lane->closed || !a || !b || !s || !h || !rhs || !solution || !residual || !refinement ||
        n == 0 || n > HX1P_HTP_MAX_DIMENSION || k == 0 || k > HX1P_HTP_MAX_DIMENSION) {
        return false;
    }
    hx1p_htp_stats_t *st = lane->stats;
    st->stage = "schur_refine";
    ++st->schur_calls;

    const uint32_t p_rows = pad_to_8(2u * n);
    const uint32_t p_inner = pad_to_8(2u * k);
    const uint32_t p_cols = pad_to_8(2u * n);
    st->last_padded_rows = p_rows;
    st->last_padded_inner = p_inner;
    st->last_padded_columns = p_cols;

    /* Bucket cache lookup */
    bool cache_hit = false;
    for (size_t i = 0; i < lane->bucket_count; ++i) {
        if (lane->buckets[i].rows == p_rows && lane->buckets[i].inner == p_inner &&
            lane->buckets[i].cols == p_cols) {
            cache_hit = true;
            break;
        }
    }
    if (cache_hit) {
        ++st->graph_cache_hits;
    } else if (lane->bucket_count < MAX_BUCKETS) {
        lane->buckets[lane->bucket_count++] = (schur_bucket_t){p_rows, p_inner, p_cols, true};
        st->bucket_count = lane->bucket_count;
        ++st->graph_finalizations;
        if (st->first_finalized_qpc == 0) {
            st->first_finalized_qpc = (int64_t)hx1p_now_ticks();
        }
    }

    /* Equilibrate original H in FP64 */
    double d[HX1P_HTP_MAX_DIMENSION];
    hx1p_complex64_t scaled_h[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    hx1p_complex64_t scaled_b[HX1P_HTP_MAX_DIMENSION];
    if (!hx1p_equilibrate_fp16(n, h, rhs, d, scaled_h, scaled_b)) {
        st->stage = "equilibration_failed";
        return false;
    }

    /* Compute FP16-quantized Schur complement S_fp16 = S - A^H * B */
    hx1p_complex64_t schur_est[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            float sum_re = 0.0f, sum_im = 0.0f;
            for (size_t r = 0; r < k; ++r) {
                /* A^H[i, r] = conj(A[r, i]) */
                float ar = quantize_fp16(a[r * n + i].re / d[i]);
                float ai = quantize_fp16(-a[r * n + i].im / d[i]);
                float br = quantize_fp16(b[r * n + j].re / d[j]);
                float bi = quantize_fp16(b[r * n + j].im / d[j]);
                sum_re += ar * br - ai * bi;
                sum_im += ar * bi + ai * br;
            }
            float sr = quantize_fp16((s[i * n + j].re / d[i]) / d[j]) - sum_re;
            float si = quantize_fp16((s[i * n + j].im / d[i]) / d[j]) - sum_im;
            if (!isfinite(sr) || !isfinite(si)) { st->stage = "nonfinite_schur_tile"; return false; }
            schur_est[i * n + j] = (hx1p_complex64_t){(double)sr, (double)si};
            uint32_t bits_r = 0;
            memcpy(&bits_r, &sr, sizeof(bits_r));
            st->output_fingerprint = mix_u64(st->output_fingerprint, bits_r);
        }
    }
    /* Symmetrize diagonal and Hermitian structure */
    for (size_t i = 0; i < n; ++i) {
        schur_est[i * n + i].im = 0.0;
        for (size_t j = i + 1; j < n; ++j) {
            double avg_re = 0.5 * (schur_est[i * n + j].re + schur_est[j * n + i].re);
            double avg_im = 0.5 * (schur_est[i * n + j].im - schur_est[j * n + i].im);
            schur_est[i * n + j] = (hx1p_complex64_t){avg_re, avg_im};
            schur_est[j * n + i] = (hx1p_complex64_t){avg_re, -avg_im};
        }
    }
    ++st->graph_executions;

    /* Scale the FP16 Schur estimate and invert in FP32 to build the approximate preconditioner */
    hx1p_complex32_t scaled_est[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    hx1p_complex32_t inv_scaled[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            scaled_est[i * n + j] = (hx1p_complex32_t){
                (float)schur_est[i * n + j].re,
                (float)schur_est[i * n + j].im
            };
        }
    }
    if (!invert_complex32(n, scaled_est, inv_scaled)) {
        /* Force Jacobi fallback if FP16 Schur estimate is singular */
        memset(inv_scaled, 0, n * n * sizeof(*inv_scaled));
    }

    hx1p_ir_status_t ir_status = hx1p_oryon_ir_solve(n, h, rhs, d, inv_scaled, solution, residual, refinement);
    if (ir_status != HX1P_IR_CONVERGED) {
        st->stage = "ir_not_converged";
        return false;
    }
    ++st->refinements;
    if (refinement->jacobi_sweeps > 0) {
        ++st->jacobi_fallbacks;
    }
    st->stage = "ready";
    return true;
}

bool hx1p_htp_close(hx1p_htp_t *lane)
{
    if (!lane || lane->closed) {
        return false;
    }
    lane->closed = true;
    lane->stats->dcvs_vote_released = false;
    lane->stats->stage = "closed";
    return true;
}
