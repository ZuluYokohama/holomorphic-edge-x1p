#ifndef HX1P_GATE1_ADRENO_H
#define HX1P_GATE1_ADRENO_H

#include "hx1p_wcnf.h"

/* Callbacks use variables + 1 entries, with slot zero unused. */
typedef bool (*hx1p_adreno_reverse_fn)(void *context, int8_t *assignment, hx1p_u128_t *cost);
typedef void (*hx1p_adreno_publish_fn)(void *context, const int8_t *assignment,
                                     hx1p_u128_t cost, uint64_t chain_id,
                                     const double *confidence);

enum {
    HX1P_ADRENO_HAS_WITNESS = 1,
    HX1P_ADRENO_NONFINITE = 2,
    HX1P_ADRENO_STAGNATED_48 = 4,
    HX1P_ADRENO_REVERSE_USED = 8
};

enum {
    HX1P_ADRENO_BASELINE_32 = 1,
    HX1P_ADRENO_CHECK_40 = 2,
    HX1P_ADRENO_CHECK_48 = 4,
    HX1P_ADRENO_STRIKE_40 = 8,
    HX1P_ADRENO_STRIKE_48 = 16
};

typedef struct {
    uint64_t chain_id;
    uint64_t seed_bits;
    hx1p_u128_t cost;
    uint32_t steps;
    uint32_t eval_count;
    uint32_t flags;
    uint32_t milestones;
    uint32_t residual_32_bits;
    uint32_t residual_40_bits;
    uint32_t residual_48_bits;
    bool assignment_zero;
} hx1p_adreno_chain_trace_t;

/* Trace and assignment are borrowed until the callback returns. */
typedef void (*hx1p_adreno_trace_fn)(void *context, const hx1p_adreno_chain_trace_t *trace,
                                   const int8_t *assignment);

typedef struct {
    uint64_t seed;
    uint32_t chains;
    uint32_t batch_stride;
    uint32_t max_steps;
    /* Absolute Windows QPC deadline. Zero leaves dispatches unbounded in time. */
    uint64_t deadline_qpc;
    /* Zero selects HX1P_ARENA_LIMIT. Counts committed host and explicit CL bytes. */
    size_t memory_limit_bytes;
    hx1p_adreno_reverse_fn reverse;
    hx1p_adreno_publish_fn publish;
    void *context;
    hx1p_adreno_trace_fn trace;
    /* Study runs keep one compiled device session across consecutive global chain IDs. */
    bool continuous;
    bool (*stop)(void *context);
    uint32_t shard_steps;
} hx1p_adreno_options_t;

typedef struct {
    const char *stage;
    int32_t opencl_status;
    char device_name[128];
    char driver[128];
    const char *build_options;
    char observed_build_options[128];
    bool found;
    bool deadline_reached;
    bool stop_requested;
    bool guard_intact;
    bool finite;
    bool ordering_verified;
    bool unified_memory;
    bool strict_math;
    bool fp_contract_off;
    hx1p_u128_t cost;
    uint64_t chain_id;
    uint64_t eval_count;
    uint64_t kernel_ns;
    uint64_t host_dispatch_ns;
    uint64_t max_host_dispatch_ns;
    uint64_t first_profile_fault_start_ns;
    uint64_t first_profile_fault_end_ns;
    uint64_t first_profile_fault_host_ns;
    const char *first_profile_fault;
    int32_t first_profile_fault_status;
    uint32_t first_profile_fault_dispatch;
    uint32_t profiled_dispatches;
    uint32_t invalid_profiles;
    uint32_t unavailable_profiles;
    uint32_t batches;
    uint32_t completed_batches;
    uint32_t partial_batches;
    uint32_t validated_shards;
    uint64_t setup_finished_qpc;
    uint64_t first_dispatch_qpc;
    uint64_t last_complete_qpc;
    uint64_t first_verified_qpc;
    uint64_t winning_verified_qpc;
    uint64_t chain_trace_fingerprint;
    uint32_t chains_completed;
    uint32_t dispatches;
    uint32_t stagnated_at_48;
    uint32_t baseline_at_32;
    uint32_t checked_at_40;
    uint32_t checked_at_48;
    uint32_t strikes_at_40;
    uint32_t strikes_at_48;
    uint32_t abstentions_no_witness;
    uint32_t zero_device_assignments;
    uint32_t padded_lanes_checked;
    uint32_t padded_lanes_clean;
    uint32_t host_verified;
    uint32_t late_verified;
    uint32_t reverse_received;
    uint32_t reverse_accepted;
    uint32_t reverse_used;
    uint32_t map_writes;
    uint32_t map_reads;
    uint32_t unmap_fences;
    uint32_t kernel_fences;
    uint32_t free_variables;
    uint64_t mem_flags;
    uint64_t map_write_flag;
    uint64_t map_read_flag;
    size_t gpu_buffer_bytes;
    size_t accounted_bytes;
} hx1p_adreno_result_t;

/*
 * Assignment has variables + 1 entries. A successful dispatch can have no
 * candidate. A published assignment has passed exact cost verification
 * against formula. Confidence reflects verified chains seen when published.
 */
hx1p_result_t hx1p_adreno_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                               const wchar_t *kernel_path, const hx1p_adreno_options_t *options,
                               int8_t *assignment, hx1p_adreno_result_t *result);

/* r2 memory planner: upper bounds for one session, computed from the whole formula
   (the active graph after level-0 fixing is never larger). */
size_t hx1p_adreno_host_bytes(const hx1p_wcnf_t *formula);
size_t hx1p_adreno_device_bytes(const hx1p_wcnf_t *formula, uint32_t batch_stride, bool segmented);

#endif
