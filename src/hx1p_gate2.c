#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <psapi.h>

#include <inttypes.h>
#include <string.h>

#include "hx1p_gate1_adreno.h"
#include "hx1p_numeric.h"

#if defined(_M_ARM64EC)
#error Gate 2 requires native Windows ARM64.
#endif

enum { GATE2_PAGE = 4096, GATE2_MAX_VARIABLES = 4096 };

typedef struct {
    const hx1p_wcnf_t *formula;
    hx1p_adreno_chain_trace_t *traces;
    int8_t *chain_assignments;
    size_t count;
    size_t capacity;
    size_t assignment_bytes;
    const int8_t *reverse_assignment;
    hx1p_u128_t reverse_cost;
    uint32_t reverse_reads;
    bool trace_valid;
} gate2_capture;

typedef struct {
    MEMORY_BASIC_INFORMATION head;
    MEMORY_BASIC_INFORMATION tail;
    bool head_valid;
    bool tail_valid;
    bool head_falsified;
    bool tail_falsified;
    bool restored;
    bool host_canaries;
} gate2_guards;

typedef struct {
    bool found;
    uint64_t exact_chain;
    hx1p_u128_t exact_cost;
    uint64_t first_above_clamp;
    uint32_t above_clamp;
    bool differing_wide_costs;
    bool defeats_clamp;
} gate2_election;

static bool decimal_u64(const wchar_t *text, uint64_t *out)
{
    uint64_t value = 0;
    if (!*text) return false;
    for (; *text; ++text) {
        if (*text < L'0' || *text > L'9') return false;
        const uint64_t digit = (uint64_t)(*text - L'0');
        if (value > (UINT64_MAX - digit) / 10) return false;
        value = value * 10 + digit;
    }
    *out = value;
    return true;
}

static bool native_arm64(void)
{
    USHORT process = 0;
    USHORT machine = 0;
    return IsWow64Process2(GetCurrentProcess(), &process, &machine) &&
           process == IMAGE_FILE_MACHINE_UNKNOWN && machine == IMAGE_FILE_MACHINE_ARM64;
}

static bool no_existing_output(const wchar_t *path)
{
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES) return false;
    const DWORD error = GetLastError();
    return error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND;
}

static bool guard_at(const hx1p_arena_t *arena, const unsigned char *address,
                     const unsigned char *inside, MEMORY_BASIC_INFORMATION *result)
{
    MEMORY_BASIC_INFORMATION interior;
    return VirtualQuery(address, result, sizeof(*result)) == sizeof(*result) &&
           VirtualQuery(inside, &interior, sizeof(interior)) == sizeof(interior) &&
           result->AllocationBase == arena->reservation && result->BaseAddress == address &&
           result->AllocationProtect == PAGE_NOACCESS && result->State == MEM_RESERVE &&
           (result->Protect == 0 || result->Protect == PAGE_NOACCESS) && result->RegionSize == GATE2_PAGE &&
           interior.AllocationBase == arena->reservation && interior.State == MEM_COMMIT &&
           interior.Protect == PAGE_READWRITE;
}

static void inspect_guards(const hx1p_arena_t *arena, gate2_guards *guards)
{
    const unsigned char *last_guard = arena->reservation + arena->reserved_bytes - GATE2_PAGE;
    guards->head_valid = guard_at(arena, arena->reservation, arena->base, &guards->head);
    guards->tail_valid = guard_at(arena, last_guard, last_guard - 1, &guards->tail);
    guards->host_canaries = hx1p_arena_ok(arena);
}

static void falsify_canaries(gate2_guards *out)
{
    hx1p_arena_t disposable;
    if (!hx1p_arena_init(&disposable, 3u * GATE2_PAGE)) return;
    const bool initially_intact = hx1p_arena_ok(&disposable);
    uint64_t *head = (uint64_t *)disposable.base;
    uint64_t *tail = (uint64_t *)(disposable.base + GATE2_PAGE - sizeof(*tail));
    *head ^= UINT64_C(1);
    out->head_falsified = initially_intact && *tail == HX1P_CANARY && !hx1p_arena_ok(&disposable);
    *head ^= UINT64_C(1);
    const bool head_restored = hx1p_arena_ok(&disposable);
    *tail ^= UINT64_C(1);
    out->tail_falsified = head_restored && *head == HX1P_CANARY && !hx1p_arena_ok(&disposable);
    *tail ^= UINT64_C(1);
    out->restored = hx1p_arena_ok(&disposable);
    hx1p_arena_destroy(&disposable);
}

static bool read_reverse(const wchar_t *path, const hx1p_wcnf_t *formula, int8_t *assignment, hx1p_u128_t *cost)
{
    FILE *file = NULL;
    if (_wfopen_s(&file, path, L"rb") != 0 || !file) return false;
    hx1p_u128_t claimed;
    const bool equal = hx1p_witness_log(file, formula->variables, assignment, &claimed) &&
        hx1p_exact_witness(formula, assignment, cost) && hx1p_cost_cmp(*cost, claimed) == 0;
    return fclose(file) == 0 && equal;
}

static bool send_reverse(void *context, int8_t *assignment, hx1p_u128_t *cost)
{
    gate2_capture *capture = context;
    if (!capture->reverse_assignment || capture->reverse_reads) return false;
    memcpy(assignment, capture->reverse_assignment, capture->assignment_bytes);
    *cost = capture->reverse_cost;
    ++capture->reverse_reads;
    return true;
}

static void collect_trace(void *context, const hx1p_adreno_chain_trace_t *trace, const int8_t *assignment)
{
    gate2_capture *capture = context;
    if (!trace || !assignment || capture->count == capture->capacity || trace->chain_id != capture->count) {
        capture->trace_valid = false;
        return;
    }
    const bool found = (trace->flags & HX1P_ADRENO_HAS_WITNESS) != 0;
    capture->trace_valid = capture->trace_valid && trace->assignment_zero == !found;
    if (found) {
        hx1p_u128_t actual;
        capture->trace_valid = capture->trace_valid && hx1p_exact_witness(capture->formula, assignment, &actual) &&
                               hx1p_cost_cmp(trace->cost, actual) == 0;
    } else {
        for (size_t i = 1; i < capture->assignment_bytes; ++i) {
            capture->trace_valid = capture->trace_valid && assignment[i] == 0;
        }
    }
    capture->traces[capture->count] = *trace;
    memcpy(capture->chain_assignments + capture->count * capture->assignment_bytes,
           assignment, capture->assignment_bytes);
    ++capture->count;
}

static gate2_election trace_election(const gate2_capture *capture)
{
    gate2_election election = {0};
    const hx1p_u128_t clamp = {UINT64_C(1) << 44, 0};
    hx1p_u128_t first_cost = {0};
    for (size_t i = 0; i < capture->count; ++i) {
        const hx1p_adreno_chain_trace_t *trace = &capture->traces[i];
        if ((trace->flags & HX1P_ADRENO_HAS_WITNESS) == 0) continue;
        if (!election.found || hx1p_cost_cmp(trace->cost, election.exact_cost) < 0) {
            election.found = true;
            election.exact_cost = trace->cost;
            election.exact_chain = trace->chain_id;
        }
        if (hx1p_cost_cmp(trace->cost, clamp) > 0) {
            if (election.above_clamp == 0) {
                first_cost = trace->cost;
                election.first_above_clamp = trace->chain_id;
            } else if (hx1p_cost_cmp(trace->cost, first_cost) != 0) {
                election.differing_wide_costs = true;
            }
            ++election.above_clamp;
        }
    }
    election.defeats_clamp = election.differing_wide_costs && hx1p_cost_cmp(election.exact_cost, clamp) > 0 &&
                            election.exact_chain != election.first_above_clamp;
    return election;
}

static bool synthetic_wide_control(void)
{
    hx1p_chain_winner_t winner = {0};
    const hx1p_u128_t high = {0, 2};
    const hx1p_u128_t lower = {UINT64_MAX, 1};
    return hx1p_chain_consider(&winner, high, 0) && hx1p_chain_consider(&winner, lower, UINT64_C(1) << 40) &&
           hx1p_chain_consider(&winner, lower, 17) && !hx1p_chain_consider(&winner, lower, 18) &&
           winner.chain_id == 17 && hx1p_cost_cmp(winner.cost, lower) == 0;
}

static bool write_witness(const wchar_t *path, const gate2_capture *capture, const int8_t *assignment, hx1p_u128_t cost)
{
    FILE *file = NULL;
    if (_wfopen_s(&file, path, L"wbx") != 0 || !file) return false;
    char text[40];
    hx1p_cost_format(cost, text);
    bool ok = fprintf(file, "o %s\ns SATISFIABLE\nv ", text) >= 0;
    for (size_t i = 1; i < capture->assignment_bytes && ok; ++i) {
        ok = (assignment[i] == 1 || assignment[i] == -1) && fputc(assignment[i] > 0 ? '1' : '0', file) != EOF;
    }
    ok = fputc('\n', file) != EOF && ok;
    ok = fclose(file) == 0 && ok;
    if (!ok) (void)DeleteFileW(path);
    return ok;
}

static const char *jbool(bool value) { return value ? "true" : "false"; }

static void jstring(const char *value)
{
    if (!value) { fputs("null", stdout); return; }
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)value; *p; ++p) {
        if (*p == '"' || *p == '\\') putchar('\\');
        if (*p < 32 || *p >= 127) printf("\\u%04x", (unsigned int)*p);
        else putchar(*p);
    }
    putchar('"');
}

static void jcost(bool found, hx1p_u128_t cost)
{
    char text[40];
    hx1p_cost_format(cost, text);
    jstring(found ? text : NULL);
}

static void trace_json(const gate2_capture *capture)
{
    putchar('[');
    for (size_t i = 0; i < capture->count; ++i) {
        const hx1p_adreno_chain_trace_t *trace = &capture->traces[i];
        const bool found = (trace->flags & HX1P_ADRENO_HAS_WITNESS) != 0;
        printf("%s{\"chain_id\":%" PRIu64 ",\"seed_bits\":\"%016" PRIx64 "\",\"steps\":%" PRIu32
               ",\"eval_count\":%" PRIu32 ",\"flags\":%" PRIu32 ",\"milestones\":%" PRIu32
               ",\"residual_32_bits\":%" PRIu32 ",\"residual_40_bits\":%" PRIu32
               ",\"residual_48_bits\":%" PRIu32 ",\"assignment_zero\":%s,\"cost\":",
               i ? "," : "", trace->chain_id, trace->seed_bits, trace->steps, trace->eval_count, trace->flags,
               trace->milestones, trace->residual_32_bits, trace->residual_40_bits, trace->residual_48_bits,
               jbool(trace->assignment_zero));
        jcost(found, trace->cost);
        fputs(",\"assignment\":", stdout);
        if (found) {
            const int8_t *assignment = capture->chain_assignments + i * capture->assignment_bytes;
            putchar('"');
            for (size_t v = 1; v < capture->assignment_bytes; ++v) putchar(assignment[v] > 0 ? '1' : '0');
            putchar('"');
        } else {
            fputs("null", stdout);
        }
        putchar('}');
    }
    putchar(']');
}

typedef struct {
    const char *stage;
    hx1p_adreno_options_t options;
    hx1p_adreno_result_t gpu;
    gate2_capture capture;
    gate2_guards guards;
    gate2_election election;
    size_t arena_reserved_bytes;
    size_t arena_high_water_bytes;
    size_t process_peak_working_set_bytes;
    bool process_peak_measured;
    bool native;
    bool reverse_requested;
    bool reverse_file_verified;
    bool witness_written;
    bool synthetic_wide;
    bool trace_winner_matches;
    bool passed;
} gate2_run;

static void print_run(const gate2_run *run)
{
    const hx1p_adreno_result_t *gpu = &run->gpu;
    const gate2_guards *guards = &run->guards;
    printf("{\"schema\":\"hhx.gate2.native.v1\",\"passed\":%s,\"native_arm64\":%s,\"stage\":",
           jbool(run->passed), jbool(run->native));
    jstring(run->stage);
    fputs(",\"device_stage\":", stdout);
    jstring(gpu->stage);
    printf(",\"chains\":%" PRIu32 ",\"batch_stride\":%" PRIu32 ",\"seed\":\"%" PRIu64
           "\",\"max_steps\":%" PRIu32 ",\"found\":%s,\"cost\":",
           run->options.chains, run->options.batch_stride, run->options.seed, run->options.max_steps, jbool(gpu->found));
    jcost(gpu->found, gpu->cost);
    if (gpu->found) printf(",\"chain_id\":%" PRIu64, gpu->chain_id);
    else fputs(",\"chain_id\":null", stdout);
    printf(",\"chain_trace_fingerprint\":\"%016" PRIx64 "\",\"eval_count\":%" PRIu64
           ",\"stagnated_at_48\":%" PRIu32 ",\"chains_completed\":%" PRIu32 ",\"dispatches\":%" PRIu32
           ",\"host_verified\":%" PRIu32 ",\"free_variables\":%" PRIu32 ",\"baseline_at_32\":%" PRIu32
           ",\"checked_at_40\":%" PRIu32 ",\"checked_at_48\":%" PRIu32 ",\"strikes_at_40\":%" PRIu32
           ",\"strikes_at_48\":%" PRIu32 ",\"abstentions_no_witness\":%" PRIu32
           ",\"zero_device_assignments\":%" PRIu32 ",\"padded_lanes_checked\":%" PRIu32
           ",\"padded_lanes_clean\":%" PRIu32,
           gpu->chain_trace_fingerprint, gpu->eval_count, gpu->stagnated_at_48, gpu->chains_completed,
           gpu->dispatches, gpu->host_verified, gpu->free_variables, gpu->baseline_at_32, gpu->checked_at_40,
           gpu->checked_at_48, gpu->strikes_at_40, gpu->strikes_at_48, gpu->abstentions_no_witness,
           gpu->zero_device_assignments, gpu->padded_lanes_checked, gpu->padded_lanes_clean);
    printf(",\"reverse_requested\":%s,\"reverse_file_verified\":%s,\"reverse_reads\":%" PRIu32
           ",\"reverse_received\":%" PRIu32 ",\"reverse_accepted\":%" PRIu32 ",\"reverse_used\":%" PRIu32
           ",\"reverse_cost\":",
           jbool(run->reverse_requested), jbool(run->reverse_file_verified), run->capture.reverse_reads,
           gpu->reverse_received, gpu->reverse_accepted, gpu->reverse_used);
    jcost(run->reverse_file_verified, run->capture.reverse_cost);
    printf(",\"witness_written\":%s,\"trace_valid\":%s,\"trace_winner_matches\":%s,\"ordering_verified\":%s,"
           "\"finite\":%s,\"unified_memory\":%s,\"gpu_guards_intact\":%s,\"host_canaries_intact\":%s,"
           "\"head_guard_page\":%s,\"tail_guard_page\":%s,\"head_guard_state\":%lu,\"tail_guard_state\":%lu,"
           "\"head_guard_allocation_protect\":%lu,\"tail_guard_allocation_protect\":%lu,"
           "\"head_guard_protect\":%lu,\"tail_guard_protect\":%lu,\"head_guard_bytes\":%zu,\"tail_guard_bytes\":%zu,"
           "\"canary_hex\":\"%016" PRIX64 "\",\"head_canary_falsified\":%s,\"tail_canary_falsified\":%s,"
           "\"canary_restored\":%s,\"canary_falsification\":%s",
           jbool(run->witness_written), jbool(run->capture.trace_valid), jbool(run->trace_winner_matches), jbool(gpu->ordering_verified),
           jbool(gpu->finite), jbool(gpu->unified_memory), jbool(gpu->guard_intact), jbool(guards->host_canaries),
           jbool(guards->head_valid), jbool(guards->tail_valid), guards->head.State, guards->tail.State,
           guards->head.AllocationProtect, guards->tail.AllocationProtect, guards->head.Protect, guards->tail.Protect,
           guards->head.RegionSize, guards->tail.RegionSize, HX1P_CANARY, jbool(guards->head_falsified),
           jbool(guards->tail_falsified), jbool(guards->restored), jbool(guards->head_falsified && guards->tail_falsified && guards->restored));
    printf(",\"mem_flags\":%" PRIu64 ",\"map_write_flag\":%" PRIu64 ",\"map_read_flag\":%" PRIu64
           ",\"map_writes\":%" PRIu32 ",\"map_reads\":%" PRIu32 ",\"unmap_fences\":%" PRIu32
           ",\"kernel_fences\":%" PRIu32 ",\"kernel_ns\":%" PRIu64 ",\"gpu_buffer_bytes\":%zu,\"accounted_bytes\":%zu,"
           "\"arena_reserved_bytes\":%zu,\"arena_high_water_bytes\":%zu,\"process_peak_working_set_bytes\":%zu,"
           "\"process_peak_measured\":%s,\"opencl_status\":%" PRId32 ",\"device_name\":",
           gpu->mem_flags, gpu->map_write_flag, gpu->map_read_flag, gpu->map_writes, gpu->map_reads, gpu->unmap_fences,
           gpu->kernel_fences, gpu->kernel_ns, gpu->gpu_buffer_bytes, gpu->accounted_bytes, run->arena_reserved_bytes,
           run->arena_high_water_bytes, run->process_peak_working_set_bytes, jbool(run->process_peak_measured), gpu->opencl_status);
    jstring(gpu->device_name);
    fputs(",\"driver\":", stdout);
    jstring(gpu->driver);
    fputs(",\"build_options\":", stdout);
    jstring(gpu->build_options);
    fputs(",\"observed_build_options\":", stdout);
    jstring(gpu->observed_build_options);
    printf(",\"strict_math\":%s,\"fp_contract_off\":%s,\"wide_candidates_above_2p44\":%" PRIu32
           ",\"wide_distinct_above_2p44\":%s,\"wide_clamp_counterexample\":%s,\"synthetic_wide_selection\":%s,"
           "\"wide_first_chain\":",
           jbool(gpu->strict_math), jbool(gpu->fp_contract_off), run->election.above_clamp,
           jbool(run->election.differing_wide_costs), jbool(run->election.defeats_clamp), jbool(run->synthetic_wide));
    if (run->election.above_clamp) printf("%" PRIu64, run->election.first_above_clamp);
    else fputs("null", stdout);
    fputs(",\"trace\":", stdout);
    trace_json(&run->capture);
    puts("}");
}

static bool execute(gate2_run *run, hx1p_arena_t *arena, const wchar_t *const argv[])
{
    hx1p_wcnf_t formula = {0};
    run->stage = "load_wcnf";
    if (hx1p_wcnf_load(argv[1], arena, &formula) != HX1P_OK || formula.variables > GATE2_MAX_VARIABLES) return false;
    gate2_capture *capture = &run->capture;
    capture->formula = &formula;
    capture->capacity = run->options.chains;
    capture->assignment_bytes = (size_t)formula.variables + 1;
    capture->trace_valid = true;
    run->stage = "allocate_trace_and_witness";
    capture->traces = hx1p_arena_alloc(arena, capture->capacity, sizeof(*capture->traces), 64);
    capture->chain_assignments = hx1p_arena_alloc(arena, capture->capacity, capture->assignment_bytes, 64);
    int8_t *witness = hx1p_arena_alloc(arena, capture->assignment_bytes, 1, 64);
    if (!capture->traces || !capture->chain_assignments || !witness) return false;
    if (run->reverse_requested) {
        run->stage = "verify_reverse_witness";
        int8_t *reverse = hx1p_arena_alloc(arena, capture->assignment_bytes, 1, 64);
        if (!reverse || !read_reverse(argv[7], &formula, reverse, &capture->reverse_cost)) return false;
        capture->reverse_assignment = reverse;
        run->reverse_file_verified = true;
        run->options.reverse = send_reverse;
    }
    run->options.trace = collect_trace;
    run->options.context = capture;
    run->stage = "dispatch_adreno";
    if (hx1p_adreno_solve(&formula, arena, argv[2], &run->options, witness, &run->gpu) != HX1P_OK) return false;
    const hx1p_adreno_result_t *gpu = &run->gpu;
    run->election = trace_election(capture);
    run->trace_winner_matches = run->election.found == gpu->found &&
        (!gpu->found || (run->election.exact_chain == gpu->chain_id && hx1p_cost_cmp(run->election.exact_cost, gpu->cost) == 0 &&
         memcmp(witness + 1, capture->chain_assignments + gpu->chain_id * capture->assignment_bytes + 1,
                capture->assignment_bytes - 1) == 0));
    const uint32_t dispatches = (run->options.chains + run->options.batch_stride - 1u) / run->options.batch_stride;
    run->stage = "validate_dispatch_evidence";
    if (!capture->trace_valid || !run->trace_winner_matches || capture->count != run->options.chains ||
        gpu->chains_completed != run->options.chains || gpu->dispatches != dispatches || gpu->deadline_reached ||
        !gpu->guard_intact || !gpu->finite || !gpu->ordering_verified || !gpu->unified_memory ||
        !gpu->strict_math || !gpu->fp_contract_off || gpu->mem_flags != 17 ||
        gpu->map_write_flag != 2 || gpu->map_read_flag != 1 || gpu->accounted_bytes > HX1P_ARENA_LIMIT ||
        gpu->padded_lanes_checked != gpu->padded_lanes_clean ||
        gpu->padded_lanes_checked != dispatches * run->options.batch_stride - run->options.chains ||
        (run->reverse_requested && (gpu->reverse_received != 1 || gpu->reverse_accepted != 1 || !gpu->reverse_used))) return false;
    if (gpu->found) {
        run->stage = "write_exact_witness";
        hx1p_u128_t cost;
        run->witness_written = hx1p_exact_witness(&formula, witness, &cost) && hx1p_cost_cmp(cost, gpu->cost) == 0 &&
                               write_witness(argv[8], capture, witness, cost);
        if (!run->witness_written) return false;
    }
    return true;
}

int wmain(int argc, wchar_t **argv)
{
    gate2_run run = {.stage = "validate_arguments"};
    uint64_t count, stride, seed, steps;
    if (argc != 9 || !decimal_u64(argv[3], &count) || (count != 192 && count != 229) ||
        !decimal_u64(argv[4], &stride) || (stride != 64 && stride != count) || !decimal_u64(argv[5], &seed) ||
        !decimal_u64(argv[6], &steps) || steps == 0 || steps > 4096 || !no_existing_output(argv[8])) {
        fputs("Usage: hx1p_gate2.exe <wcnf> <kernel.cl> <192|229> <count|64> <seed> <steps> <reverse-witness|-> <new-output-witness>\n", stderr);
        return 2;
    }
    run.options = (hx1p_adreno_options_t){.chains = (uint32_t)count, .batch_stride = (uint32_t)stride,
        .seed = seed, .max_steps = (uint32_t)steps, .memory_limit_bytes = HX1P_ARENA_LIMIT};
    run.reverse_requested = wcscmp(argv[7], L"-") != 0;
    run.native = native_arm64();
    hx1p_arena_t arena = {0};
    run.stage = "native_arm64_required";
    if (run.native) {
        run.stage = "allocate_guarded_arena";
        if (hx1p_arena_init(&arena, HX1P_ARENA_LIMIT)) {
            falsify_canaries(&run.guards);
            run.synthetic_wide = synthetic_wide_control();
            const bool executed = execute(&run, &arena, (const wchar_t *const *)argv);
            inspect_guards(&arena, &run.guards);
            run.arena_reserved_bytes = arena.reserved_bytes;
            run.arena_high_water_bytes = arena.high_water_bytes;
            PROCESS_MEMORY_COUNTERS counter = {0};
            counter.cb = sizeof(counter);
            run.process_peak_measured = GetProcessMemoryInfo(GetCurrentProcess(), &counter, sizeof(counter)) != 0;
            run.process_peak_working_set_bytes = counter.PeakWorkingSetSize;
            if (executed) {
                run.stage = "validate_guard_and_memory_evidence";
                run.passed = run.guards.host_canaries && run.guards.head_valid && run.guards.tail_valid &&
                    run.guards.head_falsified && run.guards.tail_falsified && run.guards.restored &&
                    run.process_peak_measured && run.synthetic_wide;
                if (run.passed) run.stage = "passed";
            }
        }
    }
    print_run(&run);
    hx1p_arena_destroy(&arena);
    return run.passed ? 0 : 1;
}
