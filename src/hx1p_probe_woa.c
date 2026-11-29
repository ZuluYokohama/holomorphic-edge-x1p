/* Gate 0 native Windows ARM64 Adreno and QAIRT HTP initialization evidence. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <psapi.h>

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#include <HTP/QnnHtpCommon.h>
#include <HTP/QnnHtpDevice.h>
#include <QnnInterface.h>

#if !defined(_WIN32) || !defined(_M_ARM64) || defined(_M_ARM64EC)
#error Build this probe with the native Windows ARM64 C11 toolchain.
#endif

/* Exact OpenCL C ABI types and constants for the subset loaded from System32. */
typedef int32_t cl_int;
typedef uint32_t cl_uint;
typedef uint32_t cl_bool;
typedef uint64_t cl_bitfield;
typedef struct _cl_platform_id *cl_platform_id;
typedef struct _cl_device_id *cl_device_id;
typedef struct _cl_context *cl_context;
typedef struct _cl_command_queue *cl_command_queue;
typedef struct _cl_mem *cl_mem;
typedef struct _cl_program *cl_program;
typedef struct _cl_kernel *cl_kernel;
typedef struct _cl_event *cl_event;
typedef void (WINAPI *cl_context_notify)(const char *, const void *, size_t, void *);
typedef void (WINAPI *cl_program_notify)(cl_program, void *);

#define CL_SUCCESS 0
#define CL_TRUE 1u
#define CL_PLATFORM_NAME 0x0902u
#define CL_PLATFORM_VENDOR 0x0903u
#define CL_DEVICE_TYPE_GPU (UINT64_C(1) << 2)
#define CL_DEVICE_NAME 0x102Bu
#define CL_DEVICE_VENDOR 0x102Cu
#define CL_DRIVER_VERSION 0x102Du
#define CL_DEVICE_HOST_UNIFIED_MEMORY 0x1035u
#define CL_MEM_READ_WRITE (UINT64_C(1) << 0)
#define CL_MEM_ALLOC_HOST_PTR (UINT64_C(1) << 4)
#define CL_MEM_FLAGS 0x1101u
#define CL_MAP_READ (UINT64_C(1) << 0)
#define CL_MAP_WRITE (UINT64_C(1) << 1)
#define CL_PROGRAM_BUILD_LOG 0x1183u

typedef struct {
    cl_int (WINAPI *platform_ids)(cl_uint, cl_platform_id *, cl_uint *);
    cl_int (WINAPI *platform_info)(cl_platform_id, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *device_ids)(cl_platform_id, cl_bitfield, cl_uint, cl_device_id *, cl_uint *);
    cl_int (WINAPI *device_info)(cl_device_id, cl_uint, size_t, void *, size_t *);
    cl_context (WINAPI *create_context)(const intptr_t *, cl_uint, const cl_device_id *, cl_context_notify, void *, cl_int *);
    cl_int (WINAPI *release_context)(cl_context);
    cl_command_queue (WINAPI *create_queue)(cl_context, cl_device_id, cl_bitfield, cl_int *);
    cl_int (WINAPI *release_queue)(cl_command_queue);
    cl_mem (WINAPI *create_buffer)(cl_context, cl_bitfield, size_t, void *, cl_int *);
    cl_int (WINAPI *mem_info)(cl_mem, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *release_buffer)(cl_mem);
    void *(WINAPI *map_buffer)(cl_command_queue, cl_mem, cl_bool, cl_bitfield, size_t, size_t, cl_uint, const cl_event *, cl_event *, cl_int *);
    cl_int (WINAPI *unmap_buffer)(cl_command_queue, cl_mem, void *, cl_uint, const cl_event *, cl_event *);
    cl_program (WINAPI *create_program)(cl_context, cl_uint, const char **, const size_t *, cl_int *);
    cl_int (WINAPI *build_program)(cl_program, cl_uint, const cl_device_id *, const char *, cl_program_notify, void *);
    cl_int (WINAPI *program_build_info)(cl_program, cl_device_id, cl_uint, size_t, void *, size_t *);
    cl_int (WINAPI *release_program)(cl_program);
    cl_kernel (WINAPI *create_kernel)(cl_program, const char *, cl_int *);
    cl_int (WINAPI *set_kernel_arg)(cl_kernel, cl_uint, size_t, const void *);
    cl_int (WINAPI *enqueue_kernel)(cl_command_queue, cl_kernel, cl_uint, const size_t *, const size_t *, const size_t *, cl_uint, const cl_event *, cl_event *);
    cl_int (WINAPI *release_kernel)(cl_kernel);
    cl_int (WINAPI *finish)(cl_command_queue);
} opencl_api;

typedef struct {
    const char *stage;
    DWORD win_error;
    cl_int status;
    char platform_name[256];
    char platform_vendor[128];
    char name[256];
    char vendor[128];
    char driver[128];
    cl_bool unified;
    cl_bitfield mem_flags;
    uint32_t host_slices_written;
    uint32_t host_slices_verified;
    uint32_t words_verified;
    bool kernel_executed;
    bool guards_intact;
    bool passed;
} adreno_result;

typedef struct {
    const char *stage;
    DWORD win_error;
    Qnn_ErrorHandle_t status;
    uint32_t provider_count;
    uint32_t backend_id;
    uint32_t api_major;
    uint32_t api_minor;
    uint32_t device_count;
    uint32_t arch;
    uint32_t soc_model;
    size_t vtcm_mb;
    bool backend_created;
    bool device_created;
    bool context_created;
    bool passed;
} htp_result;

static const size_t slice_words = 128;
static const size_t slice_count = 2;
static const uint32_t salt = UINT32_C(0x3ba927f1);
static const uint32_t guard = UINT32_C(0xa61cb7a4);

static void json_string(const char *text) {
    putchar('"');
    for (const unsigned char *value = (const unsigned char *)text; *value; ++value) {
        if (*value == '"' || *value == '\\') {
            putchar('\\');
            putchar(*value);
        } else if (*value < 32 || *value >= 127) {
            printf("\\u%04x", (unsigned int)*value);
        } else {
            putchar(*value);
        }
    }
    putchar('"');
}

static const char *json_bool(bool value) {
    return value ? "true" : "false";
}

static bool load_function(HMODULE module, const char *name, void *target, size_t size) {
    const FARPROC address = GetProcAddress(module, name);
    if (!address || size != sizeof(address)) {
        return false;
    }
    memcpy(target, &address, size);
    return true;
}

static bool load_opencl(HMODULE module, opencl_api *api) {
#define LOAD(field, name) load_function(module, name, &api->field, sizeof(api->field))
    return LOAD(platform_ids, "clGetPlatformIDs") && LOAD(platform_info, "clGetPlatformInfo") &&
           LOAD(device_ids, "clGetDeviceIDs") &&
           LOAD(device_info, "clGetDeviceInfo") && LOAD(create_context, "clCreateContext") &&
           LOAD(release_context, "clReleaseContext") && LOAD(create_queue, "clCreateCommandQueue") &&
           LOAD(release_queue, "clReleaseCommandQueue") && LOAD(create_buffer, "clCreateBuffer") &&
           LOAD(mem_info, "clGetMemObjectInfo") && LOAD(release_buffer, "clReleaseMemObject") &&
           LOAD(map_buffer, "clEnqueueMapBuffer") && LOAD(unmap_buffer, "clEnqueueUnmapMemObject") &&
           LOAD(create_program, "clCreateProgramWithSource") && LOAD(build_program, "clBuildProgram") &&
           LOAD(program_build_info, "clGetProgramBuildInfo") && LOAD(release_program, "clReleaseProgram") &&
           LOAD(create_kernel, "clCreateKernel") && LOAD(set_kernel_arg, "clSetKernelArg") &&
           LOAD(enqueue_kernel, "clEnqueueNDRangeKernel") && LOAD(release_kernel, "clReleaseKernel") &&
           LOAD(finish, "clFinish");
#undef LOAD
}

static cl_device_id find_adreno(const opencl_api *api, adreno_result *out) {
    cl_platform_id platforms[16];
    cl_uint platform_count = 0;
    out->status = api->platform_ids((cl_uint)_countof(platforms), platforms, &platform_count);
    if (out->status != CL_SUCCESS || platform_count > _countof(platforms)) {
        return NULL;
    }
    for (cl_uint p = 0; p < platform_count; ++p) {
        if (api->platform_info(platforms[p], CL_PLATFORM_NAME, sizeof(out->platform_name), out->platform_name, NULL) != CL_SUCCESS ||
            api->platform_info(platforms[p], CL_PLATFORM_VENDOR, sizeof(out->platform_vendor), out->platform_vendor, NULL) != CL_SUCCESS) {
            continue;
        }
        out->platform_name[sizeof(out->platform_name) - 1] = '\0';
        out->platform_vendor[sizeof(out->platform_vendor) - 1] = '\0';
        if (_stricmp(out->platform_vendor, "QUALCOMM") != 0) {
            continue;
        }
        cl_device_id devices[16];
        cl_uint device_count = 0;
        if (api->device_ids(platforms[p], CL_DEVICE_TYPE_GPU, (cl_uint)_countof(devices), devices,
                            &device_count) != CL_SUCCESS || device_count > _countof(devices)) {
            continue;
        }
        for (cl_uint d = 0; d < device_count; ++d) {
            const cl_device_id device = devices[d];
            if (api->device_info(device, CL_DEVICE_NAME, sizeof(out->name), out->name, NULL) != CL_SUCCESS ||
                api->device_info(device, CL_DEVICE_VENDOR, sizeof(out->vendor), out->vendor, NULL) != CL_SUCCESS) {
                continue;
            }
            out->name[sizeof(out->name) - 1] = '\0';
            out->vendor[sizeof(out->vendor) - 1] = '\0';
            if (strstr(out->name, "Adreno") && strstr(out->name, "X1-45") && _stricmp(out->vendor, "QUALCOMM") == 0) {
                return device;
            }
        }
    }
    return NULL;
}

static uint32_t input_word(size_t slice, size_t index) {
    return (uint32_t)(slice + 1) * UINT32_C(0x2468ace1) + (uint32_t)index * UINT32_C(0x12347);
}

static bool map_slice(const opencl_api *api, cl_command_queue queue, cl_mem buffer, size_t slice,
                      bool read_back, adreno_result *out) {
    const size_t count = slice_words + 2;
    const cl_bitfield flags = read_back ? CL_MAP_READ : CL_MAP_WRITE;
    uint32_t *mapped = api->map_buffer(queue, buffer, CL_TRUE, flags, slice * count * sizeof(*mapped),
                                       count * sizeof(*mapped), 0, NULL, NULL, &out->status);
    if (!mapped || out->status != CL_SUCCESS) {
        return false;
    }
    bool matches = true;
    if (read_back) {
        out->guards_intact = out->guards_intact && mapped[0] == (guard ^ (uint32_t)slice) &&
                             mapped[count - 1] == (guard + (uint32_t)slice);
        for (size_t word = 0; word < slice_words; ++word) {
            const uint32_t expected = (input_word(slice, word) ^ salt) + (uint32_t)(slice * slice_words + word);
            if (mapped[word + 1] == expected) {
                ++out->words_verified;
            } else {
                matches = false;
            }
        }
    } else {
        mapped[0] = guard ^ (uint32_t)slice;
        mapped[count - 1] = guard + (uint32_t)slice;
        for (size_t word = 0; word < slice_words; ++word) {
            mapped[word + 1] = input_word(slice, word);
        }
    }
    out->status = api->unmap_buffer(queue, buffer, mapped, 0, NULL, NULL);
    if (out->status == CL_SUCCESS) {
        out->status = api->finish(queue);
    }
    return out->status == CL_SUCCESS && matches;
}

static void probe_adreno(adreno_result *out) {
    const char *source =
        "__kernel void hx_mix(__global uint *words, uint slice_words, uint salt) {"
        "size_t i = get_global_id(0); size_t slice = i / slice_words;"
        "size_t offset = slice * (slice_words + 2) + 1 + i % slice_words;"
        "words[offset] = (words[offset] ^ salt) + (uint)i; }";
    const cl_bitfield flags = CL_MEM_READ_WRITE | CL_MEM_ALLOC_HOST_PTR;
    const cl_uint words_per_slice = (cl_uint)slice_words;
    const size_t work_items = slice_count * slice_words;
    const size_t bytes = slice_count * (slice_words + 2) * sizeof(uint32_t);
    opencl_api api = {0};
    cl_context context = NULL;
    cl_command_queue queue = NULL;
    cl_mem buffer = NULL;
    cl_program program = NULL;
    cl_kernel kernel = NULL;
    out->stage = "load_system_opencl";
    const HMODULE dll = LoadLibraryExW(L"OpenCL.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!dll) {
        out->win_error = GetLastError();
        return;
    }
    out->stage = "resolve_opencl_api";
    if (!load_opencl(dll, &api)) {
        out->win_error = GetLastError();
        goto cleanup;
    }
    out->stage = "select_qualcomm_adreno_x1_45";
    const cl_device_id device = find_adreno(&api, out);
    if (!device) {
        goto cleanup;
    }
    out->stage = "query_host_unified_memory";
    out->status = api.device_info(device, CL_DEVICE_HOST_UNIFIED_MEMORY, sizeof(out->unified), &out->unified, NULL);
    if (out->status != CL_SUCCESS || out->unified != CL_TRUE) {
        goto cleanup;
    }
    out->stage = "query_adreno_driver_version";
    out->status = api.device_info(device, CL_DRIVER_VERSION, sizeof(out->driver), out->driver, NULL);
    if (out->status != CL_SUCCESS) {
        goto cleanup;
    }
    out->driver[sizeof(out->driver) - 1] = '\0';
    out->stage = "create_adreno_context";
    context = api.create_context(NULL, 1, &device, NULL, NULL, &out->status);
    if (!context || out->status != CL_SUCCESS) {
        goto cleanup;
    }
    out->stage = "create_adreno_queue";
    queue = api.create_queue(context, device, 0, &out->status);
    if (!queue || out->status != CL_SUCCESS) {
        goto cleanup;
    }
    out->stage = "create_host_allocated_buffer";
    buffer = api.create_buffer(context, flags, bytes, NULL, &out->status);
    if (!buffer || out->status != CL_SUCCESS) {
        goto cleanup;
    }
    out->stage = "verify_opencl_buffer_flags";
    out->status = api.mem_info(buffer, CL_MEM_FLAGS, sizeof(out->mem_flags), &out->mem_flags, NULL);
    if (out->status != CL_SUCCESS || out->mem_flags != flags) {
        goto cleanup;
    }
    out->stage = "host_map_fill_unmap_two_slices";
    for (size_t slice = 0; slice < slice_count; ++slice) {
        if (!map_slice(&api, queue, buffer, slice, false, out)) {
            goto cleanup;
        }
        ++out->host_slices_written;
    }
    out->stage = "create_adreno_program";
    program = api.create_program(context, 1, &source, NULL, &out->status);
    if (!program || out->status != CL_SUCCESS) {
        goto cleanup;
    }
    out->stage = "build_adreno_program";
    out->status = api.build_program(program, 1, &device, "-cl-std=CL1.2", NULL, NULL);
    if (out->status != CL_SUCCESS) {
        char build_log[4096] = {0};
        if (api.program_build_info(program, device, CL_PROGRAM_BUILD_LOG, sizeof(build_log), build_log, NULL) == CL_SUCCESS) {
            build_log[sizeof(build_log) - 1] = '\0';
            fprintf(stderr, "Adreno OpenCL build log: %s\n", build_log);
        }
        goto cleanup;
    }
    out->stage = "create_adreno_kernel";
    kernel = api.create_kernel(program, "hx_mix", &out->status);
    if (!kernel || out->status != CL_SUCCESS) {
        goto cleanup;
    }
    out->stage = "bind_adreno_kernel_arguments";
    if ((out->status = api.set_kernel_arg(kernel, 0, sizeof(buffer), &buffer)) != CL_SUCCESS ||
        (out->status = api.set_kernel_arg(kernel, 1, sizeof(words_per_slice), &words_per_slice)) != CL_SUCCESS ||
        (out->status = api.set_kernel_arg(kernel, 2, sizeof(salt), &salt)) != CL_SUCCESS) {
        goto cleanup;
    }
    out->stage = "execute_adreno_kernel";
    if ((out->status = api.enqueue_kernel(queue, kernel, 1, NULL, &work_items, NULL, 0, NULL, NULL)) != CL_SUCCESS ||
        (out->status = api.finish(queue)) != CL_SUCCESS) {
        goto cleanup;
    }
    out->kernel_executed = true;
    out->stage = "host_map_compare_unmap_two_slices";
    out->guards_intact = true;
    for (size_t slice = 0; slice < slice_count; ++slice) {
        if (!map_slice(&api, queue, buffer, slice, true, out)) {
            goto cleanup;
        }
        ++out->host_slices_verified;
    }
    out->stage = out->guards_intact ? "passed" : "guard_mismatch";
    out->passed = out->guards_intact;

cleanup:
    if (kernel) (void)api.release_kernel(kernel);
    if (program) (void)api.release_program(program);
    if (buffer) (void)api.release_buffer(buffer);
    if (queue) (void)api.release_queue(queue);
    if (context) (void)api.release_context(context);
    (void)FreeLibrary(dll);
}

static const QnnInterface_t *find_htp_provider(const QnnInterface_t *const *providers, uint32_t count) {
    for (uint32_t index = 0; index < count; ++index) {
        const QnnInterface_t *provider = providers[index];
        if (provider && provider->backendId == QNN_BACKEND_ID_HTP &&
            provider->apiVersion.coreApiVersion.major == QNN_API_VERSION_MAJOR &&
            provider->apiVersion.coreApiVersion.minor >= QNN_API_VERSION_MINOR) {
            return provider;
        }
    }
    return NULL;
}

static bool record_v73_device(const QnnDevice_PlatformInfo_t *info, htp_result *out) {
    if (!info || info->version != QNN_DEVICE_PLATFORM_INFO_VERSION_1 || !info->v1.hwDevices) {
        return false;
    }
    out->device_count = info->v1.numHwDevices;
    for (uint32_t index = 0; index < info->v1.numHwDevices; ++index) {
        const QnnDevice_HardwareDeviceInfo_t *device = &info->v1.hwDevices[index];
        if (device->version != QNN_DEVICE_HARDWARE_DEVICE_INFO_VERSION_1 || !device->v1.numCores) {
            continue;
        }
        const QnnDevice_DeviceInfoExtension_t details = device->v1.deviceInfoExtension;
        if (details && details->devType == QNN_HTP_DEVICE_TYPE_ON_CHIP) {
            out->arch = (uint32_t)details->onChipDevice.arch;
            out->soc_model = details->onChipDevice.socModel;
            out->vtcm_mb = details->onChipDevice.vtcmSize;
            if (details->onChipDevice.arch == QNN_HTP_DEVICE_ARCH_V73) {
                return true;
            }
        }
    }
    return false;
}

static void probe_htp(const wchar_t *dll_path, htp_result *out) {
    typedef Qnn_ErrorHandle_t (*get_providers_fn)(const QnnInterface_t ***, uint32_t *);
    const QnnInterface_t **providers = NULL;
    const QNN_INTERFACE_VER_TYPE *api = NULL;
    Qnn_BackendHandle_t backend = NULL;
    Qnn_DeviceHandle_t device = NULL;
    Qnn_ContextHandle_t context = NULL;
    const QnnDevice_PlatformInfo_t *platform_info = NULL;
    get_providers_fn get_providers = NULL;
    wchar_t dll_dir[32768];
    wchar_t *name = NULL;
    const DWORD path_chars = GetFullPathNameW(dll_path, (DWORD)_countof(dll_dir), dll_dir, &name);
    const bool drive_absolute = wcslen(dll_path) >= 3 && dll_path[1] == L':' &&
                               (dll_path[2] == L'\\' || dll_path[2] == L'/');
    out->stage = "validate_absolute_qnn_htp_path";
    if (!drive_absolute || !path_chars || path_chars >= _countof(dll_dir) || !name || _wcsicmp(name, L"QnnHtp.dll") != 0) {
        return;
    }
    *name = L'\0';
    out->stage = "restrict_qnn_dll_search";
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS)) {
        out->win_error = GetLastError();
        return;
    }
    const DLL_DIRECTORY_COOKIE cookie = AddDllDirectory(dll_dir);
    if (!cookie) {
        out->win_error = GetLastError();
        return;
    }
    out->stage = "load_pinned_qnn_htp";
    const HMODULE dll = LoadLibraryExW(dll_path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!dll) {
        out->win_error = GetLastError();
        (void)RemoveDllDirectory(cookie);
        return;
    }
    out->stage = "resolve_qairt_qnn_interface";
    if (!load_function(dll, "QnnInterface_getProviders", &get_providers, sizeof(get_providers))) {
        out->win_error = GetLastError();
        goto cleanup;
    }
    out->stage = "enumerate_qairt_qnn_providers";
    out->status = get_providers(&providers, &out->provider_count);
    if (out->status != QNN_SUCCESS || !providers || !out->provider_count) {
        goto cleanup;
    }
    out->stage = "select_typed_htp_provider";
    const QnnInterface_t *provider = find_htp_provider(providers, out->provider_count);
    if (!provider) {
        goto cleanup;
    }
    out->backend_id = provider->backendId;
    out->api_major = provider->apiVersion.coreApiVersion.major;
    out->api_minor = provider->apiVersion.coreApiVersion.minor;
    api = &provider->QNN_INTERFACE_VER_NAME;
    out->stage = "validate_typed_htp_api";
    if (!api->backendCreate || !api->backendFree || !api->deviceCreate || !api->deviceFree ||
        !api->deviceGetPlatformInfo || !api->deviceFreePlatformInfo || !api->contextCreate || !api->contextFree) {
        goto cleanup;
    }
    out->stage = "create_htp_backend";
    out->status = api->backendCreate(NULL, NULL, &backend);
    if (out->status != QNN_SUCCESS || !backend) {
        goto cleanup;
    }
    out->backend_created = true;
    out->stage = "enumerate_physical_hexagon_v73";
    out->status = api->deviceGetPlatformInfo(NULL, &platform_info);
    if (out->status != QNN_SUCCESS || !record_v73_device(platform_info, out)) {
        goto cleanup;
    }
    out->stage = "create_hexagon_device";
    out->status = api->deviceCreate(NULL, NULL, &device);
    if (out->status != QNN_SUCCESS || !device) {
        goto cleanup;
    }
    out->device_created = true;
    out->stage = "create_htp_context";
    out->status = api->contextCreate(backend, device, NULL, &context);
    if (out->status != QNN_SUCCESS || !context) {
        goto cleanup;
    }
    out->context_created = true;
    out->stage = "passed";
    out->passed = true;

cleanup:
    if (context) (void)api->contextFree(context, NULL);
    if (device) (void)api->deviceFree(device);
    if (platform_info) (void)api->deviceFreePlatformInfo(NULL, platform_info);
    if (backend) (void)api->backendFree(backend);
    (void)FreeLibrary(dll);
    (void)RemoveDllDirectory(cookie);
}

int wmain(int argc, wchar_t **argv) {
    if (argc != 3 || wcscmp(argv[1], L"--qnn-htp") != 0) {
        fputs("Usage: hx1p_probe_woa.exe --qnn-htp <absolute path to QnnHtp.dll>\n", stderr);
        return 2;
    }
    USHORT process_machine = 0;
    USHORT native_machine = 0;
    const bool native_arm64 = IsWow64Process2(GetCurrentProcess(), &process_machine, &native_machine) &&
                             process_machine == IMAGE_FILE_MACHINE_UNKNOWN && native_machine == IMAGE_FILE_MACHINE_ARM64;
    adreno_result adreno = {.stage = "native_arm64_required"};
    htp_result htp = {.stage = "native_arm64_required"};
    if (native_arm64) {
        probe_adreno(&adreno);
        probe_htp(argv[2], &htp);
    }
    PROCESS_MEMORY_COUNTERS counters = {0};
    counters.cb = sizeof(counters);
    const bool memory_measured = GetProcessMemoryInfo(GetCurrentProcess(), &counters, sizeof(counters)) != 0;
    const bool passed = native_arm64 && adreno.passed && htp.passed && memory_measured;
    printf("{\"schema\":\"hhx.gate0.hardware-probe.v1\",\"passed\":%s,\"native_arm64\":%s,"
           "\"process_machine\":%u,\"native_machine\":%u,\"process_peak_measured\":%s,"
           "\"process_peak_working_set_bytes\":%" PRIu64 ",\"adreno_passed\":%s,\"hexagon_htp_passed\":%s,",
           json_bool(passed), json_bool(native_arm64), (unsigned int)process_machine, (unsigned int)native_machine,
           json_bool(memory_measured), (uint64_t)counters.PeakWorkingSetSize, json_bool(adreno.passed), json_bool(htp.passed));
    printf("\"adreno\":{\"stage\":\"%s\",\"win32_status\":%lu,\"opencl_status\":%" PRId32 ",\"device_name\":",
           adreno.stage, adreno.win_error, adreno.status);
    json_string(adreno.name);
    printf(",\"platform_name\":");
    json_string(adreno.platform_name);
    printf(",\"platform_vendor\":");
    json_string(adreno.platform_vendor);
    printf(",\"device_vendor\":");
    json_string(adreno.vendor);
    printf(",\"driver_version\":");
    json_string(adreno.driver);
    printf(",\"host_unified_memory\":%s,\"buffer_flags\":%" PRIu64 ",\"write_map_flags\":%" PRIu64 ","
           "\"read_map_flags\":%" PRIu64 ",\"host_slices_written\":%" PRIu32 ",\"host_slices_verified\":%" PRIu32 ","
           "\"words_verified\":%" PRIu32 ",\"kernel_executed\":%s,\"guards_intact\":%s},",
           json_bool(adreno.unified == CL_TRUE), adreno.mem_flags, CL_MAP_WRITE, CL_MAP_READ, adreno.host_slices_written,
           adreno.host_slices_verified, adreno.words_verified, json_bool(adreno.kernel_executed), json_bool(adreno.guards_intact));
    printf("\"hexagon_htp\":{\"stage\":\"%s\",\"win32_status\":%lu,\"qnn_status\":%" PRIu64 ","
           "\"provider_count\":%" PRIu32 ",\"backend_id\":%" PRIu32 ",\"api_major\":%" PRIu32 ","
           "\"api_minor\":%" PRIu32 ",\"device_count\":%" PRIu32 ",\"arch\":%" PRIu32 ",\"soc_model\":%" PRIu32 ","
           "\"vtcm_mb\":%zu,\"backend_created\":%s,\"device_created\":%s,\"context_created\":%s}}\n",
           htp.stage, htp.win_error, htp.status, htp.provider_count, htp.backend_id, htp.api_major, htp.api_minor,
           htp.device_count, htp.arch, htp.soc_model, htp.vtcm_mb, json_bool(htp.backend_created),
           json_bool(htp.device_created), json_bool(htp.context_created));
    return passed ? 0 : 1;
}
