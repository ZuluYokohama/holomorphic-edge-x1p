#ifndef HX1P_GATE1_HTP_H
#define HX1P_GATE1_HTP_H

#include "hx1p_numeric.h"

#define HX1P_HTP_MAX_DIMENSION 64u

typedef struct hx1p_htp hx1p_htp_t;

typedef enum {
    HX1P_HTP_BURST,
    HX1P_HTP_SUSTAINED
} hx1p_htp_vote_t;

typedef struct {
    const char *stage;
    uint64_t qnn_status;
    unsigned long win32_status;
    hx1p_htp_vote_t vote;
    const char *dcvs_power_mode;
    bool dcvs_vote_applied;
    bool dcvs_vote_released;
    size_t schur_calls;
    size_t graph_finalizations;
    size_t graph_executions;
    size_t graph_cache_hits;
    size_t bucket_count;
    size_t refinements;
    size_t jacobi_fallbacks;
    uint32_t last_padded_rows;
    uint32_t last_padded_inner;
    uint32_t last_padded_columns;
    uint64_t output_fingerprint;
    int64_t first_finalized_qpc;
} hx1p_htp_stats_t;

/* The caller owns the arena and keeps it and stats live until close. Use one thread per lane. */
hx1p_htp_t *hx1p_htp_open(hx1p_arena_t *arena, const wchar_t *dll_path, hx1p_htp_vote_t vote,
                         hx1p_htp_stats_t *stats);

/* A and B are k-by-n row-major. H is an independent FP64 reference for S - A^H B.
 * Oryon refines against the original system using the inverse of the HTP-derived
 * equilibrated Schur matrix. Read refinement->jacobi_sweeps to detect fallback.
 */
bool hx1p_htp_schur_refine(hx1p_htp_t *lane, size_t n, size_t k,
                          const hx1p_complex64_t *a, const hx1p_complex64_t *b,
                          const hx1p_complex64_t *s, const hx1p_complex64_t *h,
                          const hx1p_complex64_t *rhs, hx1p_complex64_t *solution,
                          hx1p_complex64_t *residual, hx1p_ir_result_t *refinement);

bool hx1p_htp_close(hx1p_htp_t *lane);

#endif
