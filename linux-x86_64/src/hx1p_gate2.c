#define _GNU_SOURCE
#include "hx1p_gate1_adreno.h"
#include "hx1p_numeric.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef struct {
    bool host_canaries;
    bool head_valid;
    bool tail_valid;
    bool head_falsified;
    bool tail_falsified;
    bool restored;
} gate2_guards_t;

typedef struct {
    const hx1p_wcnf_t *formula;
    const int8_t *reverse_assignment;
    hx1p_u128_t reverse_cost;
    bool has_reverse;
    uint32_t expected_chains;
    uint32_t count;
    bool trace_valid;
    hx1p_chain_winner_t trace_winner;
    uint64_t trace_fingerprint;
} gate2_capture_t;

typedef struct {
    const char *stage;
    bool native;
    bool passed;
    bool synthetic_wide;
    bool reverse_requested;
    bool trace_winner_matches;
    bool witness_written;
    bool process_peak_measured;
    size_t arena_reserved_bytes;
    size_t arena_high_water_bytes;
    size_t process_peak_working_set_bytes;
    hx1p_adreno_options_t options;
    hx1p_adreno_result_t gpu;
    gate2_guards_t guards;
    gate2_capture_t capture;
} gate2_run_t;

static bool decimal_u64(const char *text, uint64_t *out)
{
    if (!text || *text == '\0') return false;
    uint64_t v = 0;
    for (; *text; ++text) {
        if (*text < '0' || *text > '9') return false;
        uint64_t d = (uint64_t)(*text - '0');
        if (v > (UINT64_MAX - d) / 10u) return false;
        v = v * 10u + d;
    }
    *out = v;
    return true;
}

static bool no_existing_output(const char *path)
{
    struct stat st;
    return stat(path, &st) != 0 && errno == ENOENT;
}

static void falsify_canaries(gate2_guards_t *g)
{
    hx1p_arena_t probe;
    if (!hx1p_arena_init(&probe, 4u * 4096u)) {
        return;
    }
    uint64_t *head = (uint64_t *)probe.base;
    uint64_t *tail = (uint64_t *)(probe.base + probe.reserved_bytes - 2u * 4096u - sizeof(uint64_t));
    g->head_valid = hx1p_arena_ok(&probe);
    *head ^= 1u;
    g->head_falsified = !hx1p_arena_ok(&probe);
    *head = HX1P_CANARY;
    *tail ^= 1u;
    g->tail_falsified = !hx1p_arena_ok(&probe);
    *tail = HX1P_CANARY;
    g->restored = hx1p_arena_ok(&probe);
    g->tail_valid = g->restored;
    hx1p_arena_destroy(&probe);
}

static bool synthetic_wide_control(void)
{
    const uint64_t wide = UINT64_C(1) << 44;
    hx1p_chain_winner_t w = {0};
    hx1p_chain_consider(&w, (hx1p_u128_t){wide + 5, 0}, 10);
    hx1p_chain_consider(&w, (hx1p_u128_t){wide + 4, 0}, 200);
    hx1p_chain_consider(&w, (hx1p_u128_t){wide + 4, 0}, 65);
    return w.found && w.cost.hi == 0 && w.cost.lo == wide + 4 && w.chain_id == 65;
}

static bool read_reverse(const char *path, const hx1p_wcnf_t *formula, int8_t *assignment, hx1p_u128_t *cost)
{
    FILE *file = fopen(path, "rb");
    if (!file) return false;
    hx1p_u128_t claimed = {0, 0};
    bool ok = hx1p_witness_log(file, formula->variables, assignment, &claimed) &&
              hx1p_exact_witness(formula, assignment, cost) &&
              hx1p_cost_cmp(*cost, claimed) == 0;
    return fclose(file) == 0 && ok;
}

static bool reverse_cb(void *ctx, int8_t *assignment, hx1p_u128_t *cost)
{
    gate2_capture_t *cap = (gate2_capture_t *)ctx;
    if (!cap->has_reverse) return false;
    memcpy(assignment, cap->reverse_assignment, (size_t)cap->formula->variables + 1);
    *cost = cap->reverse_cost;
    return true;
}

static uint64_t mix_fp(uint64_t h, uint64_t v)
{
    h ^= v + UINT64_C(0x9e3779b97f4a7c15) + (h << 6) + (h >> 2);
    return h;
}

static void trace_cb(void *ctx, const hx1p_adreno_chain_trace_t *tr, const int8_t *assignment)
{
    gate2_capture_t *cap = (gate2_capture_t *)ctx;
    if (tr->chain_id != cap->count) {
        cap->trace_valid = false;
    }
    ++cap->count;
    cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, tr->chain_id);
    cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, tr->seed_bits);
    cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, ((uint64_t)tr->flags << 32) | tr->steps);
    cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, ((uint64_t)tr->milestones << 32) | tr->eval_count);
    cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, ((uint64_t)tr->residual_32_bits << 32) | tr->residual_40_bits);
    cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, tr->residual_48_bits);

    if (tr->flags & HX1P_ADRENO_HAS_WITNESS) {
        hx1p_u128_t exact = {0, 0};
        if (!assignment || !hx1p_exact_witness(cap->formula, assignment, &exact) ||
            hx1p_cost_cmp(exact, tr->cost) != 0) {
            cap->trace_valid = false;
        } else {
            hx1p_chain_consider(&cap->trace_winner, exact, tr->chain_id);
            cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, exact.lo);
            cap->trace_fingerprint = mix_fp(cap->trace_fingerprint, exact.hi);
        }
    }
}

static bool write_witness(const char *path, const hx1p_wcnf_t *formula, const int8_t *assignment, hx1p_u128_t cost)
{
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (fd < 0) return false;
    FILE *file = fdopen(fd, "wb");
    if (!file) {
        close(fd);
        return false;
    }
    char cost_str[40];
    hx1p_cost_format(cost, cost_str);
    bool ok = fprintf(file, "o %s\ns SATISFIABLE\nv ", cost_str) > 0;
    if (formula->variables == 0) {
        ok = ok && fputc('0', file) != EOF;
    }
    for (uint32_t v = 1; v <= formula->variables && ok; ++v) {
        ok = fputc(assignment[v] > 0 ? '1' : '0', file) != EOF;
    }
    ok = ok && fputc('\n', file) != EOF;
    return fclose(file) == 0 && ok;
}

static bool execute(gate2_run_t *run, hx1p_arena_t *arena, const char *const argv[])
{
    run->stage = "load_wcnf";
    hx1p_wcnf_t formula = {0};
    if (hx1p_wcnf_load(argv[1], arena, &formula) != HX1P_OK) {
        return false;
    }
    int8_t *witness = hx1p_arena_alloc(arena, (size_t)formula.variables + 1, 1, 8);
    int8_t *rev = hx1p_arena_alloc(arena, (size_t)formula.variables + 1, 1, 8);
    if (!witness || !rev) {
        run->stage = "arena_limit";
        return false;
    }
    run->capture = (gate2_capture_t){
        .formula = &formula,
        .reverse_assignment = rev,
        .expected_chains = run->options.chains,
        .trace_valid = true
    };
    if (run->reverse_requested) {
        run->stage = "load_reverse_witness";
        if (!read_reverse(argv[7], &formula, rev, &run->capture.reverse_cost)) {
            return false;
        }
        run->capture.has_reverse = true;
        run->options.reverse = reverse_cb;
    }
    run->options.context = &run->capture;
    run->options.trace = trace_cb;

    run->stage = "dispatch_swarm";
    if (hx1p_adreno_solve(&formula, arena, argv[2], &run->options, witness, &run->gpu) != HX1P_OK) {
        return false;
    }

    const hx1p_adreno_result_t *gpu = &run->gpu;
    const uint32_t dispatches = (run->options.chains + run->options.batch_stride - 1u) / run->options.batch_stride;
    run->trace_winner_matches = (gpu->found == run->capture.trace_winner.found) &&
                                (!gpu->found || (gpu->chain_id == run->capture.trace_winner.chain_id &&
                                                 hx1p_cost_cmp(gpu->cost, run->capture.trace_winner.cost) == 0));

    run->stage = "validate_dispatch_invariants";
    if (!run->capture.trace_valid || !run->trace_winner_matches || run->capture.count != run->options.chains ||
        gpu->chains_completed != run->options.chains || gpu->dispatches != dispatches || gpu->deadline_reached ||
        !gpu->guard_intact || !gpu->finite || !gpu->ordering_verified  ||
        !gpu->strict_math || !gpu->fp_contract_off || gpu->mem_flags != 17 ||
        gpu->map_write_flag != 2 || gpu->map_read_flag != 1 || gpu->accounted_bytes > HX1P_ARENA_LIMIT ||
        gpu->padded_lanes_checked != gpu->padded_lanes_clean ||
        gpu->padded_lanes_checked != dispatches * run->options.batch_stride - run->options.chains ||
        (run->reverse_requested && (gpu->reverse_received != 1 || gpu->reverse_accepted != 1 || !gpu->reverse_used))) {
        return false;
    }
    if (gpu->found) {
        run->stage = "write_exact_witness";
        hx1p_u128_t cost = {0, 0};
        run->witness_written = hx1p_exact_witness(&formula, witness, &cost) &&
                               hx1p_cost_cmp(cost, gpu->cost) == 0 &&
                               write_witness(argv[8], &formula, witness, cost);
        if (!run->witness_written) return false;
    }
    return true;
}

static const char *jb(bool v) { return v ? "true" : "false"; }

static void print_run(const gate2_run_t *run)
{
    const hx1p_adreno_result_t *g = &run->gpu;
    char cost_str[40] = "0";
    if (g->found) {
        hx1p_cost_format(g->cost, cost_str);
    }
    printf("{\"schema\":\"hx1p.gate2.v1\",\"passed\":%s,\"stage\":\"%s\",\"native_x86_64\":%s,"
           "\"chains\":%" PRIu32 ",\"batch_stride\":%" PRIu32 ",\"seed\":\"%" PRIu64 "\",\"max_steps\":%" PRIu32 ","
           "\"reverse_requested\":%s,\"witness_written\":%s,\"trace_winner_matches\":%s,\"synthetic_wide\":%s,"
           "\"device\":\"%s\",\"driver\":\"%s\",\"found\":%s,\"cost\":\"%s\",\"winner_chain_id\":%" PRIu64 ","
           "\"dispatches\":%" PRIu32 ",\"chains_completed\":%" PRIu32 ",\"eval_count\":%" PRIu64 ","
           "\"stagnated_at_48\":%" PRIu32 ",\"baseline_at_32\":%" PRIu32 ",\"checked_at_40\":%" PRIu32 ","
           "\"checked_at_48\":%" PRIu32 ",\"strikes_at_40\":%" PRIu32 ",\"strikes_at_48\":%" PRIu32 ","
           "\"padded_lanes_checked\":%" PRIu32 ",\"padded_lanes_clean\":%" PRIu32 ","
           "\"reverse_received\":%" PRIu32 ",\"reverse_accepted\":%" PRIu32 ",\"reverse_used\":%" PRIu32 ","
           "\"chain_trace_fingerprint\":\"%" PRIu64 "\",\"kernel_ns\":%" PRIu64 ","
           "\"guard_intact\":%s,\"finite\":%s,\"ordering_verified\":%s,\"mem_flags\":%" PRIu64 ","
           "\"host_guards\":{\"canaries\":%s,\"head_valid\":%s,\"tail_valid\":%s,\"head_falsified\":%s,"
           "\"tail_falsified\":%s,\"restored\":%s},\"memory\":{\"arena_reserved_bytes\":%zu,"
           "\"arena_high_water_bytes\":%zu,\"gpu_buffer_bytes\":%zu,\"accounted_bytes\":%zu,"
           "\"process_peak_working_set_bytes\":%zu,\"measured\":%s}}\n",
           jb(run->passed), run->stage, jb(run->native),
           run->options.chains, run->options.batch_stride, run->options.seed, run->options.max_steps,
           jb(run->reverse_requested), jb(run->witness_written), jb(run->trace_winner_matches), jb(run->synthetic_wide),
           g->device_name, g->driver, jb(g->found), cost_str, g->chain_id,
           g->dispatches, g->chains_completed, g->eval_count,
           g->stagnated_at_48, g->baseline_at_32, g->checked_at_40,
           g->checked_at_48, g->strikes_at_40, g->strikes_at_48,
           g->padded_lanes_checked, g->padded_lanes_clean,
           g->reverse_received, g->reverse_accepted, g->reverse_used,
           g->chain_trace_fingerprint, g->kernel_ns,
           jb(g->guard_intact), jb(g->finite), jb(g->ordering_verified), g->mem_flags,
           jb(run->guards.host_canaries), jb(run->guards.head_valid), jb(run->guards.tail_valid),
           jb(run->guards.head_falsified), jb(run->guards.tail_falsified), jb(run->guards.restored),
           run->arena_reserved_bytes, run->arena_high_water_bytes, g->gpu_buffer_bytes, g->accounted_bytes,
           run->process_peak_working_set_bytes, jb(run->process_peak_measured));
}

int main(int argc, char **argv)
{
    gate2_run_t run = {.stage = "validate_arguments"};
    uint64_t count = 0, stride = 0, seed = 0, steps = 0;
    if (argc != 9 || !decimal_u64(argv[3], &count) || (count != 192 && count != 229) ||
        !decimal_u64(argv[4], &stride) || (stride != 64 && stride != count) || !decimal_u64(argv[5], &seed) ||
        !decimal_u64(argv[6], &steps) || steps == 0 || steps > 4096 || !no_existing_output(argv[8])) {
        fputs("Usage: hx1p_gate2 <wcnf> <kernel.cl> <192|229> <count|64> <seed> <steps> <reverse-witness|-> <new-output-witness>\n", stderr);
        return 2;
    }
    run.options = (hx1p_adreno_options_t){
        .chains = (uint32_t)count,
        .batch_stride = (uint32_t)stride,
        .seed = seed,
        .max_steps = (uint32_t)steps,
        .memory_limit_bytes = HX1P_ARENA_LIMIT
    };
    run.reverse_requested = strcmp(argv[7], "-") != 0;
    run.native = true;

    hx1p_arena_t arena = {0};
    run.stage = "allocate_guarded_arena";
    if (hx1p_arena_init(&arena, HX1P_ARENA_LIMIT / 2)) {
        falsify_canaries(&run.guards);
        run.synthetic_wide = synthetic_wide_control();
        const bool executed = execute(&run, &arena, (const char *const *)argv);
        run.guards.host_canaries = hx1p_arena_ok(&arena) && hx1p_arena_guards_intact(&arena);
        run.arena_reserved_bytes = arena.reserved_bytes;
        run.arena_high_water_bytes = arena.high_water_bytes;
        run.process_peak_measured = hx1p_process_peak_rss(&run.process_peak_working_set_bytes);
        if (executed) {
            run.stage = "validate_guard_and_memory_evidence";
            run.passed = run.guards.host_canaries && run.guards.head_valid && run.guards.tail_valid &&
                         run.guards.head_falsified && run.guards.tail_falsified && run.guards.restored &&
                         run.process_peak_measured && run.synthetic_wide;
            if (run.passed) run.stage = "passed";
        }
    }
    print_run(&run);
    hx1p_arena_destroy(&arena);
    return run.passed ? 0 : 1;
}
