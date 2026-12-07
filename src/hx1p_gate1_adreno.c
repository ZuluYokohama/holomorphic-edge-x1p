#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "hx1p_gate1_adreno.h"
#include "hx1p_numeric.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#if defined(_M_ARM64EC)
#error Build the Adreno dispatcher as native Windows ARM64.
#endif

typedef int32_t cl_int;
typedef uint32_t cl_uint;
typedef uint32_t cl_bool;
typedef uint64_t cl_bits;
typedef struct _cl_platform_id *cl_platform_id;
typedef struct _cl_device_id *cl_device_id;
typedef struct _cl_context *cl_context;
typedef struct _cl_command_queue *cl_queue;
typedef struct _cl_mem *cl_mem;
typedef struct _cl_program *cl_program;
typedef struct _cl_kernel *cl_kernel;
typedef struct _cl_event *cl_event;
typedef void (WINAPI *cl_context_notify)(const char *, const void *, size_t, void *);
typedef void (WINAPI *cl_program_notify)(cl_program, void *);

enum {
    CL_SUCCESS = 0, CL_TRUE = 1,
    CL_DEVICE_GPU = 4, CL_DEVICE_NAME = 0x102b, CL_DEVICE_VENDOR = 0x102c,
    CL_DRIVER_VERSION = 0x102d, CL_DEVICE_UNIFIED = 0x1035,
    CL_QUEUE_PROFILE = 2, CL_MEM_FLAGS = 0x1101, CL_MEM_SIZE = 0x1102,
    CL_MEM_READ_WRITE = 1, CL_MEM_ALLOC_HOST_PTR = 16,
    CL_MAP_READ = 1, CL_MAP_WRITE = 2, CL_BUILD_OPTIONS = 0x1182, CL_BUILD_LOG = 0x1183,
    CL_PROFILE_START = 0x1282, CL_PROFILE_END = 0x1283, CL_EVENT_EXECUTION_STATUS = 0x11d3,
    GUARD_WORDS = 16, OUTPUT_PLANES = 13, SEGMENTED_PLANES = 15,
    MAX_CHAINS = 512, SOURCE_LIMIT = 64 * 1024
};

static const char opencl_build_options[] = "-cl-std=CL1.2";

_Static_assert(sizeof(float) == sizeof(uint32_t), "OpenCL FP32 words must fit native uint32_t");

typedef struct {
    cl_int (WINAPI *platforms)(cl_uint, cl_platform_id *, cl_uint *);
    cl_int (WINAPI *devices)(cl_platform_id, cl_bits, cl_uint, cl_device_id *, cl_uint *);
    cl_int (WINAPI *device_info)(cl_device_id, cl_uint, size_t, void *, size_t *);
    cl_context (WINAPI *context_new)(const intptr_t *, cl_uint, const cl_device_id *,
                                     cl_context_notify, void *, cl_int *);
    cl_int (WINAPI *context_free)(cl_context);
    cl_queue (WINAPI *queue_new)(cl_context, cl_device_id, cl_bits, cl_int *);
    cl_int (WINAPI *queue_free)(cl_queue);
    cl_mem (WINAPI *buffer_new)(cl_context, cl_bits, size_t, void *, cl_int *);
    cl_int (WINAPI *buffer_info)(cl_mem, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *buffer_free)(cl_mem);
    void *(WINAPI *map)(cl_queue, cl_mem, cl_bool, cl_bits, size_t, size_t,
                        cl_uint, const cl_event *, cl_event *, cl_int *);
    cl_int (WINAPI *unmap)(cl_queue, cl_mem, void *, cl_uint, const cl_event *, cl_event *);
    cl_program (WINAPI *program_new)(cl_context, cl_uint, const char **, const size_t *, cl_int *);
    cl_int (WINAPI *program_build)(cl_program, cl_uint, const cl_device_id *, const char *,
                                   cl_program_notify, void *);
    cl_int (WINAPI *program_build_info)(cl_program, cl_device_id, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *program_free)(cl_program);
    cl_kernel (WINAPI *kernel_new)(cl_program, const char *, cl_int *);
    cl_int (WINAPI *arg)(cl_kernel, cl_uint, size_t, const void *);
    cl_int (WINAPI *enqueue)(cl_queue, cl_kernel, cl_uint, const size_t *, const size_t *,
                             const size_t *, cl_uint, const cl_event *, cl_event *);
    cl_int (WINAPI *kernel_free)(cl_kernel);
    cl_int (WINAPI *finish)(cl_queue);
    cl_int (WINAPI *wait)(cl_uint, const cl_event *);
    cl_int (WINAPI *event_info)(cl_event, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *profile)(cl_event, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *event_free)(cl_event);
} cl_api_t;

typedef struct {
    HMODULE module;
    cl_api_t api;
    cl_context context;
    cl_queue queue;
    cl_program program;
    cl_kernel kernel;
    cl_mem formula;
    cl_mem slice[2];
} device_t;

typedef struct {
    const hx1p_wcnf_t *formula;
    int8_t *fixed;
    uint32_t *active_var;
    uint32_t variables, rows, hard, literals, max_degree;
    uint64_t max_weight;
    hx1p_u128_t base_cost;
} active_t;

typedef struct {
    int8_t *candidate;
    int8_t *reverse;
    int32_t *polarity_total;
    float *winner_phase;
    float *winner_diagonal;
    float *median_scratch;
    double *confidence;
    hx1p_chain_winner_t winner;
    hx1p_chain_winner_t reverse_best;
} selection_t;

static uint64_t qpc_now(void)
{
    LARGE_INTEGER value;
    QueryPerformanceCounter(&value);
    return (uint64_t)value.QuadPart;
}

static bool load_api_field(HMODULE module, const char *name, void *target, size_t bytes)
{
    const FARPROC address = GetProcAddress(module, name);
    if (!address || bytes != sizeof(address)) {
        return false;
    }
    memcpy(target, &address, bytes);
    return true;
}

static bool load_api(device_t *gpu)
{
    gpu->module = LoadLibraryExW(L"OpenCL.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!gpu->module) {
        return false;
    }
#define LOAD(field, symbol) load_api_field(gpu->module, symbol, &gpu->api.field, sizeof(gpu->api.field))
    return LOAD(platforms, "clGetPlatformIDs") && LOAD(devices, "clGetDeviceIDs") &&
        LOAD(device_info, "clGetDeviceInfo") && LOAD(context_new, "clCreateContext") &&
        LOAD(context_free, "clReleaseContext") && LOAD(queue_new, "clCreateCommandQueue") &&
        LOAD(queue_free, "clReleaseCommandQueue") && LOAD(buffer_new, "clCreateBuffer") &&
        LOAD(buffer_info, "clGetMemObjectInfo") && LOAD(buffer_free, "clReleaseMemObject") &&
        LOAD(map, "clEnqueueMapBuffer") && LOAD(unmap, "clEnqueueUnmapMemObject") &&
        LOAD(program_new, "clCreateProgramWithSource") && LOAD(program_build, "clBuildProgram") &&
        LOAD(program_build_info, "clGetProgramBuildInfo") && LOAD(program_free, "clReleaseProgram") &&
        LOAD(kernel_new, "clCreateKernel") && LOAD(arg, "clSetKernelArg") &&
        LOAD(enqueue, "clEnqueueNDRangeKernel") && LOAD(kernel_free, "clReleaseKernel") &&
        LOAD(finish, "clFinish") && LOAD(wait, "clWaitForEvents") &&
        LOAD(event_info, "clGetEventInfo") &&
        LOAD(profile, "clGetEventProfilingInfo") && LOAD(event_free, "clReleaseEvent");
#undef LOAD
}

static void release_device(device_t *gpu)
{
    if (gpu->kernel) (void)gpu->api.kernel_free(gpu->kernel);
    if (gpu->program) (void)gpu->api.program_free(gpu->program);
    if (gpu->formula) (void)gpu->api.buffer_free(gpu->formula);
    for (size_t i = 0; i < _countof(gpu->slice); ++i) {
        if (gpu->slice[i]) (void)gpu->api.buffer_free(gpu->slice[i]);
    }
    if (gpu->queue) (void)gpu->api.queue_free(gpu->queue);
    if (gpu->context) (void)gpu->api.context_free(gpu->context);
    if (gpu->module) (void)FreeLibrary(gpu->module);
}

static cl_device_id select_adreno(const cl_api_t *api, hx1p_adreno_result_t *report)
{
    cl_platform_id platforms[16];
    cl_uint platform_count = 0;
    report->opencl_status = api->platforms((cl_uint)_countof(platforms), platforms, &platform_count);
    if (report->opencl_status != CL_SUCCESS || platform_count > _countof(platforms)) {
        return NULL;
    }
    for (cl_uint i = 0; i < platform_count; ++i) {
        cl_device_id devices[16];
        cl_uint count = 0;
        if (api->devices(platforms[i], CL_DEVICE_GPU, (cl_uint)_countof(devices), devices, &count) !=
            CL_SUCCESS || count > _countof(devices)) {
            continue;
        }
        for (cl_uint j = 0; j < count; ++j) {
            const cl_device_id device = devices[j];
            char vendor[128] = {0};
            if (api->device_info(device, CL_DEVICE_NAME, sizeof(report->device_name),
                                 report->device_name, NULL) != CL_SUCCESS ||
                api->device_info(device, CL_DEVICE_VENDOR, sizeof(vendor), vendor, NULL) != CL_SUCCESS) {
                continue;
            }
            report->device_name[sizeof(report->device_name) - 1] = '\0';
            vendor[sizeof(vendor) - 1] = '\0';
            if (_stricmp(vendor, "QUALCOMM") != 0 || strstr(report->device_name, "Adreno") == NULL ||
                strstr(report->device_name, "X1-45") == NULL) {
                continue;
            }
            cl_bool unified = 0;
            report->opencl_status = api->device_info(device, CL_DEVICE_UNIFIED, sizeof(unified), &unified, NULL);
            if (report->opencl_status != CL_SUCCESS || unified != CL_TRUE) {
                return NULL;
            }
            report->unified_memory = true;
            report->opencl_status = api->device_info(device, CL_DRIVER_VERSION, sizeof(report->driver),
                                                     report->driver, NULL);
            report->driver[sizeof(report->driver) - 1] = '\0';
            return report->opencl_status == CL_SUCCESS ? device : NULL;
        }
    }
    return NULL;
}

/* UINT32_MAX distinguishes a row satisfied by hard unit propagation. */
static uint32_t free_degree(const active_t *active, hx1p_clause_t row)
{
    uint32_t degree = 0;
    for (uint32_t i = 0; i < row.count; ++i) {
        const int value = hx1p_value(active->formula->literals[row.offset + i], active->fixed);
        if (value > 0) {
            return UINT32_MAX;
        }
        degree += value == 0 ? 1u : 0u;
    }
    return degree;
}

static bool count_active(active_t *active)
{
    for (uint32_t i = 1; i <= active->formula->variables; ++i) {
        if (active->fixed[i] == 0) {
            active->active_var[i] = ++active->variables;
        }
    }
    for (uint32_t i = 0; i < active->formula->clauses; ++i) {
        const hx1p_clause_t row = active->formula->rows[i];
        const uint32_t degree = free_degree(active, row);
        if (degree == UINT32_MAX) {
            continue;
        }
        if (degree == 0) {
            if (row.weight == 0 || !hx1p_cost_add(active->base_cost, row.weight, &active->base_cost)) {
                return false;
            }
            continue;
        }
        ++active->rows;
        active->literals += degree;
        if (degree > active->max_degree) active->max_degree = degree;
        if (row.weight == 0) {
            ++active->hard;
        } else if (row.weight > active->max_weight) {
            active->max_weight = row.weight;
        }
    }
    return true;
}

static void pack_formula(const active_t *active, uint32_t *words)
{
    uint32_t *offsets = words;
    int32_t *literals = (int32_t *)(offsets + active->rows + 1u);
    uint32_t *lo = (uint32_t *)(literals + active->literals);
    uint32_t *hi = lo + active->rows - active->hard;
    float *norm = (float *)(hi + active->rows - active->hard);
    uint32_t dst_row = 0, dst_literal = 0;
    for (unsigned pass = 0; pass < 2; ++pass) {
        for (uint32_t i = 0; i < active->formula->clauses; ++i) {
            const hx1p_clause_t row = active->formula->rows[i];
            if ((row.weight != 0) != (pass != 0)) {
                continue;
            }
            const uint32_t degree = free_degree(active, row);
            if (degree == 0 || degree == UINT32_MAX) {
                continue;
            }
            offsets[dst_row] = dst_literal;
            for (uint32_t j = 0; j < row.count; ++j) {
                const int32_t literal = active->formula->literals[row.offset + j];
                const int32_t variable = (int32_t)active->active_var[hx1p_var(literal)];
                if (variable != 0) {
                    literals[dst_literal++] = literal > 0 ? variable : -variable;
                }
            }
            if (row.weight != 0) {
                const uint32_t soft = dst_row - active->hard;
                lo[soft] = (uint32_t)row.weight;
                hi[soft] = (uint32_t)(row.weight >> 32);
                norm[soft] = (float)((double)row.weight / (double)active->max_weight);
            }
            ++dst_row;
        }
    }
    offsets[dst_row] = dst_literal;
}

static bool unmap_complete(device_t *gpu, cl_mem buffer, void *mapping, hx1p_adreno_result_t *report)
{
    report->opencl_status = gpu->api.unmap(gpu->queue, buffer, mapping, 0, NULL, NULL);
    if (report->opencl_status == CL_SUCCESS) {
        report->opencl_status = gpu->api.finish(gpu->queue);
    }
    if (report->opencl_status != CL_SUCCESS) {
        return false;
    }
    ++report->unmap_fences;
    return true;
}

static uint32_t *map_buffer(device_t *gpu, cl_mem buffer, size_t bytes, cl_bits flags,
                            hx1p_adreno_result_t *report)
{
    uint32_t *result = gpu->api.map(gpu->queue, buffer, CL_TRUE, flags, 0, bytes,
                                   0, NULL, NULL, &report->opencl_status);
    if (!result || report->opencl_status != CL_SUCCESS) {
        return NULL;
    }
    if (flags == CL_MAP_READ) {
        ++report->map_reads;
    } else {
        ++report->map_writes;
    }
    return result;
}

static cl_mem create_buffer(device_t *gpu, size_t bytes, hx1p_adreno_result_t *report)
{
    const cl_bits wanted_flags = CL_MEM_READ_WRITE | CL_MEM_ALLOC_HOST_PTR;
    const cl_mem buffer = gpu->api.buffer_new(gpu->context, wanted_flags, bytes, NULL, &report->opencl_status);
    if (!buffer || report->opencl_status != CL_SUCCESS) {
        return NULL;
    }
    cl_bits flags = 0;
    size_t reported_size = 0;
    report->opencl_status = gpu->api.buffer_info(buffer, CL_MEM_FLAGS, sizeof(flags), &flags, NULL);
    if (report->opencl_status == CL_SUCCESS) {
        report->opencl_status = gpu->api.buffer_info(buffer, CL_MEM_SIZE, sizeof(reported_size), &reported_size, NULL);
    }
    if (report->opencl_status != CL_SUCCESS || flags != wanted_flags || reported_size != bytes) {
        (void)gpu->api.buffer_free(buffer);
        return NULL;
    }
    report->mem_flags = flags;
    report->gpu_buffer_bytes += reported_size;
    return buffer;
}

static bool prepare_device(device_t *gpu, const char *source, size_t source_bytes, hx1p_adreno_result_t *report)
{
    report->stage = "load_opencl_system32";
    if (!load_api(gpu)) {
        return false;
    }
    report->stage = "select_qualcomm_adreno_x1_45";
    const cl_device_id device = select_adreno(&gpu->api, report);
    if (!device) {
        return false;
    }
    report->stage = "create_adreno_context";
    gpu->context = gpu->api.context_new(NULL, 1, &device, NULL, NULL, &report->opencl_status);
    if (!gpu->context || report->opencl_status != CL_SUCCESS) {
        return false;
    }
    report->stage = "create_profiled_queue";
    gpu->queue = gpu->api.queue_new(gpu->context, device, CL_QUEUE_PROFILE, &report->opencl_status);
    if (!gpu->queue || report->opencl_status != CL_SUCCESS) {
        return false;
    }
    report->stage = "create_swarm_program";
    gpu->program = gpu->api.program_new(gpu->context, 1, &source, &source_bytes, &report->opencl_status);
    if (!gpu->program || report->opencl_status != CL_SUCCESS) {
        return false;
    }
    report->stage = "build_swarm_program";
    report->opencl_status = gpu->api.program_build(gpu->program, 1, &device, opencl_build_options, NULL, NULL);
    if (report->opencl_status != CL_SUCCESS) {
        char log[4096] = {0};
        if (gpu->api.program_build_info(gpu->program, device, CL_BUILD_LOG, sizeof(log), log, NULL) == CL_SUCCESS) {
            log[sizeof(log) - 1] = '\0';
            fprintf(stderr, "Adreno kernel compilation: %s\n", log);
        }
        return false;
    }
    report->stage = "verify_strict_opencl_options";
    size_t options_bytes = 0;
    report->opencl_status = gpu->api.program_build_info(
        gpu->program, device, CL_BUILD_OPTIONS, sizeof(report->observed_build_options),
        report->observed_build_options, &options_bytes);
    if (report->opencl_status != CL_SUCCESS || options_bytes != sizeof(opencl_build_options) ||
        memcmp(report->observed_build_options, opencl_build_options, sizeof(opencl_build_options)) != 0) {
        return false;
    }
    report->strict_math = report->fp_contract_off;
    if (!report->strict_math) {
        return false;
    }
    report->stage = "create_swarm_kernel";
    gpu->kernel = gpu->api.kernel_new(gpu->program, "hx1p_adreno_swarm_soa", &report->opencl_status);
    return gpu->kernel && report->opencl_status == CL_SUCCESS;
}

static uint32_t guard_word(size_t index)
{
    return UINT32_C(0xc0dec0ff) ^ (uint32_t)index;
}

static void poll_reverse(const active_t *active, const hx1p_adreno_options_t *options,
                         selection_t *selection, hx1p_adreno_result_t *report)
{
    hx1p_u128_t declared, actual;
    if (!options->reverse || !options->reverse(options->context, selection->candidate, &declared)) {
        return;
    }
    ++report->reverse_received;
    if (hx1p_exact_witness(active->formula, selection->candidate, &actual) &&
        hx1p_cost_cmp(actual, declared) == 0 &&
        hx1p_chain_consider(&selection->reverse_best, actual, 0)) {
        memcpy(selection->reverse, selection->candidate, (size_t)active->formula->variables + 1u);
        ++report->reverse_accepted;
    }
}

static bool fill_slice(device_t *gpu, cl_mem buffer, const active_t *active, size_t words,
                       const selection_t *selection, hx1p_adreno_result_t *report)
{
    uint32_t *data = map_buffer(gpu, buffer, words * sizeof(uint32_t), CL_MAP_WRITE, report);
    if (!data) {
        return false;
    }
    memset(data, 0, words * sizeof(uint32_t));
    for (size_t i = 0; i < GUARD_WORDS; ++i) {
        data[i] = guard_word(i);
        data[words - GUARD_WORDS + i] = guard_word(words - GUARD_WORDS + i);
    }
    if (selection->reverse_best.found) {
        int32_t *reverse = (int32_t *)(data + GUARD_WORDS);
        /* The kernel limits reverse reseeding to a quarter of the chains.
           The ten-percent cap applies to CPU partial guidance. */
        for (uint32_t i = 1; i <= active->formula->variables; ++i) {
            if (active->active_var[i] != 0) {
                reverse[active->active_var[i] - 1u] = selection->reverse[i];
            }
        }
    }
    return unmap_complete(gpu, buffer, data, report);
}

static bool dispatch_profile(hx1p_adreno_result_t *report, cl_int status, size_t start_bytes, size_t end_bytes,
                             uint64_t start, uint64_t end, uint64_t host_ns, bool segmented)
{
    const uint64_t span = end > start ? end - start : 0;
    const uint64_t tolerance = host_ns / 10u > 1000000u ? host_ns / 10u : 1000000u;
    const char *fault = NULL;
    if (status != CL_SUCCESS) {
        fault = "profiling_api_error";
    } else if (segmented && (start_bytes != sizeof(start) || end_bytes != sizeof(end))) {
        fault = "profiling_payload_size";
    } else if (span == 0 || (segmented && start == 0)) {
        fault = "nonmonotone_or_zero_device_timestamp";
    } else if (segmented && span > host_ns && span - host_ns > tolerance) {
        fault = "device_duration_exceeds_host_dispatch";
    } else if (report->kernel_ns > UINT64_MAX - span) {
        fault = "device_duration_sum_overflow";
    }
    if (fault != NULL) {
        if (status == CL_SUCCESS) { ++report->invalid_profiles; }
        else { ++report->unavailable_profiles; }
        if (report->first_profile_fault == NULL) {
            report->first_profile_fault = fault;
            report->first_profile_fault_status = status;
            report->first_profile_fault_dispatch = report->dispatches;
            report->first_profile_fault_start_ns = start;
            report->first_profile_fault_end_ns = end;
            report->first_profile_fault_host_ns = host_ns;
        }
        if (!segmented) { report->opencl_status = status; }
        return segmented; /* A bad clock sample still requires a successful fence and map readback. */
    }
    ++report->profiled_dispatches;
    report->kernel_ns += span;
    return true;
}

static bool execute_slice(device_t *gpu, cl_mem slice, const active_t *active,
                          const hx1p_adreno_options_t *options, uint32_t offset, uint32_t count,
                          uint32_t previous_steps, uint32_t target_steps, uint64_t frequency,
                          hx1p_adreno_result_t *report)
{
    cl_uint index = 0;
#define ARG(value) ((report->opencl_status = gpu->api.arg(gpu->kernel, index++, sizeof(value), &(value))) == CL_SUCCESS)
    if (!ARG(gpu->formula) || !ARG(slice) || !ARG(options->seed) || !ARG(offset) || !ARG(count) ||
        !ARG(options->batch_stride) || !ARG(options->max_steps) || !ARG(active->variables) ||
        !ARG(active->hard) || !ARG(active->rows) || !ARG(active->literals) ||
        !ARG(active->max_degree) || !ARG(active->base_cost.lo) || !ARG(active->base_cost.hi)) {
        return false;
    }
    const bool segmented = options->shard_steps != 0;
    if (segmented && (!ARG(previous_steps) || !ARG(target_steps))) { return false; }
#undef ARG
    const size_t work_items = options->batch_stride;
    cl_event event = NULL;
    const uint64_t submitted = qpc_now();
    if (report->first_dispatch_qpc == 0) {
        report->first_dispatch_qpc = submitted;
    }
    report->opencl_status = gpu->api.enqueue(gpu->queue, gpu->kernel, 1, NULL, &work_items, NULL,
                                             0, NULL, &event);
    if (report->opencl_status != CL_SUCCESS || !event) {
        return false;
    }
    ++report->dispatches;
    report->opencl_status = gpu->api.wait(1, &event);
    if (report->opencl_status != CL_SUCCESS) {
        (void)gpu->api.event_free(event);
        return false;
    }
    report->last_complete_qpc = qpc_now();
    if (segmented) {
        cl_int execution = -1;
        size_t bytes = 0;
        report->opencl_status = gpu->api.event_info(event, CL_EVENT_EXECUTION_STATUS,
                                                  sizeof(execution), &execution, &bytes);
        if (report->opencl_status != CL_SUCCESS || execution != CL_SUCCESS || bytes != sizeof(execution)) {
            report->stage = "verify_adreno_event_completion";
            (void)gpu->api.event_free(event);
            return false;
        }
    }
    ++report->kernel_fences;
    uint64_t start = 0, end = 0;
    size_t start_bytes = 0, end_bytes = 0;
    cl_int profile_status = gpu->api.profile(event, CL_PROFILE_START, sizeof(start), &start,
                                            segmented ? &start_bytes : NULL);
    if (profile_status == CL_SUCCESS) {
        profile_status = gpu->api.profile(event, CL_PROFILE_END, sizeof(end), &end, segmented ? &end_bytes : NULL);
    }
    (void)gpu->api.event_free(event);
    uint64_t host_ns = 0;
    if (segmented) {
        const uint64_t unit = UINT64_C(1000000000);
        if (report->last_complete_qpc < submitted) { return false; }
        const uint64_t ticks = report->last_complete_qpc - submitted;
        if (ticks > UINT64_MAX / unit) { return false; }
        host_ns = ticks * unit / frequency;
        if (report->host_dispatch_ns > UINT64_MAX - host_ns) { return false; }
        report->host_dispatch_ns += host_ns;
        if (host_ns > report->max_host_dispatch_ns) { report->max_host_dispatch_ns = host_ns; }
        if (host_ns >= unit) {
            report->stage = "adreno_shard_host_window_limit";
            return false;
        }
    }
    return dispatch_profile(report, profile_status, start_bytes, end_bytes, start, end, host_ns, segmented);
}

static uint64_t get_u64(const uint32_t *words, size_t stride, size_t lane)
{
    return (uint64_t)words[lane] | ((uint64_t)words[stride + lane] << 32);
}

static int compare_float(const void *left, const void *right)
{
    const float a = *(const float *)left, b = *(const float *)right;
    return (a > b) - (a < b);
}

static void calculate_confidence(const active_t *active, selection_t *selection,
                                 const int8_t *answer, uint32_t eligible)
{
    memcpy(selection->median_scratch, selection->winner_diagonal, (size_t)active->variables * sizeof(float));
    qsort(selection->median_scratch, active->variables, sizeof(float), compare_float);
    const size_t middle = active->variables / 2u;
    const double median = (active->variables & 1u) != 0 ? selection->median_scratch[middle] :
        ((double)selection->median_scratch[middle - 1u] + selection->median_scratch[middle]) / 2.0;
    selection->confidence[0] = 0.0;
    for (uint32_t i = 1; i <= active->formula->variables; ++i) {
        selection->confidence[i] = 0.0;
        if (active->active_var[i] != 0) {
            const size_t variable = (size_t)active->active_var[i] - 1u;
            const double consensus = 0.5 + ((double)answer[i] * selection->polarity_total[variable]) /
                                           (2.0 * (double)eligible);
            const double stiffness = fmin(1.0, (double)selection->winner_diagonal[variable] / median);
            selection->confidence[i] = cbrt((double)selection->winner_phase[variable] * consensus * stiffness);
        }
    }
}

static bool collect_chain(const active_t *active, const int32_t *sign, const float *phase,
                          const float *diagonal, size_t stride, uint32_t lane, uint64_t chain,
                          hx1p_u128_t expected_cost, uint64_t deadline_qpc,
                          selection_t *selection, int8_t *answer,
                          hx1p_adreno_result_t *report)
{
    selection->candidate[0] = 0;
    for (uint32_t i = 1; i <= active->formula->variables; ++i) {
        selection->candidate[i] = active->fixed[i];
        const uint32_t variable = active->active_var[i];
        if (variable != 0) {
            const size_t cell = (size_t)(variable - 1u) * stride + lane;
            if ((sign[cell] != 1 && sign[cell] != -1) || !isfinite(phase[cell]) ||
                phase[cell] < 0.0f || phase[cell] > 1.0f ||
                !isfinite(diagonal[cell]) || diagonal[cell] <= 0.0f) {
                report->finite = false;
                return false;
            }
            selection->candidate[i] = (int8_t)sign[cell];
        }
    }
    hx1p_u128_t actual;
    if (!hx1p_exact_witness(active->formula, selection->candidate, &actual) ||
        hx1p_cost_cmp(actual, expected_cost) != 0) {
        return false;
    }
    const uint64_t verified_qpc = qpc_now();
    if (deadline_qpc != 0 && verified_qpc >= deadline_qpc) {
        ++report->late_verified;
        report->deadline_reached = true;
        return true;
    }
    ++report->host_verified;
    for (uint32_t v = 0; v < active->variables; ++v) {
        selection->polarity_total[v] += sign[(size_t)v * stride + lane];
    }
    if (hx1p_chain_consider(&selection->winner, actual, chain)) {
        memcpy(answer, selection->candidate, (size_t)active->formula->variables + 1u);
        for (uint32_t v = 0; v < active->variables; ++v) {
            selection->winner_phase[v] = phase[(size_t)v * stride + lane];
            selection->winner_diagonal[v] = diagonal[(size_t)v * stride + lane];
        }
        if (report->first_verified_qpc == 0) report->first_verified_qpc = verified_qpc;
        report->winning_verified_qpc = verified_qpc;
    }
    return true;
}

static float from_fp32_bits(uint32_t bits)
{
    float value;
    memcpy(&value, &bits, sizeof(value));
    return value;
}

static bool record_milestones(const hx1p_adreno_chain_trace_t *trace, bool credit,
                              hx1p_adreno_result_t *report)
{
    const bool visited_32 = trace->steps >= 32u;
    const bool visited_40 = trace->steps >= 40u;
    const bool visited_48 = trace->steps >= 48u;
    const float residual_32 = from_fp32_bits(trace->residual_32_bits);
    const float residual_40 = from_fp32_bits(trace->residual_40_bits);
    const float residual_48 = from_fp32_bits(trace->residual_48_bits);
    if (!isfinite(residual_32) || residual_32 < 0.0f ||
        !isfinite(residual_40) || residual_40 < 0.0f ||
        !isfinite(residual_48) || residual_48 < 0.0f) {
        report->finite = false;
        return false;
    }
    if ((!visited_32 && trace->residual_32_bits != 0) ||
        (!visited_40 && trace->residual_40_bits != 0) ||
        (!visited_48 && trace->residual_48_bits != 0)) {
        return false;
    }
    const bool strike_40 = visited_40 && residual_40 > 1e-4f && residual_40 > 0.95f * residual_32;
    const bool strike_48 = visited_48 && strike_40 && residual_48 > 1e-4f && residual_48 > 0.95f * residual_40;
    const uint32_t expected = (visited_32 ? HX1P_ADRENO_BASELINE_32 : 0u) |
        (visited_40 ? HX1P_ADRENO_CHECK_40 : 0u) | (visited_48 ? HX1P_ADRENO_CHECK_48 : 0u) |
        (strike_40 ? HX1P_ADRENO_STRIKE_40 : 0u) | (strike_48 ? HX1P_ADRENO_STRIKE_48 : 0u);
    if (trace->milestones != expected || strike_48 != ((trace->flags & HX1P_ADRENO_STAGNATED_48) != 0)) {
        return false;
    }
    if (!credit) { return true; }
    report->baseline_at_32 += visited_32 ? 1u : 0u;
    report->checked_at_40 += visited_40 ? 1u : 0u;
    report->checked_at_48 += visited_48 ? 1u : 0u;
    report->strikes_at_40 += strike_40 ? 1u : 0u;
    report->strikes_at_48 += strike_48 ? 1u : 0u;
    return true;
}

static bool vacant_candidate(const active_t *active, const int32_t *sign, const float *phase,
                             const float *diagonal, size_t stride, uint32_t lane)
{
    for (uint32_t v = 0; v < active->variables; ++v) {
        const size_t cell = (size_t)v * stride + lane;
        if (sign[cell] != 0 || phase[cell] != 0.0f || diagonal[cell] != 0.0f) {
            return false;
        }
    }
    return true;
}

static bool collect_slice(device_t *gpu, cl_mem buffer, const active_t *active,
                          const hx1p_adreno_options_t *options, uint32_t offset, uint32_t count,
                          uint32_t target_steps, size_t words, selection_t *selection, int8_t *answer,
                          hx1p_adreno_result_t *report)
{
    const uint32_t *data = map_buffer(gpu, buffer, words * sizeof(uint32_t), CL_MAP_READ, report);
    if (!data) {
        return false;
    }
    const size_t stride = options->batch_stride;
    const size_t variable_cells = (size_t)active->variables * stride;
    const uint32_t *first_plane = data + GUARD_WORDS + active->variables;
    const int32_t *sign = (const int32_t *)(first_plane + 5u * variable_cells);
    const float *phase = (const float *)(sign + variable_cells);
    const float *diagonal = phase + variable_cells;
    const uint32_t *out = (const uint32_t *)(diagonal + variable_cells +
        2u * ((size_t)active->hard + active->max_degree) * stride);
    const bool segmented = options->shard_steps != 0;
    const bool credit = target_steps == options->max_steps;
    bool valid = true;
    for (size_t i = 0; i < GUARD_WORDS; ++i) {
        report->guard_intact = report->guard_intact && data[i] == guard_word(i) &&
            data[words - GUARD_WORDS + i] == guard_word(words - GUARD_WORDS + i);
    }
    for (uint32_t lane = 0; lane < count && valid; ++lane) {
        hx1p_adreno_chain_trace_t trace = {
            .chain_id = (uint64_t)offset + lane,
            .seed_bits = get_u64(out + 7u * stride, stride, lane),
            .cost = {get_u64(out + 3u * stride, stride, lane), get_u64(out + 5u * stride, stride, lane)},
            .steps = out[lane],
            .eval_count = out[stride + lane],
            .flags = out[2u * stride + lane],
            .milestones = out[9u * stride + lane],
            .residual_32_bits = out[10u * stride + lane],
            .residual_40_bits = out[11u * stride + lane],
            .residual_48_bits = out[12u * stride + lane],
        };
        const bool stalled = (trace.flags & HX1P_ADRENO_STAGNATED_48) != 0;
        const bool has_witness = (trace.flags & HX1P_ADRENO_HAS_WITNESS) != 0;
        const uint32_t possible_flags = HX1P_ADRENO_HAS_WITNESS | HX1P_ADRENO_NONFINITE |
            HX1P_ADRENO_STAGNATED_48 | HX1P_ADRENO_REVERSE_USED;
        report->finite = report->finite && (trace.flags & HX1P_ADRENO_NONFINITE) == 0;
        valid = report->finite && trace.steps != 0 && trace.steps <= target_steps &&
            /* The kernel evaluates after every 8th step and after the final step. r1's fixed 16-step
               shards made this equal to ceil(steps / 8); r2's adaptive shards can stop mid-octet. */
            trace.eval_count == trace.steps / 8u +
                ((trace.steps % 8u != 0 && trace.steps == options->max_steps) ? 1u : 0u) &&
            (trace.flags & ~possible_flags) == 0 &&
            trace.steps == (stalled ? 48u : target_steps) &&
            trace.seed_bits == hx1p_chain_splitmix64(options->seed, trace.chain_id, 9) &&
            (!segmented || out[14u * stride + lane] == target_steps) &&
            record_milestones(&trace, credit, report);
        if (!valid) {
            break;
        }
        if (!credit) { continue; }
        ++report->chains_completed;
        for (size_t plane = 0; plane < OUTPUT_PLANES; ++plane) {
            report->chain_trace_fingerprint =
                (report->chain_trace_fingerprint ^ out[plane * stride + lane]) *
                UINT64_C(0x100000001b3);
        }
        report->eval_count += trace.eval_count;
        report->stagnated_at_48 += stalled ? 1u : 0u;
        report->reverse_used += (trace.flags & HX1P_ADRENO_REVERSE_USED) != 0 ? 1u : 0u;
        if (has_witness) {
            valid = collect_chain(active, sign, phase, diagonal, stride, lane, trace.chain_id,
                                  trace.cost, options->deadline_qpc, selection, answer, report);
        } else {
            trace.assignment_zero = vacant_candidate(active, sign, phase, diagonal, stride, lane);
            valid = trace.assignment_zero && trace.cost.lo == 0 && trace.cost.hi == 0;
            if (valid) {
                ++report->zero_device_assignments;
                report->abstentions_no_witness += stalled ? 1u : 0u;
                memset(selection->candidate, 0, (size_t)active->formula->variables + 1u);
            }
        }
        if (valid && options->trace) {
            options->trace(options->context, &trace, selection->candidate);
        }
    }
    const size_t planes = 8u * (size_t)active->variables +
        2u * ((size_t)active->hard + active->max_degree) + (segmented ? SEGMENTED_PLANES : OUTPUT_PLANES);
    for (size_t lane = count; lane < stride; ++lane) {
        bool clean = true;
        for (size_t plane = 0; plane < planes; ++plane) {
            clean = clean && first_plane[plane * stride + lane] == 0;
        }
        if (credit) {
            ++report->padded_lanes_checked;
            report->padded_lanes_clean += clean ? 1u : 0u;
        }
        report->guard_intact = report->guard_intact && clean;
    }
    return unmap_complete(gpu, buffer, (void *)data, report) && report->guard_intact && valid;
}

static bool load_source(const wchar_t *path, char *buffer, size_t *bytes)
{
    FILE *file = NULL;
    if (_wfopen_s(&file, path, L"rb") != 0 || !file) {
        return false;
    }
    *bytes = fread(buffer, 1, SOURCE_LIMIT + 1u, file);
    const bool ok = *bytes != 0 && *bytes <= SOURCE_LIMIT && !ferror(file) &&
        memchr(buffer, '\0', *bytes) == NULL;
    (void)fclose(file);
    if (ok) buffer[*bytes] = '\0';
    return ok;
}

static bool source_disables_contraction(const char *source)
{
    const char pragma[] = "#pragma OPENCL FP_CONTRACT OFF";
    if (strncmp(source, pragma, sizeof(pragma) - 1u) != 0) {
        return false;
    }
    const char *end = source + sizeof(pragma) - 1u;
    return (*end == '\n' || (*end == '\r' && end[1] == '\n')) &&
        strstr(end, "FP_CONTRACT") == NULL;
}

static size_t page_charge(size_t bytes)
{
    return (bytes + 4095u) & ~(size_t)4095u;
}

size_t hx1p_adreno_host_bytes(const hx1p_wcnf_t *formula)
{
    /* Mirrors the arena allocations at the top of hx1p_adreno_solve, with 64-byte alignment slack. */
    const size_t vars = (size_t)formula->variables + 1u;
    return vars * (1u + 4u + 1u + 1u + 4u + 4u + 4u + 4u + 8u) + SOURCE_LIMIT + 1u + 12u * 64u + 4096u;
}

size_t hx1p_adreno_device_bytes(const hx1p_wcnf_t *formula, uint32_t batch_stride, bool segmented)
{
    size_t rows = formula->clauses, hard = 0, max_degree = 0;
    for (uint32_t i = 0; i < formula->clauses; ++i) {
        hard += formula->rows[i].weight == 0 ? 1u : 0u;
        if (formula->rows[i].count > max_degree) max_degree = formula->rows[i].count;
    }
    const size_t vars = formula->variables;
    const size_t formula_words = 1u + rows + (size_t)formula->literal_count + 3u * (rows - hard);
    const size_t slice_words = 2u * GUARD_WORDS + vars + (size_t)batch_stride *
        (8u * vars + 2u * (hard + max_degree) + (segmented ? SEGMENTED_PLANES : OUTPUT_PLANES));
    return page_charge(formula_words * sizeof(uint32_t)) + 2u * page_charge(slice_words * sizeof(uint32_t));
}

hx1p_result_t hx1p_adreno_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                               const wchar_t *kernel_path, const hx1p_adreno_options_t *options,
                               int8_t *assignment, hx1p_adreno_result_t *report)
{
    if (!report) return HX1P_INVALID;
    *report = (hx1p_adreno_result_t){
        .stage = "invalid_arguments", .guard_intact = true, .finite = true,
        .build_options = opencl_build_options,
        .map_read_flag = CL_MAP_READ, .map_write_flag = CL_MAP_WRITE,
        .chain_trace_fingerprint = UINT64_C(0xcbf29ce484222325)
    };
    if (!formula || !arena || !kernel_path || !options || !assignment || !hx1p_arena_ok(arena) ||
        formula->variables > INT32_MAX || options->chains == 0 || options->chains > MAX_CHAINS ||
        options->batch_stride == 0 || options->batch_stride > options->chains ||
        options->max_steps == 0 || options->max_steps > 4096 ||
        options->shard_steps > 16 ||
        (options->continuous && options->deadline_qpc == 0)) {
        return HX1P_INVALID;
    }
    const bool segmented = options->shard_steps != 0;
    LARGE_INTEGER frequency = {0};
    if (segmented && (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0)) {
        report->stage = "query_dispatch_clock";
        return HX1P_IO;
    }
    const size_t vars = (size_t)formula->variables + 1u;
    memset(assignment, 0, vars);
    report->stage = "allocate_working_graph";
    active_t active = {.formula = formula};
    active.fixed = hx1p_arena_alloc(arena, vars, 1, 64);
    active.active_var = hx1p_arena_alloc(arena, vars, sizeof(uint32_t), 64);
    if (!active.fixed || !active.active_var) return HX1P_LIMIT;
    memset(active.fixed, 0, vars);
    memset(active.active_var, 0, vars * sizeof(uint32_t));
    if (!hx1p_hard_up(formula, active.fixed)) {
        report->stage = "hard_up_conflict";
        return HX1P_OK;
    }
    if (!count_active(&active)) return HX1P_INVALID;
    report->free_variables = active.variables;
    if (active.variables == 0) {
        report->stage = "no_active_variables";
        return HX1P_OK;
    }
    char *source = hx1p_arena_alloc(arena, SOURCE_LIMIT + 1u, 1, 64);
    selection_t selection = {0};
    selection.candidate = hx1p_arena_alloc(arena, vars, 1, 64);
    selection.reverse = hx1p_arena_alloc(arena, vars, 1, 64);
    selection.polarity_total = hx1p_arena_alloc(arena, active.variables, sizeof(int32_t), 64);
    selection.winner_phase = hx1p_arena_alloc(arena, active.variables, sizeof(float), 64);
    selection.winner_diagonal = hx1p_arena_alloc(arena, active.variables, sizeof(float), 64);
    selection.median_scratch = hx1p_arena_alloc(arena, active.variables, sizeof(float), 64);
    selection.confidence = hx1p_arena_alloc(arena, vars, sizeof(double), 64);
    if (!source || !selection.candidate || !selection.reverse || !selection.polarity_total ||
        !selection.winner_phase || !selection.winner_diagonal || !selection.median_scratch ||
        !selection.confidence) {
        return HX1P_LIMIT;
    }
    memset(selection.polarity_total, 0, (size_t)active.variables * sizeof(int32_t));
    report->stage = "read_kernel_source";
    size_t source_bytes = 0;
    if (!load_source(kernel_path, source, &source_bytes)) return HX1P_IO;
    report->stage = "require_fp_contract_off";
    report->fp_contract_off = source_disables_contraction(source);
    if (!report->fp_contract_off) return HX1P_INVALID;

    const size_t formula_words = 1u + active.rows + (size_t)active.literals + 3u * (active.rows - active.hard);
    const size_t stride = options->batch_stride;
    const size_t slice_words = 2u * GUARD_WORDS + active.variables + stride *
        (8u * (size_t)active.variables + 2u * ((size_t)active.hard + active.max_degree) +
         (segmented ? SEGMENTED_PLANES : OUTPUT_PLANES));
    const size_t formula_bytes = formula_words * sizeof(uint32_t);
    const size_t slice_bytes = slice_words * sizeof(uint32_t);
    size_t arena_charge = arena->committed_bytes;
    if (!arena->borrowed) {
        arena_charge += 2u * 4096u;
        if (arena_charge < arena->reserved_bytes) arena_charge += 4096u;
    }
    const size_t limit = options->memory_limit_bytes == 0 ? HX1P_ARENA_LIMIT : options->memory_limit_bytes;
    report->accounted_bytes = arena_charge + page_charge(formula_bytes) + 2u * page_charge(slice_bytes);
    report->stage = "verify_combined_arena_budget";
    if (limit > HX1P_ARENA_LIMIT || report->accounted_bytes > limit) return HX1P_LIMIT;
    if (options->deadline_qpc != 0 && qpc_now() >= options->deadline_qpc) {
        report->stage = "deadline_before_adreno_setup";
        report->deadline_reached = true;
        return HX1P_OK;
    }
    if (options->stop && options->stop(options->context)) {
        report->stage = "stopped_before_adreno_setup";
        report->stop_requested = true;
        return HX1P_OK;
    }

    device_t gpu = {0};
    hx1p_result_t result = HX1P_IO;
    if (!prepare_device(&gpu, source, source_bytes, report)) {
        goto cleanup;
    }
    report->stage = "alloc_adreno_host_ptr_buffers";
    gpu.formula = create_buffer(&gpu, formula_bytes, report);
    if (!gpu.formula) goto cleanup;
    gpu.slice[0] = create_buffer(&gpu, slice_bytes, report);
    if (!gpu.slice[0]) goto cleanup;
    gpu.slice[1] = create_buffer(&gpu, slice_bytes, report);
    if (!gpu.slice[1]) goto cleanup;
    report->stage = "map_write_active_csr";
    uint32_t *packed = map_buffer(&gpu, gpu.formula, formula_bytes, CL_MAP_WRITE, report);
    if (!packed) goto cleanup;
    pack_formula(&active, packed);
    if (!unmap_complete(&gpu, gpu.formula, packed, report)) goto cleanup;
    report->setup_finished_qpc = qpc_now();

    /* Also bounds the signed per-variable polarity tally used for confidence. */
    const uint32_t chain_limit = options->continuous ? INT32_MAX : options->chains;
    /* r2: segmented runs start with one step per dispatch and adapt toward a 50-250 ms
       host window, so large instances stay far below the fatal 1 s dispatch guard. */
    uint32_t adaptive_shard = segmented ? 1u : options->max_steps;
    for (uint32_t offset = 0; offset < chain_limit;) {
        if (options->deadline_qpc != 0 && qpc_now() >= options->deadline_qpc) {
            report->deadline_reached = true;
            break;
        }
        if (options->stop && options->stop(options->context)) {
            report->stop_requested = true;
            break;
        }
        uint32_t count = chain_limit - offset;
        if (count > options->batch_stride) count = options->batch_stride;
        const cl_mem slice = gpu.slice[report->batches & 1u];
        poll_reverse(&active, options, &selection, report);
        report->stage = "map_write_ping_pong_slice";
        if (!fill_slice(&gpu, slice, &active, slice_words, &selection, report)) goto cleanup;
        ++report->batches;
        const hx1p_chain_winner_t prior = selection.winner;
        uint32_t steps = 0;
        while (steps < options->max_steps) {
            const uint32_t target = min(options->max_steps, steps + adaptive_shard);
            report->stage = "execute_adreno_swarm";
            const uint64_t window_before = report->host_dispatch_ns;
            if (!execute_slice(&gpu, slice, &active, options, offset, count, steps, target,
                               (uint64_t)frequency.QuadPart, report)) goto cleanup;
            if (segmented) {
                const uint64_t window = report->host_dispatch_ns - window_before;
                if (window > UINT64_C(250000000) && adaptive_shard > 1u) {
                    adaptive_shard /= 2u;
                } else if (window < UINT64_C(50000000) && adaptive_shard * 2u <= options->shard_steps) {
                    adaptive_shard *= 2u;
                }
            }
            report->stage = target == options->max_steps ? "map_read_exact_witness_election" : "map_read_adreno_shard_fence";
            if (!collect_slice(&gpu, slice, &active, options, offset, count, target, slice_words,
                               &selection, assignment, report)) goto cleanup;
            ++report->validated_shards;
            steps = target;
            if (segmented && ((options->deadline_qpc != 0 && qpc_now() >= options->deadline_qpc) ||
                               (options->stop && options->stop(options->context)))) {
                break;
            }
        }
        if (steps == options->max_steps) { ++report->completed_batches; }
        else { ++report->partial_batches; }
        const bool changed = selection.winner.found &&
            (!prior.found || prior.chain_id != selection.winner.chain_id ||
             hx1p_cost_cmp(prior.cost, selection.winner.cost) != 0);
        if (options->deadline_qpc != 0 && qpc_now() >= options->deadline_qpc) {
            report->deadline_reached = true;
        }
        if (options->stop && options->stop(options->context)) {
            report->stop_requested = true;
        }
        if (changed && options->publish && !report->deadline_reached && !report->stop_requested) {
            calculate_confidence(&active, &selection, assignment, report->host_verified);
            options->publish(options->context, assignment, selection.winner.cost,
                             selection.winner.chain_id, selection.confidence);
        }
        report->guard_intact = report->guard_intact && hx1p_arena_ok(arena);
        if (!report->guard_intact) goto cleanup;
        offset += count;
    }
    report->found = selection.winner.found;
    report->cost = selection.winner.cost;
    report->chain_id = selection.winner.chain_id;
    report->ordering_verified = report->kernel_fences == report->dispatches &&
        report->validated_shards == report->dispatches && report->map_reads == report->dispatches &&
        report->map_writes == report->batches + 1u && report->unmap_fences == report->map_writes + report->map_reads &&
        report->completed_batches + report->partial_batches == report->batches &&
        report->profiled_dispatches + report->invalid_profiles + report->unavailable_profiles == report->dispatches;
    report->stage = report->deadline_reached ? "deadline" : (report->stop_requested ? "stopped" : "completed");
    result = report->ordering_verified ? HX1P_OK : HX1P_IO;

cleanup:
    release_device(&gpu);
    return result;
}
