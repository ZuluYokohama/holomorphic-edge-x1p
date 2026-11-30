#include "hx1p_cpu.h"
#include "hx1p_gate1_adreno.h"
#include "hx1p_gate1_htp.h"

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <psapi.h>
#include <inttypes.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define CPU_MASK ((KAFFINITY)0x0f)
#define ACCEL_MASK ((KAFFINITY)0xf0)
#define CPU_WORKERS 4u
#define MAX_VALIDATIONS 128u
#define MAX_GUIDANCE 16u
/* r2: no fixed host window. One pool of HX1P_ARENA_LIMIT minus the verifier charge is split by
   plan_budget() between the formula, the CDCL workers, the Adreno session and the HTP slice. */
#define HTP_SLICE ((size_t)8 * 1024 * 1024)
#define PLAN_SLACK ((size_t)256 * 1024)
#ifndef STUDY_MAX_LEARNED
#define STUDY_MAX_LEARNED 16384u
#endif
#ifndef HX1P_GATE3
#define HX1P_GATE3 0
#endif
#if defined(_MSC_VER)
/* HX1P_GATE3 is a deliberate compile-time switch; with it at 0, `HX1P_GATE3 && x` is constant. */
#pragma warning(disable : 4127)
#endif
#ifndef HX1P_GATE3_ADRENO
#define HX1P_GATE3_ADRENO 0
#endif

typedef enum { PROOF_NONE, PROOF_CPU_OPTIMUM, PROOF_CPU_PARTITION, PROOF_FIXED_SOFT } proof_kind_t;

typedef struct {
    uint32_t variable;
    uint32_t degree;
} partition_variable_t;

typedef struct {
    bool present;
    hx1p_u128_t cost;
    int8_t *model;
    double *confidence;
    unsigned int verified_serial;
    int64_t verified_qpc;
} candidate_t;

typedef struct {
    hx1p_u128_t cost;
    int64_t qpc;
    unsigned int serial;
    unsigned int source;
    bool credited;
} validation_t;

typedef struct {
    uint32_t variable;
    int8_t sign;
    double confidence;
} guidance_t;

typedef struct {
    unsigned int serial;
    int64_t verified_qpc;
    int64_t applied_qpc;
    uint32_t count;
    guidance_t selected[MAX_GUIDANCE];
} guidance_event_t;

typedef struct pilot_t pilot_t;
typedef struct {
    pilot_t *pilot;
    hx1p_arena_t arena;
    unsigned int index;
    int8_t *assignment;
    int8_t *prefix;
    uint64_t generation;
    unsigned int incumbent_token;
    LONG incumbent_epoch;
    int64_t entered_search;
    int64_t interrupt_qpc;
    int64_t finished;
    uint64_t searches;
    uint64_t restarts;
    uint64_t decisions;
    uint64_t conflicts;
    uint64_t learned;
    uint64_t resource_stops;
    uint64_t partition_splits;
    uint64_t partition_closed_leaves;
    uint32_t partition_max_depth;
    uint64_t guided_searches;
    uint64_t guided_resource_stops;
    bool exhausted;
    hx1p_search_result_t result;
} cpu_worker_t;

struct pilot_t {
    wchar_t arm;
    int64_t frequency;
    int64_t origin;
    int64_t deadline;
    int64_t gpu_start;
    int64_t htp_start;
    int64_t verification_start;
    int64_t ended;
    uint32_t budget_ms;
    DWORD cpu_l2_bytes;
    DWORD accelerator_l2_bytes;
    uint64_t seed;
    const wchar_t *input;
    const wchar_t *kernel;
    const wchar_t *qnn;
    const wchar_t *verifier;
    const wchar_t *incident;
    hx1p_wcnf_t formula;
    hx1p_arena_t arena;
    hx1p_arena_t gpu_arena;
    hx1p_arena_t htp_arena;
    cpu_worker_t cpu[CPU_WORKERS];
    SRWLOCK mailbox;
    HANDLE start;
    HANDLE ready;
    HANDLE candidate_ready;
    HANDLE progress;
    HANDLE study_closed;
    HANDLE notify_start;
    HANDLE notify_end;
    volatile LONG failure;
    volatile LONG producers_finished;
    volatile LONG gpu_finished;
    volatile LONG htp_finished;
    volatile LONG verified_epoch;
    volatile LONG64 closure_qpc;
    proof_kind_t closure_kind;
    proof_kind_t claim_kind;
    hx1p_u128_t claim_cost;
    hx1p_u128_t fixed_soft_bound;
    unsigned int claim_worker;
    unsigned int closure_serial;
    unsigned int closure_source;
    int64_t claim_qpc;
    int64_t closure_verified_qpc;
    bool validation_capacity;
    LONG producers;
    uint32_t free_count;
    /* r2 memory plan */
    unsigned int cpu_workers;
    uint32_t gpu_stride;
    size_t worker_bytes;
    size_t gpu_slice_bytes;
    size_t gpu_device_budget;
    size_t plan_room;
    bool plan_cpu_off;
    bool plan_gpu_off;
    const char *plan_note;
    hx1p_soft_index_t soft;
    size_t verifier_charge;
    size_t verifier_high_water;
    int8_t *fixed;
    partition_variable_t *partition_order;
    int8_t *gpu_model;
    int8_t *vet_model;
    double *vet_confidence;
    int8_t *assumptions;
    double *schur_order;
    bool schur_available;
    candidate_t pending[2];
    candidate_t verified[2];
    uint64_t generation;
    hx1p_adreno_result_t gpu;
    hx1p_htp_stats_t htp;
    hx1p_result_t gpu_status;
    bool htp_closed;
    uint64_t htp_refined;
    uint64_t pi_reads;
    uint64_t pg_eligible;
    uint64_t pg_applied;
    uint64_t pg_vars;
    uint64_t pg_abstain;
    uint64_t reverse_reads;
    uint32_t pg_max;
    uint32_t validation_count;
    validation_t validations[MAX_VALIDATIONS];
    guidance_event_t guidance[MAX_VALIDATIONS];
};

static int64_t qpc(void)
{
    LARGE_INTEGER tick;
    QueryPerformanceCounter(&tick);
    return tick.QuadPart;
}

static bool cpu_enabled(const pilot_t *run) { return run->arm != L'B' && !run->plan_cpu_off; }
static bool gpu_enabled(const pilot_t *run) { return run->arm != L'A' && !run->plan_gpu_off; }
static bool hybrid(const pilot_t *run) { return run->arm == L'C' || run->arm == L'D'; }

static bool pin_thread(KAFFINITY mask)
{
    GROUP_AFFINITY desired = {.Mask = mask, .Group = 0};
    GROUP_AFFINITY observed;
    return SetThreadGroupAffinity(GetCurrentThread(), &desired, NULL) &&
           GetThreadGroupAffinity(GetCurrentThread(), &observed) && observed.Group == 0 && observed.Mask == mask;
}

static bool ready_thread(pilot_t *run, KAFFINITY mask)
{
    bool pinned = pin_thread(mask);
    if (!pinned) {
        InterlockedExchange(&run->failure, 1);
    }
    ReleaseSemaphore(run->ready, 1, NULL);
    return WaitForSingleObject(run->start, INFINITE) == WAIT_OBJECT_0 && pinned;
}

static bool available(const pilot_t *run)
{
    return run->deadline > 0 && qpc() < run->deadline &&
        (!HX1P_GATE3 || (InterlockedCompareExchange64((volatile LONG64 *)&run->closure_qpc, 0, 0) == 0 &&
                        InterlockedCompareExchange((volatile LONG *)&run->failure, 0, 0) == 0));
}

static DWORD remaining_ms(const pilot_t *run)
{
    int64_t ticks = run->deadline - qpc();
    return ticks > 0 ? (DWORD)((ticks * 1000) / run->frequency) : 0;
}

/* The caller holds the mailbox lock and the witness has completed independent replay. */
static void close_study(pilot_t *run, const candidate_t *witness, unsigned int source)
{
    const int64_t now = qpc();
    if (run->closure_qpc != 0 || now >= run->deadline || !witness->present) {
        return;
    }
    if (run->claim_kind != PROOF_NONE && hx1p_cost_cmp(witness->cost, run->claim_cost) == 0) {
        run->closure_kind = run->claim_kind;
    } else if (hx1p_cost_cmp(witness->cost, run->fixed_soft_bound) == 0) {
        run->closure_kind = PROOF_FIXED_SOFT;
        run->claim_cost = run->fixed_soft_bound;
        run->claim_qpc = run->origin;
    } else {
        return;
    }
    run->closure_serial = witness->verified_serial;
    run->closure_verified_qpc = witness->verified_qpc;
    run->closure_source = source;
    InterlockedExchange64(&run->closure_qpc, now);
    SetEvent(run->study_closed);
    if (run->notify_end != NULL) { SetEvent(run->notify_end); }
    SetEvent(run->candidate_ready);
}

static void claim_cpu_optimum(cpu_worker_t *worker, hx1p_u128_t cost, proof_kind_t kind)
{
    pilot_t *run = worker->pilot;
    AcquireSRWLockExclusive(&run->mailbox);
    if (available(run)) {
        if (run->claim_kind == PROOF_NONE) {
            run->claim_kind = kind;
            run->claim_cost = cost;
            run->claim_worker = worker->index;
            run->claim_qpc = qpc();
        } else if (hx1p_cost_cmp(cost, run->claim_cost) != 0) {
            InterlockedExchange(&run->failure, 1);
        }
        close_study(run, &run->verified[0], 0);
        close_study(run, &run->verified[1], 1);
    }
    ReleaseSRWLockExclusive(&run->mailbox);
}

static void queue_candidate(pilot_t *run, unsigned int source, const int8_t *model, hx1p_u128_t value,
                            const double *confidence)
{
    if (!available(run)) {
        return;
    }
    AcquireSRWLockExclusive(&run->mailbox);
    candidate_t *slot = &run->pending[source];
    candidate_t *best = &run->verified[source];
    bool improved = (!HX1P_GATE3 || available(run)) &&
                    (!slot->present || hx1p_cost_cmp(value, slot->cost) < 0) &&
                    (!best->present || hx1p_cost_cmp(value, best->cost) < 0);
    if (improved) {
        size_t model_bytes = (size_t)run->formula.variables + 1;
        memcpy(slot->model, model, model_bytes);
        if (confidence != NULL) {
            memcpy(slot->confidence, confidence, model_bytes * sizeof(*confidence));
        }
        slot->cost = value;
        slot->present = true;
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    if (improved) {
        SetEvent(run->candidate_ready);
    }
}

static void cpu_candidate(void *context, const int8_t *model, hx1p_u128_t cost)
{
    cpu_worker_t *worker = context;
    queue_candidate(worker->pilot, 0, model, cost, NULL);
}

static bool cpu_stop(void *context)
{
    cpu_worker_t *worker = context;
    if (worker->entered_search == 0) {
        worker->entered_search = qpc();
    }
    return !available(worker->pilot) || (HX1P_GATE3 && worker->interrupt_qpc != 0 && qpc() >= worker->interrupt_qpc);
}

static bool cpu_incumbent(void *context, int8_t *model, hx1p_u128_t *cost)
{
    cpu_worker_t *worker = context;
    pilot_t *run = worker->pilot;
    AcquireSRWLockExclusive(&run->mailbox);
    bool found = run->verified[1].present && worker->generation != run->generation;
    if (found) {
        worker->generation = run->generation;
        memcpy(model, run->verified[1].model, (size_t)run->formula.variables + 1);
        *cost = run->verified[1].cost;
        ++run->pi_reads;
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    return found;
}

static bool study_restart_incumbent(void *context, int8_t *model, hx1p_u128_t *cost)
{
    cpu_worker_t *worker = context;
    pilot_t *run = worker->pilot;
    LONG epoch = InterlockedCompareExchange(&run->verified_epoch, 0, 0);
    if (worker->incumbent_epoch == epoch) {
        return false;
    }
    AcquireSRWLockExclusive(&run->mailbox);
    worker->incumbent_epoch = run->verified_epoch;
    candidate_t *cpu = &run->verified[0];
    candidate_t *adreno = &run->verified[1];
    const candidate_t *best = cpu;
    if (adreno->present && (!cpu->present || hx1p_cost_cmp(adreno->cost, cpu->cost) <= 0)) {
        best = adreno;
    }
    bool found = best->present && worker->incumbent_token != best->verified_serial + 1;
    if (found) {
        worker->incumbent_token = best->verified_serial + 1;
        if (best == adreno && worker->generation != run->generation) {
            worker->generation = run->generation;
            ++run->pi_reads;
        }
        memcpy(model, best->model, (size_t)run->formula.variables + 1);
        *cost = best->cost;
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    return found;
}

static void producer_done(pilot_t *run)
{
    InterlockedIncrement(&run->producers_finished);
    SetEvent(run->candidate_ready);
}

static uint32_t select_guidance(pilot_t *run, uint64_t *last, guidance_event_t *event)
{
    uint32_t count = 0;
    AcquireSRWLockExclusive(&run->mailbox);
    const candidate_t *hint = &run->verified[1];
    if (hint->present && *last != run->generation && run->schur_available) {
        *last = run->generation;
        memset(run->assumptions, 0, (size_t)run->formula.variables + 1);
        for (uint32_t selected = 0; selected < run->free_count / 10 && selected < MAX_GUIDANCE; ++selected) {
            uint32_t best = 0;
            double rank = -1.0;
            for (uint32_t i = 1; i <= run->formula.variables; ++i) {
                if (run->fixed[i] != 0 || run->assumptions[i] != 0 ||
                    !isfinite(hint->confidence[i]) || hint->confidence[i] < 0.80 || hint->confidence[i] > 1.0) {
                    continue;
                }
                double score = hint->confidence[i] * (1.0 + run->schur_order[i]);
                if (score > rank) {
                    best = i;
                    rank = score;
                }
            }
            if (best == 0) {
                break;
            }
            run->assumptions[best] = hint->model[best];
            event->selected[count] = (guidance_t){best, hint->model[best], hint->confidence[best]};
            ++count;
        }
        if (count != 0) {
            event->serial = hint->verified_serial;
            event->verified_qpc = hint->verified_qpc;
            event->count = count;
            ++run->pg_eligible;
        }
    } else if (!hint->present) {
        ++run->pg_abstain;
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    return count;
}

static bool new_incumbent(const cpu_worker_t *worker)
{
    pilot_t *run = worker->pilot;
    AcquireSRWLockShared(&run->mailbox);
    bool pending = run->generation != worker->generation;
    ReleaseSRWLockShared(&run->mailbox);
    return pending;
}

static void credit_guidance(pilot_t *run, uint32_t selected)
{
    ++run->pg_applied;
    run->pg_vars += selected;
    if (selected > run->pg_max) {
        run->pg_max = selected;
    }
}

static void study_guidance(cpu_worker_t *worker, hx1p_search_hooks_t hooks, uint64_t *consumed)
{
    pilot_t *run = worker->pilot;
    if (run->pg_applied == MAX_VALIDATIONS || !available(run)) {
        return;
    }
    guidance_event_t *event = &run->guidance[run->pg_applied];
    uint32_t selected = select_guidance(run, consumed, event);
    if (selected == 0 || !available(run)) {
        return;
    }
    hooks.incumbent = NULL;
    hooks.assumptions = run->assumptions;
    hooks.strict_cutoff = NULL;
    hx1p_arena_reset_slice(&worker->arena);
    event->applied_qpc = qpc();
    worker->interrupt_qpc = event->applied_qpc + run->frequency / 10;
    hx1p_search_result_t result = hx1p_cpu_solve_hooked(&run->formula, &worker->arena, worker->assignment, &hooks);
    ++worker->guided_searches;
    if (result.resource_limit) {
        ++worker->guided_resource_stops;
    }
    if (result.assumptions_applied == selected) {
        credit_guidance(run, selected);
    } else if (!result.resource_limit) {
        InterlockedExchange(&run->failure, 1);
    }
}

static bool verified_cutoff(pilot_t *run, hx1p_u128_t *cutoff)
{
    AcquireSRWLockShared(&run->mailbox);
    const candidate_t *best = &run->verified[0];
    const candidate_t *adreno = &run->verified[1];
    if (adreno->present && (!best->present || hx1p_cost_cmp(adreno->cost, best->cost) < 0)) { best = adreno; }
    const bool found = best->present;
    if (found) { *cutoff = best->cost; }
    ReleaseSRWLockShared(&run->mailbox);
    return found;
}

static uint32_t partition_variable(const cpu_worker_t *worker, uint32_t depth)
{
    const pilot_t *run = worker->pilot;
    const uint32_t rotation = worker->index % run->free_count;
    return run->partition_order[(depth + rotation) % run->free_count].variable;
}

static int8_t partition_first(const cpu_worker_t *worker, uint32_t variable)
{
    uint64_t parity = worker->pilot->seed + worker->index + variable;
    return (parity & 1u) != 0 ? 1 : -1;
}

/* Advance the disjoint DFS cover by taking the pending sibling of the deepest open ancestor. */
static bool next_partition(cpu_worker_t *worker, uint32_t *depth)
{
    while (*depth > 0) {
        uint32_t variable = partition_variable(worker, *depth - 1);
        int8_t first = partition_first(worker, variable);
        if (worker->prefix[variable] == first) {
            worker->prefix[variable] = (int8_t)-first;
            return true;
        }
        worker->prefix[variable] = 0;
        --*depth;
    }
    return false;
}

static void run_study_cpu(cpu_worker_t *worker)
{
    pilot_t *run = worker->pilot;
    const bool guidance_worker = worker->index == 0 && run->arm == L'D';
    uint64_t consumed = 0;
    uint32_t depth = 0;
    bool have_floor = false;
    hx1p_u128_t floor = {0};
    hx1p_search_hooks_t hooks = {.context = worker, .stop = cpu_stop, .candidate = cpu_candidate,
                                .max_learned = STUDY_MAX_LEARNED, .soft = &run->soft};
    while (available(run)) {
        if (worker->searches != 0) {
            hx1p_arena_reset_slice(&worker->arena);
            ++worker->restarts;
        }
        worker->incumbent_token = 0;
        worker->incumbent_epoch = -1;
        worker->interrupt_qpc = guidance_worker ? qpc() + run->frequency / 10 : 0;
        hooks.seed = run->seed + worker->index + CPU_WORKERS * worker->searches;
        hx1p_u128_t cutoff = {0};
        hooks.strict_cutoff = depth > 0 && verified_cutoff(run, &cutoff) ? &cutoff : NULL;
        hooks.assumptions = depth > 0 ? worker->prefix : NULL;
        hooks.incumbent = depth == 0 ? study_restart_incumbent : NULL;
        hx1p_search_result_t result = hx1p_cpu_solve_hooked(&run->formula, &worker->arena, worker->assignment, &hooks);
        worker->result = result;
        ++worker->searches;
        worker->decisions += result.decisions;
        worker->conflicts += result.conflicts;
        worker->learned += result.learned;
        if (result.resource_limit) {
            ++worker->resource_stops;
            if (depth == run->free_count || (result.decisions == 0 && result.conflicts == 0 && result.learned == 0)) {
                worker->exhausted = true;
                break;
            }
            uint32_t variable = partition_variable(worker, depth++);
            worker->prefix[variable] = partition_first(worker, variable);
            ++worker->partition_splits;
            if (depth > worker->partition_max_depth) { worker->partition_max_depth = depth; }
        } else if (result.assumptions_applied != depth || result.status == HX1P_VERIFY_FAULT) {
            InterlockedExchange(&run->failure, 1);
            break;
        } else if (result.status == HX1P_OPTIMUM || result.status == HX1P_UNSAT) {
            if (depth == 0) {
                if (result.status == HX1P_OPTIMUM) { claim_cpu_optimum(worker, result.cost, PROOF_CPU_OPTIMUM); }
                else { InterlockedExchange(&run->failure, 1); }
                break;
            }
            bool finite_floor = result.status == HX1P_OPTIMUM || hooks.strict_cutoff != NULL;
            if (finite_floor) {
                hx1p_u128_t leaf_floor = result.status == HX1P_OPTIMUM ? result.cost : cutoff;
                if (!have_floor || hx1p_cost_cmp(leaf_floor, floor) < 0) { floor = leaf_floor; }
                have_floor = true;
            }
            ++worker->partition_closed_leaves;
            if (!next_partition(worker, &depth)) {
                if (have_floor && worker->partition_closed_leaves == worker->partition_splits + 1) {
                    claim_cpu_optimum(worker, floor, PROOF_CPU_PARTITION);
                } else {
                    InterlockedExchange(&run->failure, 1);
                }
                break;
            }
        }
        if (guidance_worker) {
            study_guidance(worker, hooks, &consumed);
        }
    }
}

static DWORD WINAPI run_cpu(void *opaque)
{
    cpu_worker_t *worker = opaque;
    pilot_t *run = worker->pilot;
    bool pinned = pin_thread(CPU_MASK);
    if (!pinned) {
        InterlockedExchange(&run->failure, 1);
    }
    ReleaseSemaphore(run->ready, 1, NULL);
    if (worker->index == 0) {
        /* Nothing before this event calls OpenCL, QNN, or the witness verifier. */
        WaitForSingleObject(run->progress, INFINITE);
        run->origin = qpc();
        run->deadline = run->origin + (run->frequency * run->budget_ms) / 1000;
        if (run->notify_start != NULL) { SetEvent(run->notify_start); }
        SetEvent(run->start);
    } else {
        WaitForSingleObject(run->start, INFINITE);
    }
    if (pinned && HX1P_GATE3) {
        run_study_cpu(worker);
    } else if (pinned) {
        hx1p_search_hooks_t hooks = {.context = worker, .seed = run->seed + worker->index,
            .stop = cpu_stop, .candidate = cpu_candidate, .incumbent = hybrid(run) ? cpu_incumbent : NULL,
            .soft = &run->soft};
        worker->result = hx1p_cpu_solve_hooked(&run->formula, &worker->arena, worker->assignment, &hooks);
        if (worker->result.resource_limit) {
            InterlockedExchange(&run->failure, 1);
        }
        if (worker->index == 0 && hybrid(run)) {
            uint64_t consumed = 0;
            while (available(run)) {
                if (new_incumbent(worker)) {
                    hx1p_arena_reset_slice(&worker->arena);
                    hx1p_search_result_t seeded = hx1p_cpu_solve_hooked(&run->formula, &worker->arena,
                                                                      worker->assignment, &hooks);
                    if (seeded.resource_limit) {
                        InterlockedExchange(&run->failure, 1);
                    }
                }
                if (run->arm == L'D' && run->pg_applied < MAX_VALIDATIONS) {
                    guidance_event_t *event = &run->guidance[run->pg_applied];
                    uint32_t selected = select_guidance(run, &consumed, event);
                    if (selected != 0) {
                        hx1p_search_hooks_t restricted = hooks;
                        restricted.incumbent = NULL;
                        restricted.assumptions = run->assumptions;
                        hx1p_arena_reset_slice(&worker->arena);
                        event->applied_qpc = qpc();
                        hx1p_search_result_t guided = hx1p_cpu_solve_hooked(&run->formula, &worker->arena,
                                                                          worker->assignment, &restricted);
                        if (guided.assumptions_applied != selected || guided.resource_limit) {
                            InterlockedExchange(&run->failure, 1);
                        } else {
                            credit_guidance(run, selected);
                        }
                    }
                }
                bool devices_done = InterlockedCompareExchange(&run->gpu_finished, 0, 0) != 0 &&
                    (run->arm != L'D' || InterlockedCompareExchange(&run->htp_finished, 0, 0) != 0);
                if (devices_done && worker->generation != 0 && !new_incumbent(worker)) {
                    break;
                }
                Sleep(1);
            }
        }
    }
    if (!hx1p_arena_ok(&worker->arena)) {
        InterlockedExchange(&run->failure, 1);
    }
    worker->finished = qpc();
    producer_done(run);
    return 0;
}

static bool witness_files(const pilot_t *run, unsigned int serial, wchar_t witness[1024], wchar_t receipt[1024])
{
    return swprintf_s(witness, 1024, L"%ls\\witness-%04u.log", run->incident, serial) > 0 &&
           swprintf_s(receipt, 1024, L"%ls\\verify-%04u.log", run->incident, serial) > 0;
}

static bool stage_witness(const pilot_t *run, const int8_t *assignment, hx1p_u128_t cost, const wchar_t *path)
{
    FILE *file;
    if (_wfopen_s(&file, path, L"wbx") != 0) {
        return false;
    }
    char text[40];
    hx1p_cost_format(cost, text);
    bool ok = fprintf(file, "o %s\ns SATISFIABLE\nv ", text) >= 0;
    for (uint32_t i = 1; i <= run->formula.variables && ok; ++i) {
        ok = (assignment[i] == 1 || assignment[i] == -1) && fputc(assignment[i] > 0 ? '1' : '0', file) != EOF;
    }
    ok = fputc('\n', file) != EOF && ok;
    return fclose(file) == 0 && ok;
}

static bool replay_process(pilot_t *run, const wchar_t *witness, const wchar_t *receipt, hx1p_u128_t cost)
{
    wchar_t args[4096];
    if (swprintf_s(args, 4096, L"\"%ls\" \"%ls\" \"%ls\"", run->verifier, run->input, witness) <= 0) {
        return false;
    }
    SECURITY_ATTRIBUTES inheritable = {sizeof(inheritable), NULL, TRUE};
    HANDLE log = CreateFileW(receipt, GENERIC_WRITE, FILE_SHARE_READ, &inheritable, CREATE_NEW,
                             FILE_ATTRIBUTE_NORMAL, NULL);
    if (log == INVALID_HANDLE_VALUE) {
        return false;
    }
    HANDLE input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &inheritable,
                              OPEN_EXISTING, 0, NULL);
    STARTUPINFOW startup = {.cb = sizeof(startup), .dwFlags = STARTF_USESTDHANDLES,
                           .hStdInput = input, .hStdOutput = log, .hStdError = log};
    PROCESS_INFORMATION process = {0};
    bool launched = input != INVALID_HANDLE_VALUE && CreateProcessW(run->verifier, args, NULL, NULL,
        TRUE, CREATE_SUSPENDED | CREATE_NO_WINDOW, NULL, run->incident, &startup, &process);
    CloseHandle(log);
    if (input != INVALID_HANDLE_VALUE) {
        CloseHandle(input);
    }
    if (!launched) {
        return false;
    }
    DWORD_PTR mask = 0, system = 0;
    bool pinned = SetProcessAffinityMask(process.hProcess, ACCEL_MASK) &&
                  GetProcessAffinityMask(process.hProcess, &mask, &system) && mask == ACCEL_MASK;
    bool finished = pinned && ResumeThread(process.hThread) != (DWORD)-1 &&
                    WaitForSingleObject(process.hProcess, remaining_ms(run)) == WAIT_OBJECT_0;
    DWORD code = 1;
    if (!finished) {
        TerminateProcess(process.hProcess, 1);
        WaitForSingleObject(process.hProcess, 3000);
    } else {
        GetExitCodeProcess(process.hProcess, &code);
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    FILE *file;
    if (code != 0 || _wfopen_s(&file, receipt, L"rb") != 0) {
        return false;
    }
    char text[40], expected[128], output[192];
    hx1p_cost_format(cost, text);
    (void)sprintf_s(expected, sizeof(expected), "[VERIFY PASS] hard_violations=0 soft_cost=%s arena_high_water_bytes=", text);
    bool valid = fgets(output, sizeof(output), file) != NULL && strncmp(output, expected, strlen(expected)) == 0;
    if (HX1P_GATE3 && valid) {
        size_t reported = 0;
        for (const char *digit = output + strlen(expected); *digit >= '0' && *digit <= '9'; ++digit) {
            if (reported > (SIZE_MAX - 9u) / 10u) { reported = SIZE_MAX; break; }
            reported = reported * 10u + (size_t)(*digit - '0');
        }
        valid = reported != 0 && reported <= run->verifier_charge - 4096u;
        if (reported > run->verifier_high_water) { run->verifier_high_water = reported; }
    }
    return fclose(file) == 0 && valid;
}

static int pop_candidate(pilot_t *run, hx1p_u128_t *cost)
{
    AcquireSRWLockExclusive(&run->mailbox);
    int selected = run->pending[0].present ? 0 : (run->pending[1].present ? 1 : -1);
    if (selected >= 0) {
        candidate_t *entry = &run->pending[selected];
        size_t size = (size_t)run->formula.variables + 1;
        memcpy(run->vet_model, entry->model, size);
        if (selected == 1) {
            memcpy(run->vet_confidence, entry->confidence, size * sizeof(double));
        }
        *cost = entry->cost;
        entry->present = false;
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    return selected;
}

static void accept_witness(pilot_t *run, unsigned int source, hx1p_u128_t cost, unsigned int serial, int64_t now,
                           bool *have_best, hx1p_u128_t *best)
{
    AcquireSRWLockExclusive(&run->mailbox);
    if (HX1P_GATE3 && run->closure_qpc != 0) {
        ReleaseSRWLockExclusive(&run->mailbox);
        return;
    }
    candidate_t *record = &run->verified[source];
    if (!record->present || hx1p_cost_cmp(cost, record->cost) < 0) {
        size_t size = (size_t)run->formula.variables + 1;
        record->present = true;
        record->cost = cost;
        record->verified_serial = serial;
        record->verified_qpc = now;
        memcpy(record->model, run->vet_model, size);
        if (source == 1) {
            memcpy(record->confidence, run->vet_confidence, size * sizeof(double));
            ++run->generation;
        }
        if (HX1P_GATE3) {
            InterlockedIncrement(&run->verified_epoch);
            close_study(run, record, source);
        }
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    bool credited = !*have_best || hx1p_cost_cmp(cost, *best) < 0;
    if (credited) {
        *have_best = true;
        *best = cost;
    }
    run->validations[run->validation_count++] = (validation_t){cost, now, serial, source, credited};
}

static DWORD WINAPI run_verifier(void *opaque)
{
    pilot_t *run = opaque;
    if (!ready_thread(run, ACCEL_MASK)) {
        return 0;
    }
    run->verification_start = qpc();
    bool have_best = false;
    hx1p_u128_t best = {0};
    unsigned int serial = 0;
    while (available(run)) {
        hx1p_u128_t cost;
        int source = pop_candidate(run, &cost);
        if (source < 0) {
            if (InterlockedCompareExchange(&run->producers_finished, 0, 0) == run->producers) {
                break;
            }
            WaitForSingleObject(run->candidate_ready, remaining_ms(run));
            continue;
        }
        if (remaining_ms(run) < 25) {
            break;
        }
        wchar_t witness[1024], receipt[1024];
        if (HX1P_GATE3 && run->validation_count == MAX_VALIDATIONS) {
            run->validation_capacity = true;
            break;
        }
        if (run->validation_count == MAX_VALIDATIONS || !witness_files(run, serial, witness, receipt) ||
            !stage_witness(run, run->vet_model, cost, witness)) {
            InterlockedExchange(&run->failure, 1);
            break;
        }
        bool verified = replay_process(run, witness, receipt, cost);
        int64_t now = qpc();
        if (verified && now <= run->deadline) {
            accept_witness(run, (unsigned int)source, cost, serial, now, &have_best, &best);
        } else if (!verified && now < run->deadline && (!HX1P_GATE3 || available(run))) {
            InterlockedExchange(&run->failure, 1);
        }
        ++serial;
    }
    return 0;
}

static bool gpu_reverse(void *context, int8_t *model, hx1p_u128_t *cost)
{
    pilot_t *run = context;
    AcquireSRWLockExclusive(&run->mailbox);
    bool present = run->verified[0].present;
    if (present) {
        memcpy(model, run->verified[0].model, (size_t)run->formula.variables + 1);
        *cost = run->verified[0].cost;
        ++run->reverse_reads;
    }
    ReleaseSRWLockExclusive(&run->mailbox);
    return present;
}

static void gpu_candidate(void *context, const int8_t *model, hx1p_u128_t cost, uint64_t chain,
                          const double *confidence)
{
    (void)chain;
    queue_candidate(context, 1, model, cost, confidence);
}

static bool gpu_stop(void *context)
{
    return !available(context);
}

static DWORD WINAPI run_gpu(void *opaque)
{
    pilot_t *run = opaque;
    if (ready_thread(run, ACCEL_MASK)) {
        run->gpu_start = qpc();
        const hx1p_adreno_options_t options = {
            .seed = run->seed, .chains = 192, .batch_stride = run->gpu_stride, .max_steps = 192,
            .deadline_qpc = (uint64_t)run->deadline,
            .memory_limit_bytes = run->gpu_arena.reserved_bytes + run->gpu_device_budget,
            .reverse = hybrid(run) ? gpu_reverse : NULL, .publish = gpu_candidate, .context = run,
            .continuous = HX1P_GATE3 != 0, .stop = HX1P_GATE3 ? gpu_stop : NULL,
            .shard_steps = HX1P_GATE3_ADRENO ? 16 : 0,
        };
        run->gpu_status = hx1p_adreno_solve(&run->formula, &run->gpu_arena, run->kernel, &options,
                                          run->gpu_model, &run->gpu);
        if ((run->gpu_status != HX1P_OK && (!HX1P_GATE3 || run->gpu_status != HX1P_LIMIT)) ||
            !hx1p_arena_ok(&run->gpu_arena)) {
            InterlockedExchange(&run->failure, 1);
        }
    }
    InterlockedExchange(&run->gpu_finished, 1);
    producer_done(run);
    return 0;
}

static void form_schur(const pilot_t *run, size_t n, size_t k, const uint32_t vars[16],
                       hx1p_complex64_t *coupling, hx1p_complex64_t *separator, hx1p_complex64_t *exact,
                       hx1p_complex64_t *rhs)
{
    double peak = 1.0;
    for (uint32_t i = 0; i < run->formula.clauses; ++i) {
        peak = fmax(peak, (double)run->formula.rows[i].weight);
    }
    for (uint32_t row = 0; row < run->formula.clauses; ++row) {
        const hx1p_clause_t *clause = &run->formula.rows[row];
        double scale = clause->weight == 0 ? 0.02 : 0.02 * sqrt((double)clause->weight / peak);
        for (uint32_t j = 0; j < clause->count; ++j) {
            int32_t literal = run->formula.literals[clause->offset + j];
            for (size_t v = 0; v < n; ++v) {
                if (vars[v] == hx1p_var(literal)) {
                    hx1p_complex64_t *a = &coupling[(row % k) * n + v];
                    a->re += literal > 0 ? scale : -scale;
                    a->im += (j & 1u) != 0 ? -scale * 0.25 : scale * 0.25;
                    rhs[v].re += literal > 0 ? scale : -scale;
                    rhs[v].im += scale * 0.125;
                    break;
                }
            }
        }
    }
    for (size_t i = 0; i < n; ++i) {
        /* Positive diagonal regularization makes the reference Schur system invertible. */
        separator[i * n + i].re = (double)n + 2.0;
        for (size_t j = 0; j < n; ++j) {
            hx1p_complex64_t value = separator[i * n + j];
            for (size_t r = 0; r < k; ++r) {
                hx1p_complex64_t a = coupling[r * n + i], b = coupling[r * n + j];
                value.re -= a.re * b.re + a.im * b.im;
                value.im -= a.re * b.im - a.im * b.re;
            }
            exact[i * n + j] = value;
        }
    }
}

static DWORD WINAPI run_htp(void *opaque)
{
    pilot_t *run = opaque;
    if (!ready_thread(run, ACCEL_MASK)) {
        InterlockedExchange(&run->htp_finished, 1);
        producer_done(run);
        return 0;
    }
    run->htp_start = qpc();
    if (HX1P_GATE3 && !available(run)) {
        InterlockedExchange(&run->htp_finished, 1);
        producer_done(run);
        return 0;
    }
    uint32_t vars[16];
    size_t n = 0;
    for (uint32_t i = 1; i <= run->formula.variables && n < 16; ++i) {
        if (run->fixed[i] == 0) {
            vars[n++] = i;
        }
    }
    size_t k = run->formula.clauses < 16 ? run->formula.clauses : 16;
    hx1p_arena_t *arena = &run->htp_arena;
    hx1p_complex64_t *coupling = hx1p_arena_alloc(arena, k * n, sizeof(*coupling), 64);
    hx1p_complex64_t *separator = hx1p_arena_alloc(arena, n * n, sizeof(*separator), 64);
    hx1p_complex64_t *exact = hx1p_arena_alloc(arena, n * n, sizeof(*exact), 64);
    hx1p_complex64_t *rhs = hx1p_arena_alloc(arena, n, sizeof(*rhs), 64);
    hx1p_complex64_t *solution = hx1p_arena_alloc(arena, n, sizeof(*solution), 64);
    hx1p_complex64_t *residual = hx1p_arena_alloc(arena, n, sizeof(*residual), 64);
    bool admitted = n != 0 && k != 0 && coupling != NULL && separator != NULL && exact != NULL &&
                    rhs != NULL && solution != NULL && residual != NULL;
    hx1p_htp_t *htp = admitted ? hx1p_htp_open(arena, run->qnn,
        run->budget_ms == 1000 ? HX1P_HTP_BURST : HX1P_HTP_SUSTAINED, &run->htp) : NULL;
    if (htp != NULL) {
        form_schur(run, n, k, vars, coupling, separator, exact, rhs);
        hx1p_complex64_t baseline_rhs[16];
        memcpy(baseline_rhs, rhs, n * sizeof(*rhs));
        uint64_t consumed = 0;
        for (uint64_t step = 0; (HX1P_GATE3 || step < 8) && available(run); ++step) {
            /* The second and later solves reuse the same block shape and finalized graph. */
            if (HX1P_GATE3 && step >= 2) {
                AcquireSRWLockShared(&run->mailbox);
                bool new_hint = run->generation != consumed && run->verified[1].present;
                if (new_hint) {
                    consumed = run->generation;
                    for (size_t i = 0; i < n; ++i) {
                        rhs[i] = baseline_rhs[i];
                        rhs[i].re += 0.01 * run->verified[1].model[vars[i]];
                    }
                }
                ReleaseSRWLockShared(&run->mailbox);
                if (!new_hint) { --step; Sleep(10); continue; }
            } else if (HX1P_GATE3 && step != 0) {
                for (size_t i = 0; i < n; ++i) {
                    rhs[i] = (hx1p_complex64_t){baseline_rhs[i].im, -baseline_rhs[i].re};
                }
            } else if (!HX1P_GATE3) {
                size_t i = step % n;
                rhs[i].re += (step & 1u) != 0 ? -0.01 : 0.01;
            }
            hx1p_ir_result_t refinement;
            if (!hx1p_htp_schur_refine(htp, n, k, coupling, coupling, separator, exact, rhs,
                                       solution, residual, &refinement)) {
                InterlockedExchange(&run->failure, 1);
                break;
            }
            ++run->htp_refined;
            AcquireSRWLockExclusive(&run->mailbox);
            for (size_t j = 0; j < n; ++j) {
                run->schur_order[vars[j]] = fmin(1.0, hypot(solution[j].re, solution[j].im));
            }
            run->schur_available = true;
            ReleaseSRWLockExclusive(&run->mailbox);
        }
        run->htp_closed = hx1p_htp_close(htp);
    }
    if (htp == NULL || !run->htp_closed || !hx1p_arena_ok(arena)) {
        InterlockedExchange(&run->failure, 1);
    }
    InterlockedExchange(&run->htp_finished, 1);
    producer_done(run);
    return 0;
}

static bool inspect_l2(pilot_t *run)
{
    DWORD bytes = 0;
    GetLogicalProcessorInformationEx(RelationCache, NULL, &bytes);
    if (bytes == 0 || bytes > 65536) {
        return false;
    }
    unsigned char *topology = hx1p_arena_alloc(&run->arena, bytes, 1, 64);
    if (topology == NULL || !GetLogicalProcessorInformationEx(RelationCache,
        (PSYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX)topology, &bytes)) {
        return false;
    }
    for (DWORD offset = 0; offset < bytes;) {
        if (bytes - offset < FIELD_OFFSET(SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX, Cache) +
            sizeof(CACHE_RELATIONSHIP)) {
            return false;
        }
        const SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX *entry =
            (const SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX *)(topology + offset);
        if (entry->Size == 0 || entry->Size > bytes - offset || entry->Relationship != RelationCache) {
            return false;
        }
        const CACHE_RELATIONSHIP *cache = &entry->Cache;
        if (cache->Level == 2 && cache->GroupCount == 1 && cache->GroupMask.Group == 0) {
            if (cache->GroupMask.Mask == CPU_MASK) {
                run->cpu_l2_bytes = cache->CacheSize;
            } else if (cache->GroupMask.Mask == ACCEL_MASK) {
                run->accelerator_l2_bytes = cache->CacheSize;
            }
        }
        offset += entry->Size;
    }
    return run->cpu_l2_bytes > 0 && run->accelerator_l2_bytes > 0;
}

static int compare_partition_variables(const void *left, const void *right)
{
    const partition_variable_t *a = left, *b = right;
    if (a->degree != b->degree) { return a->degree > b->degree ? -1 : 1; }
    return (a->variable > b->variable) - (a->variable < b->variable);
}

static bool order_partitions(pilot_t *run, size_t slots)
{
    uint32_t *degree = hx1p_arena_alloc(&run->arena, slots, sizeof(*degree), 64);
    run->partition_order = hx1p_arena_alloc(&run->arena, run->free_count, sizeof(*run->partition_order), 64);
    if (degree == NULL || run->partition_order == NULL) { return false; }
    for (uint32_t i = 0; i < run->formula.literal_count; ++i) {
        ++degree[hx1p_var(run->formula.literals[i])];
    }
    uint32_t filled = 0;
    for (uint32_t variable = 1; variable <= run->formula.variables; ++variable) {
        if (run->fixed[variable] == 0) {
            run->partition_order[filled++] = (partition_variable_t){variable, degree[variable]};
        }
    }
    qsort(run->partition_order, filled, sizeof(*run->partition_order), compare_partition_variables);
    return true;
}

static size_t round64_up(size_t bytes) { return (bytes + 63u) & ~(size_t)63u; }
static size_t round64_down(size_t bytes) { return bytes & ~(size_t)63u; }

/* r2: split one unified pool (HX1P_ARENA_LIMIT minus the verifier process charge) between the
   loaded formula, the CDCL workers and the Adreno session, sized from the formula itself.
   Degrades to one engine instead of failing; fails only when neither engine fits. */
static bool plan_budget(pilot_t *run, bool want_cpu, bool want_gpu, size_t slots)
{
    const size_t limit = HX1P_ARENA_LIMIT - run->verifier_charge;
    const size_t used = run->arena.committed_bytes + PLAN_SLACK;
    const size_t htp = run->arm == L'D' ? HTP_SLICE : 0;
    size_t room = limit > used + htp ? limit - used - htp : 0;
    run->plan_room = room;
    const size_t soft = want_cpu ? round64_up(hx1p_soft_index_bytes(&run->formula)) : 0;
    const size_t per_worker_extra = 2u * round64_up(slots) + 128u;
    const size_t cpu_min = round64_up(hx1p_cpu_min_bytes(&run->formula)) + per_worker_extra;
    const bool segmented = HX1P_GATE3_ADRENO != 0;
    const size_t gpu_host = round64_up(hx1p_adreno_host_bytes(&run->formula));
    const uint32_t max_stride = HX1P_GATE3_ADRENO ? 8u : 64u;
    run->gpu_stride = 0;
    if (want_gpu && room > gpu_host) {
        /* With a CPU partner the GPU first gets at most half; then whatever one worker leaves. */
        const size_t caps[2] = {want_cpu ? room / 2u : room,
                                want_cpu && room > soft + cpu_min ? room - soft - cpu_min : 0};
        for (int pass = 0; pass < 2 && run->gpu_stride == 0; ++pass) {
            for (uint32_t stride = max_stride; stride >= 1u; stride /= 2u) {
                const size_t device = hx1p_adreno_device_bytes(&run->formula, stride, segmented);
                if (gpu_host + device <= caps[pass]) {
                    run->gpu_stride = stride;
                    run->gpu_device_budget = device;
                    break;
                }
            }
        }
    }
    run->plan_gpu_off = run->gpu_stride == 0;
    run->gpu_slice_bytes = run->plan_gpu_off ? 0 : gpu_host;
    size_t cpu_room = room - (run->plan_gpu_off ? 0 : gpu_host + run->gpu_device_budget);
    run->cpu_workers = 0;
    if (want_cpu && cpu_room > soft + cpu_min) {
        cpu_room -= soft;
        const size_t n = cpu_room / cpu_min;
        run->cpu_workers = (unsigned int)(n > CPU_WORKERS ? CPU_WORKERS : n);
        /* Small formulas keep r1's 3 MiB slices; large ones get room proportional to need. */
        const size_t cap = cpu_min * 4u > ((size_t)3 << 20) ? cpu_min * 4u : ((size_t)3 << 20);
        size_t share = cpu_room / run->cpu_workers - per_worker_extra;
        run->worker_bytes = round64_down(share < cap ? share : cap);
    }
    run->plan_cpu_off = run->cpu_workers == 0;
    const bool cpu_on = want_cpu && !run->plan_cpu_off, gpu_on = want_gpu && !run->plan_gpu_off;
    run->plan_note = cpu_on && gpu_on ? "hybrid" : cpu_on ? (want_gpu ? "gpu_excluded_memory" : "cpu_only") :
                     gpu_on ? (want_cpu ? "cpu_excluded_memory" : "gpu_only") : "no_engine_fits";
    return cpu_on || gpu_on;
}

static bool allocate(pilot_t *run)
{
    run->plan_note = "load_failed";
    if (!hx1p_arena_init(&run->arena, HX1P_ARENA_LIMIT) || (!HX1P_GATE3 && !inspect_l2(run)) ||
        hx1p_wcnf_load(run->input, &run->arena, &run->formula) != HX1P_OK || run->formula.variables == 0) {
        return false;
    }
    size_t slots = (size_t)run->formula.variables + 1;
    if (HX1P_GATE3) {
        /* The sealed verifier uses the same WCNF loader, followed by a byte per model slot. */
        run->verifier_charge = ((run->arena.used_bytes + slots + 4095u) & ~(size_t)4095u) + 4096u;
        run->plan_note = "formula_twice_exceeds_limit";   /* host copy plus verifier copy */
        if (run->verifier_charge + run->arena.committed_bytes >= HX1P_ARENA_LIMIT || !inspect_l2(run)) { return false; }
    }
#define FIELD(name, type) \
    run->name = hx1p_arena_alloc(&run->arena, slots, sizeof(type), 64); \
    if (run->name == NULL) { return false; }
    FIELD(fixed, int8_t);
    FIELD(gpu_model, int8_t);
    FIELD(vet_model, int8_t);
    FIELD(vet_confidence, double);
    FIELD(assumptions, int8_t);
    FIELD(schur_order, double);
    FIELD(pending[0].model, int8_t);
    FIELD(pending[1].model, int8_t);
    FIELD(pending[1].confidence, double);
    FIELD(verified[0].model, int8_t);
    FIELD(verified[1].model, int8_t);
    FIELD(verified[1].confidence, double);
#undef FIELD
    if (!hx1p_hard_up(&run->formula, run->fixed)) {
        return false;
    }
    for (uint32_t i = 1; i <= run->formula.variables; ++i) {
        run->free_count += run->fixed[i] == 0 ? 1u : 0u;
    }
    if (HX1P_GATE3) {
        for (uint32_t i = 0; i < run->formula.clauses; ++i) {
            const hx1p_clause_t row = run->formula.rows[i];
            if (row.weight == 0) { continue; }
            bool impossible = true;
            for (uint32_t j = 0; j < row.count; ++j) {
                int32_t literal = run->formula.literals[row.offset + j];
                if (run->fixed[hx1p_var(literal)] != (literal > 0 ? -1 : 1)) {
                    impossible = false;
                    break;
                }
            }
            if (impossible && !hx1p_cost_add(run->fixed_soft_bound, row.weight, &run->fixed_soft_bound)) { return false; }
        }
    }
    const bool want_cpu = run->arm != L'B', want_gpu = run->arm != L'A';
    if (want_cpu && HX1P_GATE3 && !order_partitions(run, slots)) { return false; }
    if (!plan_budget(run, want_cpu, want_gpu, slots)) { return false; }
    if (cpu_enabled(run)) {
        if (!hx1p_soft_index_build(&run->formula, &run->arena, &run->soft)) { return false; }
        for (unsigned int i = 0; i < run->cpu_workers; ++i) {
            cpu_worker_t *cpu = &run->cpu[i];
            cpu->pilot = run;
            cpu->index = i;
            cpu->assignment = hx1p_arena_alloc(&run->arena, slots, 1, 64);
            if (HX1P_GATE3) { cpu->prefix = hx1p_arena_alloc(&run->arena, slots, 1, 64); }
            if (cpu->assignment == NULL || (HX1P_GATE3 && cpu->prefix == NULL) ||
                !hx1p_arena_slice(&run->arena, run->worker_bytes, &cpu->arena)) {
                return false;
            }
        }
    }
    return (!gpu_enabled(run) || hx1p_arena_slice(&run->arena, run->gpu_slice_bytes, &run->gpu_arena)) &&
           (run->arm != L'D' || hx1p_arena_slice(&run->arena, HTP_SLICE, &run->htp_arena));
}

static bool launch(pilot_t *run)
{
    run->start = CreateEventW(NULL, TRUE, FALSE, NULL);
    run->ready = CreateSemaphoreW(NULL, 0, 8, NULL);
    run->progress = CreateEventW(NULL, TRUE, FALSE, NULL);
    run->candidate_ready = CreateEventW(NULL, FALSE, FALSE, NULL);
    if (HX1P_GATE3) { run->study_closed = CreateEventW(NULL, TRUE, FALSE, NULL); }
    bool valid = run->start != NULL && run->ready != NULL && run->progress != NULL && run->candidate_ready != NULL;
    valid = valid && (!HX1P_GATE3 || run->study_closed != NULL);
    HANDLE threads[7];
    DWORD count = 0;
#define START(fn, arg) \
    if (valid) { \
        HANDLE thread = CreateThread(NULL, 0, (fn), (arg), 0, NULL); \
        if (thread == NULL) { valid = false; } else { threads[count++] = thread; } \
    }
    START(run_verifier, run);
    if (gpu_enabled(run)) {
        START(run_gpu, run);
    }
    if (run->arm == L'D') {
        START(run_htp, run);
    }
    if (cpu_enabled(run)) {
        for (unsigned int i = 0; i < run->cpu_workers; ++i) {
            START(run_cpu, &run->cpu[i]);
        }
    }
#undef START
    for (DWORD i = 0; i < count && valid; ++i) {
        valid = WaitForSingleObject(run->ready, 3000) == WAIT_OBJECT_0;
    }
    run->producers = count > 0 ? (LONG)count - 1 : 0;
    if (!valid) {
        InterlockedExchange(&run->failure, 1);
        SetEvent(run->progress);
        SetEvent(run->start);
    } else if (cpu_enabled(run)) {
        SetEvent(run->progress);
    } else {
        run->origin = qpc();
        run->deadline = run->origin + (run->frequency * run->budget_ms) / 1000;
        if (run->notify_start != NULL) { SetEvent(run->notify_start); }
        SetEvent(run->start);
    }
    if (HX1P_GATE3 && valid) {
        WaitForSingleObject(run->start, INFINITE);
        for (int64_t remaining = run->deadline - qpc(); remaining > 0; remaining = run->deadline - qpc()) {
            DWORD sleep_ms = (DWORD)((remaining * 1000 + run->frequency - 1) / run->frequency);
            if (WaitForSingleObject(run->study_closed, sleep_ms) != WAIT_TIMEOUT) { break; }
        }
        if (run->notify_end != NULL) { SetEvent(run->notify_end); }
    }
    if (count > 0) {
        /* A native device may need to finish an in-flight dispatch after the credit cutoff. */
        WaitForMultipleObjects(count, threads, TRUE, INFINITE);
        for (DWORD i = 0; i < count; ++i) {
            CloseHandle(threads[i]);
        }
    }
    run->ended = qpc();
    if (run->start != NULL) { CloseHandle(run->start); }
    if (run->ready != NULL) { CloseHandle(run->ready); }
    if (run->progress != NULL) { CloseHandle(run->progress); }
    if (run->candidate_ready != NULL) { CloseHandle(run->candidate_ready); }
    if (run->study_closed != NULL) { CloseHandle(run->study_closed); }
    return valid && run->failure == 0;
}

static const char *jbool(bool value) { return value ? "true" : "false"; }

static void jstring(const char *text)
{
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)text; *p != 0; ++p) {
        if (*p == '\\' || *p == '"') { putchar('\\'); }
        if (*p >= 32 && *p <= 126) { putchar(*p); }
        else { printf("\\u%04x", (unsigned int)*p); }
    }
    putchar('"');
}

static void write_validation(validation_t record)
{
    char cost[40];
    hx1p_cost_format(record.cost, cost);
    printf("{\"source\":\"%s\",\"qpc\":%" PRId64 ",\"cost\":\"%s\",\"log\":\"witness-%04u.log\","
           "\"verification_log\":\"verify-%04u.log\",\"replay_exit\":0,\"credited\":%s}",
           record.source == 0 ? "cpu" : "adreno", record.qpc, cost, record.serial, record.serial, jbool(record.credited));
}

static void witnesses(const pilot_t *run, bool credited_only)
{
    bool comma = false;
    putchar('[');
    for (uint32_t i = 0; i < run->validation_count; ++i) {
        validation_t record = run->validations[i];
        if (credited_only && !record.credited) {
            continue;
        }
        if (comma) { putchar(','); }
        write_validation(record);
        comma = true;
    }
    putchar(']');
}

static bool used_capacity(const pilot_t *run)
{
    bool exhausted = run->validation_capacity || run->gpu_status == HX1P_LIMIT;
    for (unsigned int i = 0; i < run->cpu_workers; ++i) {
        exhausted = exhausted || run->cpu[i].exhausted;
    }
    return exhausted;
}

static void emit_study(const pilot_t *run, bool passed)
{
    const bool closed = run->closure_qpc > 0;
    const char *reason = !passed ? (used_capacity(run) ? "resource_limit" : "error") :
                         (closed ? "proved_optimum" : "deadline");
    const char *kind = run->closure_kind == PROOF_CPU_OPTIMUM ? "cpu_optimum" :
                       (run->closure_kind == PROOF_CPU_PARTITION ? "cpu_partition_optimum" :
                        (run->closure_kind == PROOF_FIXED_SOFT ? "fixed_soft_lower_bound" : "none"));
    printf(",\"outcome\":\"%s\",\"terminal_reason\":\"%s\",\"closure\":{\"closed\":%s,\"kind\":\"%s\","
           "\"qpc\":%" PRId64 ",\"claim_qpc\":%" PRId64 ",\"verified_qpc\":%" PRId64 ",\"cost\":",
           !passed ? "error" : (run->validation_count != 0 ? "verified" : "no_witness"), reason,
           jbool(closed), kind, (int64_t)run->closure_qpc, run->claim_qpc, run->closure_verified_qpc);
    if (closed) {
        char cost[40];
        hx1p_cost_format(run->claim_cost, cost);
        printf("\"%s\",\"source\":\"%s\",\"witness\":\"witness-%04u.log\"", cost,
               run->closure_source == 0 ? "cpu" : "adreno", run->closure_serial);
    } else {
        fputs("null,\"source\":null,\"witness\":null", stdout);
    }
    fputs(",\"worker\":", stdout);
    if (run->closure_kind == PROOF_CPU_OPTIMUM || run->closure_kind == PROOF_CPU_PARTITION) { printf("%u", run->claim_worker); }
    else { fputs("null", stdout); }
    fputs("},\"final_witness\":", stdout);
    const validation_t *final = NULL;
    for (uint32_t i = 0; i < run->validation_count; ++i) {
        if (run->validations[i].credited) { final = &run->validations[i]; }
    }
    if (final != NULL) { write_validation(*final); }
    else { fputs("null", stdout); }

    uint64_t searches = 0, restarts = 0, decisions = 0, conflicts = 0, learned = 0;
    uint64_t resource_stops = 0, guided_resource_stops = 0, splits = 0, closed_leaves = 0;
    unsigned int exhausted = 0, timed_out = 0;
    fputs(",\"cpu\":{\"workers\":[", stdout);
    for (unsigned int i = 0; cpu_enabled(run) && i < run->cpu_workers; ++i) {
        const cpu_worker_t *worker = &run->cpu[i];
        bool timed = worker->finished >= run->deadline && run->deadline != 0 && !closed && !worker->exhausted;
        searches += worker->searches;
        restarts += worker->restarts;
        decisions += worker->decisions;
        conflicts += worker->conflicts;
        learned += worker->learned;
        resource_stops += worker->resource_stops;
        guided_resource_stops += worker->guided_resource_stops;
        splits += worker->partition_splits;
        closed_leaves += worker->partition_closed_leaves;
        exhausted += worker->exhausted ? 1u : 0u;
        timed_out += timed ? 1u : 0u;
        printf("%s{\"index\":%u,\"status\":%d,\"entered_qpc\":%" PRId64 ",\"finished_qpc\":%" PRId64
               ",\"searches\":%" PRIu64 ",\"restarts\":%" PRIu64 ",\"decisions\":%" PRIu64
               ",\"conflicts\":%" PRIu64 ",\"learned\":%" PRIu64 ",\"resource_stops\":%" PRIu64
               ",\"guided_searches\":%" PRIu64 ",\"guided_resource_stops\":%" PRIu64
               ",\"learned_capacity\":%" PRIu32 ",\"partition_splits\":%" PRIu64 ",\"partition_closed_leaves\":%" PRIu64
               ",\"partition_max_depth\":%" PRIu32
               ",\"exhausted\":%s,\"timed_out\":%s,\"arena_high_water_bytes\":%zu}",
               i == 0 ? "" : ",", i, worker->result.status, worker->entered_search, worker->finished,
               worker->searches, worker->restarts, worker->decisions, worker->conflicts, worker->learned,
               worker->resource_stops, worker->guided_searches, worker->guided_resource_stops,
               worker->result.learned_capacity, worker->partition_splits, worker->partition_closed_leaves, worker->partition_max_depth,
               jbool(worker->exhausted), jbool(timed), worker->arena.high_water_bytes);
    }
    printf("],\"searches\":%" PRIu64 ",\"restarts\":%" PRIu64 ",\"decisions\":%" PRIu64
           ",\"conflicts\":%" PRIu64 ",\"learned\":%" PRIu64 ",\"resource_stops\":%" PRIu64
           ",\"guided_resource_stops\":%" PRIu64 ",\"workers_exhausted\":%u,\"workers_timed_out\":%u},"
           "\"partition\":{\"splits\":%" PRIu64 ",\"closed_leaves\":%" PRIu64 "},\"validation_capacity_reached\":%s",
           searches, restarts, decisions, conflicts, learned, resource_stops, guided_resource_stops, exhausted, timed_out,
           splits, closed_leaves, jbool(run->validation_capacity));
}

static void emit(const pilot_t *run, bool passed)
{
    unsigned int gpu_witnesses = 0;
    for (uint32_t i = 0; i < run->validation_count; ++i) {
        gpu_witnesses += run->validations[i].source == 1 ? 1u : 0u;
    }
    const hx1p_adreno_result_t *gpu = &run->gpu;
    const hx1p_htp_stats_t *htp = &run->htp;
    PROCESS_MEMORY_COUNTERS memory = {.cb = sizeof(memory)};
    bool measured = GetProcessMemoryInfo(GetCurrentProcess(), &memory, sizeof(memory)) != 0;
    printf("{\"schema\":\"hhx-edge-x1p.gate%d-run.v1\",\"passed\":%s,\"arm\":\"%c\",\"budget_ms\":%" PRIu32
           ",\"seed\":\"%" PRIu64 "\",\"clock\":{\"frequency\":%" PRId64 ",\"origin\":%" PRId64
           ",\"cpu_start\":%" PRId64 ",\"cpu_search_entered\":%" PRId64 ",\"accelerator_start\":%" PRId64
           ",\"htp_start\":%" PRId64 ",\"verification_start\":%" PRId64 ",\"first_verified\":%" PRId64
           ",\"finished\":%" PRId64 ",\"cpu_affinity_mask\":%u,\"accelerator_affinity_mask\":%u,"
           "\"verifier_affinity_mask\":240,\"cpu_start_waited_for_accelerator\":false,\"cpu_workers\":%u,"
           "\"cpu_l2_bytes\":%lu,\"accelerator_l2_bytes\":%lu",
           HX1P_GATE3 ? 3 : 1, jbool(passed), (int)run->arm, run->budget_ms, run->seed, run->frequency, run->origin,
           cpu_enabled(run) ? run->origin : 0, run->cpu[0].entered_search, run->gpu_start, run->htp_start,
           run->verification_start, run->validation_count != 0 ? run->validations[0].qpc : 0,
           run->ended, cpu_enabled(run) ? 15u : 0u, gpu_enabled(run) ? 240u : 0u,
           cpu_enabled(run) ? run->cpu_workers : 0u, run->cpu_l2_bytes, run->accelerator_l2_bytes);
    if (HX1P_GATE3) {
        int64_t active_end = run->closure_qpc != 0 ? run->closure_qpc : min(run->ended, run->deadline);
        printf(",\"deadline\":%" PRId64 ",\"active_end\":%" PRId64 ",\"active_elapsed_ms\":%.9f,\"teardown_ms\":%.9f",
               run->deadline, active_end, (double)(active_end - run->origin) * 1000.0 / (double)run->frequency,
               active_end != 0 ? (double)(run->ended - active_end) * 1000.0 / (double)run->frequency : 0.0);
    }
    fputs("},", stdout);
    printf("\"pg\":{\"free_variables\":%" PRIu32 ",\"eligible_events\":%" PRIu64 ",\"applied_events\":%" PRIu64
           ",\"variables_applied\":%" PRIu64 ",\"max_selected\":%" PRIu32 ",\"abstentions\":%" PRIu64
           ",\"unverified_applied\":0,\"domain_valid\":true,\"initial_flags\":0,\"flags\":%u,\"pi_reads\":%" PRIu64 ",\"events\":[",
           run->free_count, run->pg_eligible, run->pg_applied, run->pg_vars, run->pg_max, run->pg_abstain,
           run->pg_applied != 0 ? 1u : 0u, run->pi_reads);
    for (uint64_t i = 0; i < run->pg_applied; ++i) {
        const guidance_event_t *event = &run->guidance[i];
        printf("%s{\"witness\":\"witness-%04u.log\",\"verified_qpc\":%" PRId64 ",\"applied_qpc\":%" PRId64 ",\"selected\":[",
               i != 0 ? "," : "", event->serial, event->verified_qpc, event->applied_qpc);
        for (uint32_t j = 0; j < event->count; ++j) {
            guidance_t entry = event->selected[j];
            printf("%s{\"variable\":%" PRIu32 ",\"sign\":%d,\"confidence\":%.17g}",
                   j != 0 ? "," : "", entry.variable, (int)entry.sign, entry.confidence);
        }
        fputs("]}", stdout);
    }
    fputs("]},", stdout);
    printf("\"adreno\":{\"initialized\":%s,\"dispatched\":%s,\"device\":",
           jbool(gpu->setup_finished_qpc != 0), jbool(gpu->dispatches != 0));
    jstring(gpu->device_name);
    printf(",\"stage\":"); jstring(gpu->stage != NULL ? gpu->stage : "inactive");
    printf(",\"opencl_status\":%" PRId32 ",\"buffer_flags\":%" PRIu64 ",\"verified_candidates\":%u,"
           "\"kernel_ns\":%" PRIu64 ",\"reverse_observed\":%" PRIu32 ",\"reverse_reads\":%" PRIu64
           ",\"dispatches\":%" PRIu32 ",\"host_verified\":%" PRIu32 ",\"gpu_buffer_bytes\":%zu,"
           "\"map_write_flag\":%" PRIu64 ",\"map_read_flag\":%" PRIu64
           ",\"finite\":%s,\"ordering_verified\":%s,\"guards_intact\":%s,\"setup_finished\":%" PRIu64
           ",\"first_dispatch\":%" PRIu64 ",\"last_complete\":%" PRIu64,
           gpu->opencl_status, gpu->mem_flags, gpu_witnesses, gpu->kernel_ns, gpu->reverse_used,
           run->reverse_reads, gpu->dispatches, gpu->host_verified, gpu->gpu_buffer_bytes,
           gpu->map_write_flag, gpu->map_read_flag, jbool(gpu->finite), jbool(gpu->ordering_verified),
           jbool(gpu->guard_intact), gpu->setup_finished_qpc, gpu->first_dispatch_qpc, gpu->last_complete_qpc);
    if (HX1P_GATE3) {
        printf(",\"chains_completed\":%" PRIu32 ",\"late_verified\":%" PRIu32 ",\"eval_count\":%" PRIu64
               ",\"deadline_reached\":%s,\"stop_requested\":%s,\"strict_math\":%s,\"fp_contract_off\":%s",
               gpu->chains_completed, gpu->late_verified, gpu->eval_count, jbool(gpu->deadline_reached),
               jbool(gpu->stop_requested), jbool(gpu->strict_math), jbool(gpu->fp_contract_off));
    }
    if (HX1P_GATE3_ADRENO) {
        printf(",\"shard_width\":8,\"shard_steps\":16,\"batches\":%" PRIu32 ",\"completed_batches\":%" PRIu32
               ",\"partial_batches\":%" PRIu32 ",\"validated_shards\":%" PRIu32 ",\"kernel_fences\":%" PRIu32
               ",\"map_writes\":%" PRIu32 ",\"map_reads\":%" PRIu32 ",\"unmap_fences\":%" PRIu32
               ",\"host_dispatch_ns\":%" PRIu64 ",\"max_host_dispatch_ns\":%" PRIu64 ",\"profile\":{"
               "\"valid\":%" PRIu32 ",\"invalid\":%" PRIu32 ",\"unavailable\":%" PRIu32 ",\"valid_kernel_ns\":",
               gpu->batches, gpu->completed_batches, gpu->partial_batches, gpu->validated_shards, gpu->kernel_fences,
               gpu->map_writes, gpu->map_reads, gpu->unmap_fences, gpu->host_dispatch_ns, gpu->max_host_dispatch_ns,
               gpu->profiled_dispatches, gpu->invalid_profiles, gpu->unavailable_profiles);
        if (gpu->profiled_dispatches != 0) { printf("%" PRIu64, gpu->kernel_ns); }
        else { fputs("null", stdout); }
        fputs(",\"first_fault\":", stdout);
        if (gpu->first_profile_fault != NULL) {
            fputs("{\"reason\":", stdout);
            jstring(gpu->first_profile_fault);
            printf(",\"dispatch\":%" PRIu32 ",\"api_status\":%" PRId32 ",\"start_ns\":%" PRIu64
                   ",\"end_ns\":%" PRIu64 ",\"host_dispatch_ns\":%" PRIu64 "}",
                   gpu->first_profile_fault_dispatch, gpu->first_profile_fault_status, gpu->first_profile_fault_start_ns,
                   gpu->first_profile_fault_end_ns, gpu->first_profile_fault_host_ns);
        } else { fputs("null", stdout); }
        putchar('}');
    }
    fputs("},", stdout);
    printf("\"htp\":{\"active\":%s,\"dcvs_voted\":%s,\"dcvs_released\":%s,\"power_mode\":",
           jbool(run->htp_start != 0), jbool(htp->dcvs_vote_applied), jbool(htp->dcvs_vote_released));
    jstring(htp->dcvs_power_mode != NULL ? htp->dcvs_power_mode : "inactive");
    printf(",\"stage\":"); jstring(htp->stage != NULL ? htp->stage : "inactive");
    printf(",\"qnn_status\":%" PRIu64 ",\"executions\":%zu,\"finalizations\":%zu,\"buckets\":%zu,"
           "\"refined\":%zu,\"cache_hits\":%zu,\"fallbacks\":%zu,\"output_fingerprint\":\"%" PRIu64 "\","
           "\"first_finalized_qpc\":%" PRId64 ",\"padded_shape\":[%" PRIu32 ",%" PRIu32 ",%" PRIu32 "]},"
           "\"memory\":{\"arena_bytes\":%zu,\"peak_working_set_bytes\":%zu,\"measured\":%s",
           htp->qnn_status, htp->graph_executions, htp->graph_finalizations, htp->bucket_count,
           htp->refinements, htp->graph_cache_hits, htp->jacobi_fallbacks, htp->output_fingerprint,
           htp->first_finalized_qpc, htp->last_padded_rows, htp->last_padded_inner, htp->last_padded_columns,
           run->arena.committed_bytes + gpu->gpu_buffer_bytes + run->verifier_charge, memory.PeakWorkingSetSize, jbool(measured));
    if (HX1P_GATE3) {
        size_t gpu_charge = gpu->gpu_buffer_bytes == 0 ? 0 : gpu->accounted_bytes - run->gpu_arena.reserved_bytes;
        printf(",\"unified_accounted_bytes\":%zu,\"limit_bytes\":%zu,\"host_reserved_bytes\":%zu,"
               "\"host_committed_bytes\":%zu,"
               "\"adreno_page_charge_bytes\":%zu,\"verifier_charge_bytes\":%zu,\"verifier_high_water_bytes\":%zu",
               run->arena.committed_bytes + gpu_charge + run->verifier_charge, HX1P_ARENA_LIMIT,
               run->arena.reserved_bytes, run->arena.committed_bytes, gpu_charge, run->verifier_charge,
               run->verifier_high_water);
    }
    printf(",\"budget\":{\"revision\":\"r2\",\"note\":");
    jstring(run->plan_note != NULL ? run->plan_note : "unplanned");
    printf(",\"room_bytes\":%zu,\"cpu_workers\":%u,\"worker_bytes\":%zu,\"gpu_stride\":%" PRIu32
           ",\"gpu_host_bytes\":%zu,\"gpu_device_budget_bytes\":%zu,\"soft_clauses\":%" PRIu32 "}",
           run->plan_room, run->cpu_workers, run->worker_bytes, run->gpu_stride, run->gpu_slice_bytes,
           run->gpu_device_budget, run->soft.soft_count);
    fputs("},\"witnesses\":", stdout);
    witnesses(run, true);
    printf(",\"validations\":");
    witnesses(run, false);
    if (HX1P_GATE3) { emit_study(run, passed); }
    puts("}");
}

static bool decimal_u64(const wchar_t *text, uint64_t *value)
{
    *value = 0;
    if (*text == L'\0') { return false; }
    for (; *text != L'\0'; ++text) {
        if (*text < L'0' || *text > L'9') { return false; }
        uint64_t next = (uint64_t)(*text - L'0');
        if (*value > (UINT64_MAX - next) / 10) { return false; }
        *value = *value * 10 + next;
    }
    return true;
}

static HANDLE active_notify(const wchar_t *variable)
{
    wchar_t event_name[260];
    DWORD size = GetEnvironmentVariableW(variable, event_name, (DWORD)(sizeof(event_name) / sizeof(event_name[0])));
    return size != 0 && size < sizeof(event_name) / sizeof(event_name[0]) ?
        OpenEventW(EVENT_MODIFY_STATE, FALSE, event_name) : NULL;
}

int wmain(int argc, wchar_t **argv)
{
    uint64_t budget, seed;
    LARGE_INTEGER frequency;
    if (argc != 9 || wcslen(argv[2]) != 1 || wcschr(L"ABCD", argv[2][0]) == NULL ||
        !decimal_u64(argv[3], &budget) || (HX1P_GATE3 ? (budget < 1000 || budget > 120000) :
            (budget != 1000 && budget != 5000 && budget != 15000)) ||
        !decimal_u64(argv[4], &seed) || !QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0 ||
        !pin_thread(ACCEL_MASK) || !CreateDirectoryW(argv[8], NULL)) {
        fprintf(stderr, "usage: hx1p_gate%d <wcnf> <A|B|C|D> <%s> <seed> <kernel> <htp-dll> <verifier> <new-incident-directory>\n",
                HX1P_GATE3 ? 3 : 1, HX1P_GATE3 ? "budget_ms 1000..120000" : "1000|5000|15000");
        return 2;
    }
    pilot_t run = {.arm = argv[2][0], .frequency = frequency.QuadPart, .budget_ms = (uint32_t)budget,
                   .seed = seed, .input = argv[1], .kernel = argv[5], .qnn = argv[6], .verifier = argv[7],
                   .incident = argv[8], .mailbox = SRWLOCK_INIT};
    if (HX1P_GATE3) {
        run.notify_start = active_notify(L"HX1P_GATE3_ACTIVE_START");
        run.notify_end = active_notify(L"HX1P_GATE3_ACTIVE_END");
    }
    bool ran = allocate(&run) && launch(&run);
    bool early = HX1P_GATE3 && run.closure_qpc != 0;
    bool gpu_ok = !gpu_enabled(&run) || (run.gpu_status == HX1P_OK && run.gpu.dispatches > 0 &&
        run.gpu.mem_flags == 17 && run.gpu.guard_intact && run.gpu.finite && run.gpu.ordering_verified);
    if (early && run.gpu_status == HX1P_OK && run.gpu.stop_requested && run.gpu.dispatches == 0) { gpu_ok = true; }
    bool htp_ok = run.arm != L'D' || (run.htp_closed && run.htp.dcvs_vote_applied && run.htp.dcvs_vote_released &&
        run.htp.graph_finalizations == 1 && run.htp.graph_executions > 1 && run.htp.refinements > 1);
    if (early && !htp_ok) {
        htp_ok = run.htp.refinements < 2 && (!run.htp.dcvs_vote_applied || run.htp.dcvs_vote_released);
    }
    size_t gpu_charge = HX1P_GATE3 && run.gpu.gpu_buffer_bytes != 0 ?
        run.gpu.accounted_bytes - run.gpu_arena.reserved_bytes : run.gpu.gpu_buffer_bytes;
    bool passed = ran && gpu_ok && htp_ok && (HX1P_GATE3 ? !used_capacity(&run) : run.validation_count > 0) &&
                  hx1p_arena_ok(&run.arena) &&
                  run.arena.committed_bytes + gpu_charge + run.verifier_charge <= HX1P_ARENA_LIMIT;
    emit(&run, passed);
    hx1p_arena_destroy(&run.arena);
    if (run.notify_start != NULL) { CloseHandle(run.notify_start); }
    if (run.notify_end != NULL) { CloseHandle(run.notify_end); }
    return passed ? 0 : 1;
}
