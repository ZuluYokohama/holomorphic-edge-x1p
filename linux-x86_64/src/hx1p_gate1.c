#define _GNU_SOURCE
#include "hx1p_cpu.h"
#include "hx1p_gate1_adreno.h"
#include "hx1p_gate1_htp.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef HX1P_GATE3
#define HX1P_GATE3 0
#endif

#define HOST_BUDGET ((size_t)40 * 1024 * 1024)
#define CPU_SLICE_BYTES ((size_t)20 * 1024 * 1024)
#define GPU_SLICE_BYTES ((size_t)8 * 1024 * 1024)
#define HTP_SLICE_BYTES ((size_t)2 * 1024 * 1024)
#define MAX_WITNESS_EVENTS 128u
#define PG_CONFIDENCE_THRESHOLD 0.80
#define SCHUR_SUBSPACE_MAX 16u

typedef struct {
    char source[16];
    hx1p_u128_t cost;
    uint64_t ticks;
    bool verified;
    unsigned int serial;
    int8_t *snapshot;
} witness_event_t;

typedef struct {
    char arm;
    uint64_t frequency;
    uint32_t budget_ms;
    uint64_t seed;
    const char *input;
    const char *kernel;
    const char *qnn;
    const char *verifier;
    const char *incident;

    hx1p_arena_t arena;
    hx1p_arena_t cpu_arena;
    hx1p_arena_t gpu_arena;
    hx1p_arena_t htp_arena;
    hx1p_wcnf_t formula;

    uint64_t origin_qpc;
    uint64_t deadline_qpc;
    uint64_t verify_start_qpc;
    uint64_t verify_end_qpc;
    uint64_t cpu_entry_qpc;
    uint64_t gpu_start_qpc;
    uint64_t htp_start_qpc;
    _Atomic uint64_t closure_qpc;
    _Atomic int failure;
    _Atomic int gpu_finished;
    _Atomic int htp_finished;
    _Atomic int cpu_finished;

    pthread_rwlock_t mailbox;
    _Atomic uint64_t incumbent_epoch;
    _Atomic uint64_t guidance_epoch;
    _Atomic uint32_t cpu_pg_updates;
    bool has_incumbent;
    bool has_confidence;
    hx1p_u128_t best_cost;
    int8_t *best_model;
    double *best_confidence;
    bool has_schur_phases;
    double *schur_phase_bias;
    bool has_guidance;
    int8_t *guidance_assumptions;
    uint32_t pg_applications;
    uint32_t pg_withheld;

    hx1p_search_result_t cpu_res;
    hx1p_result_t gpu_status;
    hx1p_adreno_result_t gpu;
    hx1p_htp_stats_t htp;
    bool htp_closed;

    int8_t *fixed;
    uint32_t free_variables;
    witness_event_t witnesses[MAX_WITNESS_EVENTS];
    uint32_t witness_count;
    uint32_t validation_count;
    size_t verifier_high_water;
    size_t verifier_charge;
} pilot_t;

static bool gpu_enabled(const pilot_t *run)
{
    return run->arm == 'B' || run->arm == 'C' || run->arm == 'D';
}

static bool cpu_enabled(const pilot_t *run)
{
    return run->arm == 'A' || run->arm == 'C' || run->arm == 'D';
}

static bool stop_requested(const pilot_t *run)
{
    if (atomic_load_explicit(&run->failure, memory_order_acquire) != 0) return true;
    if (HX1P_GATE3 && atomic_load_explicit(&run->closure_qpc, memory_order_acquire) != 0) return true;
    return hx1p_now_ticks() >= run->deadline_qpc;
}

static void pin_to_core(int worker)
{
    cpu_set_t allowed, selected;
    if (sched_getaffinity(0, sizeof(allowed), &allowed) != 0) return;
    int cores[CPU_SETSIZE], ids[CPU_SETSIZE], count = 0;
    for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu) {
        if (!CPU_ISSET(cpu, &allowed)) continue;
        char path[128];
        snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%d/topology/core_id", cpu);
        FILE *f = fopen(path, "r");
        int id = cpu;
        if (f) { if (fscanf(f, "%d", &id) != 1) id = cpu; fclose(f); }
        int i = 0;
        while (i < count && ids[i] != id) ++i;
        if (i == count) { ids[count] = id; cores[count++] = cpu; }
    }
    if (!count) return;
    CPU_ZERO(&selected);
    CPU_SET(cores[worker % count], &selected);
    if (pthread_setaffinity_np(pthread_self(), sizeof(selected), &selected))
        fprintf(stderr, "worker %d affinity unavailable\n", worker);
}

static bool replay_verify_subprocess(pilot_t *run, const int8_t *assignment, hx1p_u128_t cost, unsigned int serial)
{
    char wpath[1024], rpath[1024], cost_str[40];
    snprintf(wpath, sizeof(wpath), "%s/witness-%04u.log", run->incident, serial);
    snprintf(rpath, sizeof(rpath), "%s/verify-%04u.log", run->incident, serial);
    hx1p_cost_format(cost, cost_str);

    int fd = open(wpath, O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (fd < 0) return false;
    FILE *f = fdopen(fd, "wb");
    if (!f) { close(fd); return false; }
    bool wrote = fprintf(f, "o %s\ns SATISFIABLE\nv ", cost_str) > 0;
    if (run->formula.variables == 0) wrote = wrote && fputc('0', f) != EOF;
    for (uint32_t v = 1; v <= run->formula.variables && wrote; ++v) {
        wrote = fputc(assignment[v] > 0 ? '1' : '0', f) != EOF;
    }
    wrote = wrote && fputc('\n', f) != EOF;
    if (fclose(f) != 0 || !wrote) return false;

    int out_fd = open(rpath, O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (out_fd < 0) return false;

    pid_t pid = fork();
    if (pid < 0) {
        close(out_fd);
        return false;
    }
    if (pid == 0) {
        dup2(out_fd, STDOUT_FILENO);
        dup2(out_fd, STDERR_FILENO);
        close(out_fd);
        char *const args[] = {(char *)run->verifier, (char *)run->input, wpath, NULL};
        execv(run->verifier, args);
        _exit(127);
    }
    close(out_fd);
    int wstatus = 0;
    while (waitpid(pid, &wstatus, 0) < 0) {
        if (errno != EINTR) return false;
    }
    if (!WIFEXITED(wstatus) || WEXITSTATUS(wstatus) != 0) {
        return false;
    }

    FILE *rf = fopen(rpath, "rb");
    if (rf) {
        char buf[512];
        if (fgets(buf, sizeof(buf), rf)) {
            const char *p = strstr(buf, "arena_high_water_bytes=");
            if (p) {
                size_t hw = (size_t)strtoull(p + 23, NULL, 10);
                if (hw > run->verifier_high_water) run->verifier_high_water = hw;
            }
        }
        fclose(rf);
    }
    return true;
}

/* Caller holds the mailbox writer lock. Score only free, confident coordinates. */
static void update_guidance(pilot_t *run)
{
    const size_t bytes = (size_t)run->formula.variables + 1;
    memset(run->guidance_assumptions, 0, bytes);
    uint32_t picked = 0;
    while (picked < run->free_variables / 10u) {
        uint32_t best = 0;
        double best_score = -1.0;
        for (uint32_t v = 1; v <= run->formula.variables; ++v) {
            double score = run->best_confidence[v];
            if (run->fixed[v] || run->guidance_assumptions[v] || score < PG_CONFIDENCE_THRESHOLD) continue;
            if (run->has_schur_phases) score += 0.10 * run->best_model[v] * run->schur_phase_bias[v];
            if (score > best_score) { best = v; best_score = score; }
        }
        if (!best) break;
        run->guidance_assumptions[best] = run->best_model[best];
        ++picked;
    }
    run->has_guidance = picked != 0;
    if (picked) {
        ++run->pg_applications;
        atomic_fetch_add_explicit(&run->guidance_epoch, 1u, memory_order_release);
    } else ++run->pg_withheld;
}

/* Policy 2: Fast in-process exact verification on hot path; zero fork/execv stalls during search. */
static void record_verified_incumbent(pilot_t *run, const char *source,
                                      const int8_t *assignment, hx1p_u128_t cost,
                                      const double *confidence)
{
    hx1p_u128_t actual = {0, 0};
    if (!hx1p_exact_witness(&run->formula, assignment, &actual) || hx1p_cost_cmp(actual, cost) != 0) {
        return;
    }

    pthread_rwlock_wrlock(&run->mailbox);
    uint64_t now = hx1p_now_ticks();
    if (now > run->deadline_qpc) { pthread_rwlock_unlock(&run->mailbox); return; }
    uint64_t rel = now - run->origin_qpc;
    bool improved = !run->has_incumbent || hx1p_cost_cmp(actual, run->best_cost) < 0;
    if (improved) {
        run->has_incumbent = true;
        run->best_cost = actual;
        memcpy(run->best_model, assignment, (size_t)run->formula.variables + 1);
        atomic_fetch_add_explicit(&run->incumbent_epoch, 1u, memory_order_release);
        if (confidence) {
            memcpy(run->best_confidence, confidence, ((size_t)run->formula.variables + 1) * sizeof(double));
            run->has_confidence = true;
            update_guidance(run);
        } else {
            run->has_confidence = false;
            run->has_guidance = false;
        }
    }
    if (!improved) { pthread_rwlock_unlock(&run->mailbox); return; }
    if (run->witness_count < MAX_WITNESS_EVENTS) {
        unsigned int serial = run->witness_count;
        witness_event_t *ev = &run->witnesses[run->witness_count++];
        snprintf(ev->source, sizeof(ev->source), "%s", source);
        ev->cost = actual;
        ev->ticks = rel;
        ev->verified = false;
        ev->serial = serial;
        if (ev->snapshot) {
            memcpy(ev->snapshot, assignment, (size_t)run->formula.variables + 1);
        }
    }
    else atomic_store(&run->failure, 1);
    pthread_rwlock_unlock(&run->mailbox);
}

typedef struct {
    pilot_t *run;
    uint64_t last_incumbent_epoch;
    uint64_t last_guidance_epoch;
} worker_ctx_t;

static bool cpu_stop_cb(void *ctx) { return stop_requested(((const worker_ctx_t *)ctx)->run); }
static bool swarm_stop_cb(void *ctx) { return stop_requested(((const worker_ctx_t *)ctx)->run); }

static void cpu_cand_cb(void *ctx, const int8_t *assignment, hx1p_u128_t cost)
{
    worker_ctx_t *w = (worker_ctx_t *)ctx;
    record_verified_incumbent(w->run, "cpu", assignment, cost, NULL);
}

/* Policy 4a: Lock-free epoch-gated incumbent poll (eliminates rwlock + witness re-check per decision) */
static bool mailbox_incumbent_cb(void *ctx, int8_t *assignment, hx1p_u128_t *cost)
{
    worker_ctx_t *w = (worker_ctx_t *)ctx;
    pilot_t *run = w->run;
    uint64_t epoch = atomic_load_explicit(&run->incumbent_epoch, memory_order_acquire);
    if (epoch == 0 || epoch == w->last_incumbent_epoch) {
        return false;
    }
    bool ok = false;
    pthread_rwlock_rdlock(&run->mailbox);
    if (run->has_incumbent) {
        memcpy(assignment, run->best_model, (size_t)run->formula.variables + 1);
        *cost = run->best_cost;
        w->last_incumbent_epoch = atomic_load_explicit(&run->incumbent_epoch, memory_order_acquire);
        ok = true;
    }
    pthread_rwlock_unlock(&run->mailbox);
    return ok;
}

/* Policy 4b: Zero-delay lock-free PG phase injection for Arm D */
static bool cpu_phase_guidance_cb(void *ctx, int8_t *guidance)
{
    worker_ctx_t *w = (worker_ctx_t *)ctx;
    pilot_t *run = w->run;
    uint64_t epoch = atomic_load_explicit(&run->guidance_epoch, memory_order_acquire);
    if (epoch == 0 || epoch == w->last_guidance_epoch) {
        return false;
    }
    bool ok = false;
    pthread_rwlock_rdlock(&run->mailbox);
    if (run->has_guidance) {
        memcpy(guidance, run->guidance_assumptions, (size_t)run->formula.variables + 1);
        w->last_guidance_epoch = atomic_load_explicit(&run->guidance_epoch, memory_order_acquire);
        atomic_fetch_add_explicit(&run->cpu_pg_updates, 1u, memory_order_relaxed);
        ok = true;
    }
    pthread_rwlock_unlock(&run->mailbox);
    return ok;
}

static void swarm_publish_cb(void *ctx, const int8_t *assignment, hx1p_u128_t cost,
                             uint64_t chain_id, const double *confidence)
{
    (void)chain_id;
    worker_ctx_t *w = (worker_ctx_t *)ctx;
    pilot_t *run = w->run;
    record_verified_incumbent(run, "swarm", assignment, cost, run->arm == 'D' ? confidence : NULL);
}

static void *cpu_worker(void *opaque)
{
    pilot_t *run = (pilot_t *)opaque;
    pin_to_core(0);
    run->cpu_entry_qpc = hx1p_now_ticks();

    int8_t *model = hx1p_arena_alloc(&run->cpu_arena, (size_t)run->formula.variables + 1, 1, 8);
    if (!model) {
        atomic_store_explicit(&run->failure, 1, memory_order_release);
        atomic_store_explicit(&run->cpu_finished, 1, memory_order_release);
        return NULL;
    }

    worker_ctx_t wctx = {.run = run, .last_incumbent_epoch = 0, .last_guidance_epoch = 0};
    hx1p_search_hooks_t hooks = {
        .context = &wctx,
        .seed = run->seed,
        .stop = cpu_stop_cb,
        .candidate = cpu_cand_cb,
        .incumbent = mailbox_incumbent_cb,
        .phase_guidance = (run->arm == 'D') ? cpu_phase_guidance_cb : NULL,
        .assumptions = NULL,
        .strict_cutoff = NULL,
        .max_learned = 65536u
    };
    run->cpu_res = hx1p_cpu_solve_hooked(&run->formula, &run->cpu_arena, model, &hooks);
    if (run->cpu_res.status == HX1P_OPTIMUM || run->cpu_res.status == HX1P_FEASIBLE) {
        record_verified_incumbent(run, "cpu", model, run->cpu_res.cost, NULL);
    }
    if (run->cpu_res.status == HX1P_OPTIMUM || run->cpu_res.status == HX1P_UNSAT) {
        uint64_t zero = 0;
        atomic_compare_exchange_strong_explicit(&run->closure_qpc, &zero, hx1p_now_ticks(),
                                                memory_order_release, memory_order_relaxed);
    }
    atomic_store_explicit(&run->cpu_finished, 1, memory_order_release);
    return NULL;
}

static void *swarm_worker(void *opaque)
{
    pilot_t *run = (pilot_t *)opaque;
    pin_to_core(1);
    run->gpu_start_qpc = hx1p_now_ticks();

    int8_t *model = hx1p_arena_alloc(&run->gpu_arena, (size_t)run->formula.variables + 1, 1, 8);
    if (!model) {
        atomic_store_explicit(&run->failure, 1, memory_order_release);
        atomic_store_explicit(&run->gpu_finished, 1, memory_order_release);
        return NULL;
    }
    worker_ctx_t sctx = {.run = run, .last_incumbent_epoch = 0, .last_guidance_epoch = 0};
    hx1p_adreno_options_t opt = {
        .seed = run->seed,
        .chains = 64u,
        .batch_stride = 64u,
        .max_steps = 96u,
        .deadline_qpc = run->deadline_qpc,
        .memory_limit_bytes = HX1P_ARENA_LIMIT - HOST_BUDGET + GPU_SLICE_BYTES,
        .reverse = (run->arm == 'C' || run->arm == 'D') ? mailbox_incumbent_cb : NULL,
        .publish = swarm_publish_cb,
        .context = &sctx,
        .continuous = true,
        .stop = swarm_stop_cb,
        .shard_steps = HX1P_GATE3 ? 32u : 96u
    };
    run->gpu_status = hx1p_adreno_solve(&run->formula, &run->gpu_arena, run->kernel, &opt, model, &run->gpu);
    atomic_store_explicit(&run->gpu_finished, 1, memory_order_release);
    return NULL;
}

/* Policy 3: Build live WCNF active-graph Schur complement system and solve via F16C/FP32 + FP64 IR */
static void *htp_worker(void *opaque)
{
    pilot_t *run = (pilot_t *)opaque;
    pin_to_core(2);
    run->htp_start_qpc = hx1p_now_ticks();

    hx1p_htp_vote_t vote = HX1P_GATE3 ? HX1P_HTP_SUSTAINED : HX1P_HTP_BURST;
    hx1p_htp_t *lane = hx1p_htp_open(&run->htp_arena, run->qnn, vote, &run->htp);
    if (!lane) {
        atomic_store_explicit(&run->failure, 1, memory_order_release);
        atomic_store_explicit(&run->htp_finished, 1, memory_order_release);
        return NULL;
    }

    const uint32_t vars = run->formula.variables;
    const size_t n = vars < SCHUR_SUBSPACE_MAX ? (vars > 0 ? vars : 1u) : SCHUR_SUBSPACE_MAX;
    const size_t k = n;

    hx1p_complex64_t a[SCHUR_SUBSPACE_MAX * SCHUR_SUBSPACE_MAX] = {0};
    hx1p_complex64_t b[SCHUR_SUBSPACE_MAX * SCHUR_SUBSPACE_MAX] = {0};
    hx1p_complex64_t s[SCHUR_SUBSPACE_MAX * SCHUR_SUBSPACE_MAX] = {0};
    hx1p_complex64_t h[SCHUR_SUBSPACE_MAX * SCHUR_SUBSPACE_MAX] = {0};
    hx1p_complex64_t rhs[SCHUR_SUBSPACE_MAX] = {0};
    hx1p_complex64_t sol[SCHUR_SUBSPACE_MAX] = {0};
    hx1p_complex64_t res[SCHUR_SUBSPACE_MAX] = {0};

    /* Accumulate live WCNF soft/hard literal polarity bias & pairwise coupling into Hermitian S */
    double max_w = 1.0;
    for (uint32_t r = 0; r < run->formula.clauses; ++r) {
        if (run->formula.rows[r].weight > 0 && (double)run->formula.rows[r].weight > max_w) {
            max_w = (double)run->formula.rows[r].weight;
        }
    }
    for (size_t i = 0; i < n; ++i) {
        s[i * n + i] = (hx1p_complex64_t){6.0, 0.0};
        a[i * n + i] = (hx1p_complex64_t){0.25, 0.0};
        b[i * n + i] = (hx1p_complex64_t){0.25, 0.0};
    }
    for (uint32_t r = 0; r < run->formula.clauses; ++r) {
        const hx1p_clause_t *cl = &run->formula.rows[r];
        double w = cl->weight == 0 ? 1.0 : (0.25 + 0.75 * ((double)cl->weight / max_w));
        double scale = w / (double)(cl->count > 0 ? cl->count : 1u);
        for (uint32_t j = 0; j < cl->count; ++j) {
            int32_t lj = run->formula.literals[cl->offset + j];
            uint32_t vj = hx1p_var(lj) - 1u;
            if (vj >= n) continue;
            rhs[vj].re += (lj > 0 ? scale : -scale);
            s[vj * n + vj].re += 0.25 * scale;
            for (uint32_t m = j + 1; m < cl->count; ++m) {
                int32_t lm = run->formula.literals[cl->offset + m];
                uint32_t vm = hx1p_var(lm) - 1u;
                if (vm >= n || vm == vj) continue;
                double cpl = ((lj > 0) == (lm > 0) ? -0.02 : 0.02) * scale;
                s[vj * n + vm].re += cpl;
                s[vm * n + vj].re += cpl;
            }
        }
    }
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            hx1p_complex64_t sum = {0.0, 0.0};
            for (size_t r = 0; r < k; ++r) {
                double ar = a[r * n + i].re, ai = -a[r * n + i].im;
                double br = b[r * n + j].re, bi = b[r * n + j].im;
                sum.re += ar * br - ai * bi;
                sum.im += ar * bi + ai * br;
            }
            h[i * n + j] = (hx1p_complex64_t){s[i * n + j].re - sum.re, s[i * n + j].im - sum.im};
        }
    }

    for (unsigned iter = 0; iter < 8 && !stop_requested(run); ++iter) {
        hx1p_ir_result_t ir = {0};
        if (!hx1p_htp_schur_refine(lane, n, k, a, b, s, h, rhs, sol, res, &ir)) {
            atomic_store_explicit(&run->failure, 1, memory_order_release);
            break;
        }
        /* Publish normalized Schur phase bias to mailbox for Arm D PG guidance */
        double max_sol = 1e-12;
        for (size_t i = 0; i < n; ++i) {
            if (fabs(sol[i].re) > max_sol) max_sol = fabs(sol[i].re);
        }
        pthread_rwlock_wrlock(&run->mailbox);
        for (size_t i = 0; i < n; ++i) {
            run->schur_phase_bias[i + 1] = sol[i].re / max_sol;
        }
        run->has_schur_phases = true;
        /* If an incumbent with swarm confidence already exists, refresh PG guidance immediately */
        if (run->has_incumbent && run->has_confidence && iter == 0) {
            update_guidance(run);
        }
        pthread_rwlock_unlock(&run->mailbox);

        if (iter >= 1) {
            struct timespec ts = {0, 4000000L};
            nanosleep(&ts, NULL);
        }
    }
    run->htp_closed = hx1p_htp_close(lane);
    atomic_store_explicit(&run->htp_finished, 1, memory_order_release);
    return NULL;
}

static bool decimal_u64(const char *text, uint64_t *value)
{
    if (!text || *text == '\0') return false;
    uint64_t v = 0;
    for (; *text; ++text) {
        if (*text < '0' || *text > '9') return false;
        uint64_t d = (uint64_t)(*text - '0');
        if (v > (UINT64_MAX - d) / 10u) return false;
        v = v * 10u + d;
    }
    *value = v;
    return true;
}

static const char *jb(bool v) { return v ? "true" : "false"; }

static void emit_json(const pilot_t *run, bool passed)
{
    size_t peak_rss = 0;
    bool rss_ok = hx1p_process_peak_rss(&peak_rss);
    uint64_t end_qpc = hx1p_now_ticks();
    double active_s = (double)(end_qpc - run->origin_qpc) / (double)run->frequency;
    double cpu_entry_us = (run->cpu_entry_qpc >= run->origin_qpc)
                              ? (double)(run->cpu_entry_qpc - run->origin_qpc) / 1000.0
                              : 0.0;
    uint64_t cl_qpc = atomic_load_explicit(&run->closure_qpc, memory_order_acquire);
    bool closed = (cl_qpc != 0);

    printf("{\"schema\":\"hx1p.gate%d.v1\",\"passed\":%s,\"arm\":\"%c\",\"budget_ms\":%" PRIu32 ","
           "\"seed\":\"%" PRIu64 "\",\"frequency\":%" PRIu64 ",\"active_seconds\":%.6f,"
           "\"closed\":%s,\"cpu_entry_us\":%.3f,\"pg_applications\":%" PRIu32 ",\"pg_withheld\":%" PRIu32 ",\"cpu_pg_updates\":%" PRIu32 ","
           "\"cpu\":{\"status\":%d,\"decisions\":%" PRIu64 ",\"conflicts\":%" PRIu64 ",\"learned\":%" PRIu64 "},"
           "\"gpu\":{\"active\":%s,\"device\":\"%s\",\"driver\":\"%s\",\"build_options\":\"%s\",\"dispatches\":%" PRIu32 ",\"chains_completed\":%" PRIu32 ","
           "\"found\":%s,\"guard_intact\":%s,\"finite\":%s,\"ordering_verified\":%s,\"mem_flags\":%" PRIu64 ","
           "\"kernel_ns\":%" PRIu64 ",\"reverse_received\":%" PRIu32 ",\"reverse_accepted\":%" PRIu32 "},"
           "\"schur\":{\"active\":%s,\"backend\":\"%s\",\"dcvs_voted\":%s,\"dcvs_released\":%s,"
           "\"executions\":%zu,\"finalizations\":%zu,\"cache_hits\":%zu,\"refinements\":%zu,\"fallbacks\":%zu,"
           "\"output_fingerprint\":\"%" PRIu64 "\"},"
           "\"memory\":{\"arena_bytes\":%zu,\"peak_working_set_bytes\":%zu,\"measured\":%s,"
           "\"verifier_high_water_bytes\":%zu},"
           "\"monotonic_raw_ns\":{\"origin\":%" PRIu64 ",\"cpu_entry\":%" PRIu64
           ",\"gpu_start\":%" PRIu64 ",\"first_dispatch\":%" PRIu64 ",\"last_dispatch_complete\":%" PRIu64
           ",\"schur_start\":%" PRIu64 ",\"verification_start\":%" PRIu64 ",\"verification_end\":%" PRIu64 "},\"curve\":[",
           HX1P_GATE3 ? 3 : 1, jb(passed), run->arm, run->budget_ms, run->seed, run->frequency, active_s,
           jb(closed), cpu_entry_us, run->pg_applications, run->pg_withheld, atomic_load_explicit(&run->cpu_pg_updates, memory_order_relaxed),
           run->cpu_res.status, run->cpu_res.decisions, run->cpu_res.conflicts, run->cpu_res.learned,
           jb(gpu_enabled(run)), run->gpu.device_name, run->gpu.driver, run->gpu.observed_build_options, run->gpu.dispatches, run->gpu.chains_completed,
           jb(run->gpu.found), jb(run->gpu.guard_intact), jb(run->gpu.finite), jb(run->gpu.ordering_verified),
           run->gpu.mem_flags, run->gpu.kernel_ns, run->gpu.reverse_received, run->gpu.reverse_accepted,
           jb(run->arm == 'D'), run->htp.dcvs_power_mode ? run->htp.dcvs_power_mode : "inactive",
           jb(run->htp.dcvs_vote_applied), jb(run->htp.dcvs_vote_released),
           run->htp.graph_executions, run->htp.graph_finalizations, run->htp.graph_cache_hits,
           run->htp.refinements, run->htp.jacobi_fallbacks, run->htp.output_fingerprint,
           run->arena.reserved_bytes + run->gpu.gpu_buffer_bytes, peak_rss, jb(rss_ok),
           run->verifier_high_water, run->origin_qpc, run->cpu_entry_qpc, run->gpu_start_qpc,
           run->gpu.first_dispatch_qpc, run->gpu.last_complete_qpc, run->htp_start_qpc,
           run->verify_start_qpc, run->verify_end_qpc);

    for (uint32_t i = 0; i < run->witness_count; ++i) {
        char cs[40];
        hx1p_cost_format(run->witnesses[i].cost, cs);
        printf("%s{\"cost\":\"%s\",\"ticks\":%" PRIu64 ",\"source\":\"%s\",\"serial\":%u,\"verified\":%s}",
               i ? "," : "", cs, run->witnesses[i].ticks, run->witnesses[i].source,
               run->witnesses[i].serial, jb(run->witnesses[i].verified));
    }
    puts("]}");
}

int main(int argc, char **argv)
{
    uint64_t budget = 0, seed = 0;
    if (argc != 9 || strlen(argv[2]) != 1 || strchr("ABCD", argv[2][0]) == NULL ||
        !decimal_u64(argv[3], &budget) ||
        (HX1P_GATE3 ? (budget < 100 || budget > 120000) : (budget < 100 || budget > 60000)) ||
        !decimal_u64(argv[4], &seed) || mkdir(argv[8], 0755) != 0) {
        fprintf(stderr, "usage: hx1p_gate%d <wcnf> <A|B|C|D> <budget_ms> <seed> <kernel> <htp-backend> <verifier> <new-incident-dir>\n",
                HX1P_GATE3 ? 3 : 1);
        return 2;
    }

    pilot_t run = {
        .arm = argv[2][0],
        .frequency = HX1P_QPC_HZ,
        .budget_ms = (uint32_t)budget,
        .seed = seed,
        .input = argv[1],
        .kernel = argv[5],
        .qnn = argv[6],
        .verifier = argv[7],
        .incident = argv[8]
    };
    pthread_rwlock_init(&run.mailbox, NULL);

    bool ok = hx1p_arena_init(&run.arena, HOST_BUDGET) &&
              hx1p_wcnf_load(run.input, &run.arena, &run.formula) == HX1P_OK &&
              hx1p_arena_slice(&run.arena, CPU_SLICE_BYTES, &run.cpu_arena) &&
              hx1p_arena_slice(&run.arena, GPU_SLICE_BYTES, &run.gpu_arena) &&
              hx1p_arena_slice(&run.arena, HTP_SLICE_BYTES, &run.htp_arena);
    if (ok) {
        size_t n = (size_t)run.formula.variables + 1;
        run.best_model = hx1p_arena_alloc(&run.arena, n, 1, 8);
        run.best_confidence = hx1p_arena_alloc(&run.arena, n, sizeof(double), 8);
        run.schur_phase_bias = hx1p_arena_alloc(&run.arena, n, sizeof(double), 8);
        run.guidance_assumptions = hx1p_arena_alloc(&run.arena, n, 1, 8);
        ok = (run.best_model && run.best_confidence && run.schur_phase_bias && run.guidance_assumptions);
        run.fixed = hx1p_arena_alloc(&run.arena, n, 1, 8);
        ok = ok && run.fixed;
        if (ok) {
            memset(run.fixed, 0, n);
            if (hx1p_hard_up(&run.formula, run.fixed))
                for (size_t v = 1; v < n; ++v) run.free_variables += run.fixed[v] == 0;
            memset(run.schur_phase_bias, 0, n * sizeof(double));
            for (uint32_t i = 0; i < MAX_WITNESS_EVENTS; ++i) {
                run.witnesses[i].snapshot = hx1p_arena_alloc(&run.arena, n, 1, 8);
                if (!run.witnesses[i].snapshot) { ok = false; break; }
            }
        }
    }

    if (ok) {
        run.origin_qpc = hx1p_now_ticks();
        run.deadline_qpc = run.origin_qpc + (uint64_t)run.budget_ms * UINT64_C(1000000);

        pthread_t t_cpu, t_gpu, t_htp;
        bool spawned_cpu = false, spawned_gpu = false, spawned_htp = false;
        if (cpu_enabled(&run)) spawned_cpu = (pthread_create(&t_cpu, NULL, cpu_worker, &run) == 0);
        if (gpu_enabled(&run)) spawned_gpu = (pthread_create(&t_gpu, NULL, swarm_worker, &run) == 0);
        if (run.arm == 'D') spawned_htp = (pthread_create(&t_htp, NULL, htp_worker, &run) == 0);

        if (HX1P_GATE3 && getenv("HHX_INTERRUPT_CHECKPOINT") && (spawned_cpu || spawned_gpu))
            raise(SIGSTOP);
        if (spawned_cpu) pthread_join(t_cpu, NULL);
        if (spawned_gpu) pthread_join(t_gpu, NULL);
        if (spawned_htp) pthread_join(t_htp, NULL);

        ok = (!cpu_enabled(&run) || spawned_cpu) &&
             (!gpu_enabled(&run) || spawned_gpu) &&
             (run.arm != 'D' || spawned_htp);

        /* Policy 2: Separate-process hhx_wcnf_verify replay on all credited curve witnesses after search ends */
        run.verify_start_qpc = hx1p_now_ticks();
        for (uint32_t i = 0; i < run.witness_count && ok; ++i) {
            witness_event_t *ev = &run.witnesses[i];
            if (replay_verify_subprocess(&run, ev->snapshot, ev->cost, ev->serial)) {
                ev->verified = true;
                ++run.validation_count;
            } else {
                atomic_store_explicit(&run.failure, 1, memory_order_release);
                ok = false;
            }
        }
    }

    run.verify_end_qpc = hx1p_now_ticks();
    bool early = HX1P_GATE3 && atomic_load_explicit(&run.closure_qpc, memory_order_acquire) != 0;
    bool gpu_ok = !gpu_enabled(&run) ||
                  (run.gpu_status == HX1P_OK && run.gpu.mem_flags == 17 &&
                   run.gpu.guard_intact && run.gpu.finite && run.gpu.ordering_verified &&
                   (run.gpu.dispatches > 0 || (early && run.gpu.stop_requested)));
    bool htp_ok = (run.arm != 'D') ||
                  (run.htp_closed &&
                   ((run.htp.graph_finalizations == 1 && run.htp.refinements >= 1) || early));
    bool passed = ok && atomic_load_explicit(&run.failure, memory_order_acquire) == 0 &&
                  gpu_ok && htp_ok && hx1p_arena_ok(&run.arena) &&
                  (run.arena.reserved_bytes + run.gpu.gpu_buffer_bytes <= HX1P_ARENA_LIMIT);

    emit_json(&run, passed);
    pthread_rwlock_destroy(&run.mailbox);
    hx1p_arena_destroy(&run.arena);
    return passed ? 0 : 1;
}
