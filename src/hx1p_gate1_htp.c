#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <math.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#include <HTP/QnnHtpCommon.h>
#include <HTP/QnnHtpDevice.h>
#include <QnnInterface.h>
#include <QnnOpDef.h>

#include "hx1p_gate1_htp.h"

#if defined(_M_ARM64EC)
#error The Hexagon lane requires native Windows ARM64.
#endif

enum {
    HTP_TILE = 16,
    HTP_MAX_PACKED = 2 * HX1P_HTP_MAX_DIMENSION,
    HTP_MAX_BUCKETS = HTP_MAX_PACKED / HTP_TILE * HTP_MAX_PACKED / HTP_TILE
};

typedef struct {
    uint32_t rows;
    uint32_t inner;
    uint32_t columns;
    uint32_t dimensions[3][2];
    Qnn_GraphHandle_t graph;
    Qnn_Tensor_t tensors[3];
} htp_bucket;

struct hx1p_htp {
    hx1p_htp_stats_t *stats;
    HMODULE dll;
    DLL_DIRECTORY_COOKIE dll_directory;
    const QNN_INTERFACE_VER_TYPE *api;
    Qnn_LogHandle_t log;
    Qnn_BackendHandle_t backend;
    Qnn_DeviceHandle_t device;
    Qnn_ContextHandle_t context;
    const QnnHtpDevice_PerfInfrastructure_t *perf;
    uint32_t power_id;
    bool power_id_valid;
    bool ready;
    htp_bucket buckets[HTP_MAX_BUCKETS];
    uint16_t left[HTP_MAX_PACKED * HTP_MAX_PACKED];
    uint16_t right[HTP_MAX_PACKED * HX1P_HTP_MAX_DIMENSION];
    uint16_t product[HTP_MAX_PACKED * HX1P_HTP_MAX_DIMENSION];
    double diagonal[HX1P_HTP_MAX_DIMENSION];
    hx1p_complex64_t scaled_rhs[HX1P_HTP_MAX_DIMENSION];
    hx1p_complex64_t schur[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    hx1p_complex64_t work_inverse[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
    hx1p_complex32_t inverse[HX1P_HTP_MAX_DIMENSION * HX1P_HTP_MAX_DIMENSION];
};

static bool qnn_ok(hx1p_htp_t *lane, const char *stage, Qnn_ErrorHandle_t status)
{
    lane->stats->stage = stage;
    lane->stats->qnn_status = status;
    return status == QNN_SUCCESS;
}

static void qnn_log(const char *format, QnnLog_Level_t level, uint64_t timestamp, va_list arguments)
{
    (void)level;
    (void)timestamp;
    if (format) {
        (void)vfprintf(stderr, format, arguments);
    }
}

static const QNN_INTERFACE_VER_TYPE *load_htp(hx1p_htp_t *lane, const wchar_t *dll_path)
{
    typedef Qnn_ErrorHandle_t (*get_providers_fn)(const QnnInterface_t ***, uint32_t *);
    wchar_t directory[MAX_PATH];
    wchar_t *name = NULL;
    lane->stats->stage = "absolute_qnn_htp_path";
    if (!dll_path || wcslen(dll_path) < 3 || dll_path[1] != L':' ||
        (dll_path[2] != L'\\' && dll_path[2] != L'/')) {
        return NULL;
    }
    const DWORD length = GetFullPathNameW(dll_path, (DWORD)_countof(directory), directory, &name);
    if (!length || length >= _countof(directory) || !name || _wcsicmp(name, L"QnnHtp.dll") != 0) {
        return NULL;
    }
    *name = L'\0';
    lane->stats->stage = "qnn_dll_search";
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS)) {
        lane->stats->win32_status = GetLastError();
        return NULL;
    }
    lane->dll_directory = AddDllDirectory(directory);
    if (!lane->dll_directory) {
        lane->stats->win32_status = GetLastError();
        return NULL;
    }
    lane->stats->stage = "load_qnn_htp";
    lane->dll = LoadLibraryExW(dll_path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!lane->dll) {
        lane->stats->win32_status = GetLastError();
        return NULL;
    }
    lane->stats->stage = "resolve_qnn_interface";
    const FARPROC address = GetProcAddress(lane->dll, "QnnInterface_getProviders");
    if (!address) {
        lane->stats->win32_status = GetLastError();
        return NULL;
    }
    get_providers_fn get_providers;
    _Static_assert(sizeof(get_providers) == sizeof(address), "ARM64 function pointer ABI");
    memcpy(&get_providers, &address, sizeof(get_providers));
    const QnnInterface_t **providers = NULL;
    uint32_t count = 0;
    if (!qnn_ok(lane, "enumerate_htp_providers", get_providers(&providers, &count)) || !providers) {
        return NULL;
    }
    lane->stats->stage = "match_qnn_htp_abi";
    for (uint32_t i = 0; i < count; ++i) {
        const QnnInterface_t *provider = providers[i];
        if (provider && provider->backendId == QNN_BACKEND_ID_HTP &&
            provider->apiVersion.coreApiVersion.major == QNN_API_VERSION_MAJOR &&
            provider->apiVersion.coreApiVersion.minor >= QNN_API_VERSION_MINOR) {
            return &provider->QNN_INTERFACE_VER_NAME;
        }
    }
    return NULL;
}

static bool vote_power(hx1p_htp_t *lane, hx1p_htp_vote_t vote)
{
    QnnDevice_Infrastructure_t infrastructure = NULL;
    if (!qnn_ok(lane, "get_htp_perf_infrastructure", lane->api->deviceGetInfrastructure(&infrastructure)) ||
        !infrastructure || infrastructure->infraType != QNN_HTP_DEVICE_INFRASTRUCTURE_TYPE_PERF) {
        return false;
    }
    lane->perf = &infrastructure->perfInfra;
    if (!lane->perf->createPowerConfigId || !lane->perf->setPowerConfig || !lane->perf->destroyPowerConfigId ||
        !qnn_ok(lane, "create_dcvs_client", lane->perf->createPowerConfigId(0, 0, &lane->power_id)) ||
        !lane->power_id) {
        return false;
    }
    lane->power_id_valid = true;
    QnnHtpPerfInfrastructure_PowerConfig_t config = {0};
    config.option = QNN_HTP_PERF_INFRASTRUCTURE_POWER_CONFIGOPTION_DCVS_V3;
    config.dcvsV3Config = (QnnHtpPerfInfrastructure_DcvsV3_t){
        .contextId = lane->power_id,
        .setDcvsEnable = 1,
        .dcvsEnable = 0,
        .powerMode = QNN_HTP_PERF_INFRASTRUCTURE_POWERMODE_PERFORMANCE_MODE,
        .setSleepLatency = 1,
        .sleepLatency = 40,
        .setBusParams = 1,
        .busVoltageCornerMin = DCVS_VOLTAGE_VCORNER_MAX_VOLTAGE_CORNER,
        .busVoltageCornerTarget = DCVS_VOLTAGE_VCORNER_MAX_VOLTAGE_CORNER,
        .busVoltageCornerMax = DCVS_VOLTAGE_VCORNER_MAX_VOLTAGE_CORNER,
        .setCoreParams = 1,
        .coreVoltageCornerMin = DCVS_VOLTAGE_VCORNER_MAX_VOLTAGE_CORNER,
        .coreVoltageCornerTarget = DCVS_VOLTAGE_VCORNER_MAX_VOLTAGE_CORNER,
        .coreVoltageCornerMax = DCVS_VOLTAGE_VCORNER_MAX_VOLTAGE_CORNER
    };
    QnnHtpPerfInfrastructure_PowerConfig_t polling = {0};
    polling.option = QNN_HTP_PERF_INFRASTRUCTURE_POWER_CONFIGOPTION_RPC_POLLING_TIME;
    polling.rpcPollingTimeConfig = 9999;
    const QnnHtpPerfInfrastructure_PowerConfig_t *options[] = {
        &config, vote == HX1P_HTP_BURST ? &polling : NULL, NULL
    };
    lane->stats->dcvs_vote_applied = qnn_ok(lane, "apply_dcvs_vote", lane->perf->setPowerConfig(lane->power_id, options));
    if (lane->stats->dcvs_vote_applied) {
        lane->stats->dcvs_power_mode = "QNN_HTP_PERF_INFRASTRUCTURE_POWERMODE_PERFORMANCE_MODE";
    }
    return lane->stats->dcvs_vote_applied;
}

hx1p_htp_t *hx1p_htp_open(hx1p_arena_t *arena, const wchar_t *dll_path, hx1p_htp_vote_t vote,
                         hx1p_htp_stats_t *stats)
{
    if (!stats) {
        return NULL;
    }
    *stats = (hx1p_htp_stats_t){.stage = "allocate_htp_lane", .vote = vote};
    if (!arena || (vote != HX1P_HTP_BURST && vote != HX1P_HTP_SUSTAINED)) {
        return NULL;
    }
    hx1p_htp_t *lane = hx1p_arena_alloc(arena, 1, sizeof(*lane), 64);
    if (!lane) {
        return NULL;
    }
    memset(lane, 0, sizeof(*lane));
    lane->stats = stats;
    lane->api = load_htp(lane, dll_path);
    if (!lane->api) {
        (void)hx1p_htp_close(lane);
        return NULL;
    }
    const QNN_INTERFACE_VER_TYPE *api = lane->api;
    stats->stage = "validate_htp_api";
    if (!api->logCreate || !api->logFree || !api->backendCreate || !api->backendFree ||
        !api->deviceCreate || !api->deviceFree ||
        !api->contextCreate || !api->contextFree || !api->deviceGetInfrastructure ||
        !api->graphCreate || !api->tensorCreateGraphTensor || !api->graphAddNode ||
        !api->graphFinalize || !api->graphExecute ||
        !qnn_ok(lane, "create_qnn_error_log", api->logCreate(qnn_log, QNN_LOG_LEVEL_ERROR, &lane->log)) || !lane->log ||
        !qnn_ok(lane, "create_htp_backend", api->backendCreate(lane->log, NULL, &lane->backend)) || !lane->backend ||
        !qnn_ok(lane, "create_htp_device", api->deviceCreate(lane->log, NULL, &lane->device)) || !lane->device ||
        !qnn_ok(lane, "create_htp_context", api->contextCreate(lane->backend, lane->device, NULL, &lane->context)) ||
        !lane->context || !vote_power(lane, vote)) {
        (void)hx1p_htp_close(lane);
        return NULL;
    }
    lane->ready = true;
    stats->stage = "htp_ready";
    return lane;
}

static uint32_t padded(size_t extent)
{
    return (uint32_t)((extent + HTP_TILE - 1) / HTP_TILE * HTP_TILE);
}

static htp_bucket *graph_for(hx1p_htp_t *lane, size_t n, size_t k)
{
    const uint32_t rows = padded(2 * n);
    const uint32_t inner = padded(2 * k);
    const uint32_t columns = padded(n);
    lane->stats->last_padded_rows = rows;
    lane->stats->last_padded_inner = inner;
    lane->stats->last_padded_columns = columns;
    for (size_t i = 0; i < lane->stats->bucket_count; ++i) {
        htp_bucket *cached = &lane->buckets[i];
        if (cached->rows == rows && cached->inner == inner && cached->columns == columns) {
            ++lane->stats->graph_cache_hits;
            return cached;
        }
    }
    lane->stats->stage = "allocate_graph_bucket";
    if (lane->stats->bucket_count == HTP_MAX_BUCKETS) {
        return NULL;
    }
    htp_bucket *bucket = &lane->buckets[lane->stats->bucket_count];
    bucket->rows = rows;
    bucket->inner = inner;
    bucket->columns = columns;
    char graph_name[32];
    (void)snprintf(graph_name, sizeof(graph_name), "hhx_schur_%u_%u_%u", rows, inner, columns);
    if (!qnn_ok(lane, "create_htp_bucket_graph", lane->api->graphCreate(lane->context, graph_name, NULL, &bucket->graph)) ||
        !bucket->graph) {
        return NULL;
    }
    const uint32_t shapes[3][2] = {{rows, inner}, {inner, columns}, {rows, columns}};
    static const char *const names[] = {"left", "right", "product"};
    memcpy(bucket->dimensions, shapes, sizeof(shapes));
    for (size_t i = 0; i < _countof(names); ++i) {
        Qnn_Tensor_t *tensor = &bucket->tensors[i];
        *tensor = (Qnn_Tensor_t)QNN_TENSOR_INIT;
        tensor->v1.name = names[i];
        tensor->v1.type = i < 2 ? QNN_TENSOR_TYPE_APP_WRITE : QNN_TENSOR_TYPE_APP_READ;
        tensor->v1.dataType = QNN_DATATYPE_FLOAT_16;
        tensor->v1.rank = 2;
        tensor->v1.dimensions = bucket->dimensions[i];
        tensor->v1.memType = QNN_TENSORMEMTYPE_RAW;
        if (!qnn_ok(lane, "create_htp_fp16_tensor", lane->api->tensorCreateGraphTensor(bucket->graph, tensor))) {
            return NULL;
        }
    }
    Qnn_Param_t parameters[2] = {QNN_PARAM_INIT, QNN_PARAM_INIT};
    parameters[0].name = QNN_OP_MAT_MUL_PARAM_TRANSPOSE_IN0;
    parameters[1].name = QNN_OP_MAT_MUL_PARAM_TRANSPOSE_IN1;
    for (size_t i = 0; i < _countof(parameters); ++i) {
        parameters[i].paramType = QNN_PARAMTYPE_SCALAR;
        parameters[i].scalarParam.dataType = QNN_DATATYPE_BOOL_8;
        parameters[i].scalarParam.bool8Value = 0;
    }
    Qnn_OpConfig_t operation = QNN_OPCONFIG_INIT;
    operation.v1.name = "equilibrated_schur_matmul";
    operation.v1.packageName = QNN_OP_PACKAGE_NAME_QTI_AISW;
    operation.v1.typeName = QNN_OP_MAT_MUL;
    operation.v1.numOfParams = 2;
    operation.v1.params = parameters;
    operation.v1.numOfInputs = 2;
    operation.v1.inputTensors = bucket->tensors;
    operation.v1.numOfOutputs = 1;
    operation.v1.outputTensors = &bucket->tensors[2];
    if (!qnn_ok(lane, "add_htp_fp16_matmul", lane->api->graphAddNode(bucket->graph, operation)) ||
        !qnn_ok(lane, "finalize_htp_bucket_graph", lane->api->graphFinalize(bucket->graph, NULL, NULL))) {
        return NULL;
    }
    if (lane->stats->first_finalized_qpc == 0) {
        LARGE_INTEGER stamp;
        QueryPerformanceCounter(&stamp);
        lane->stats->first_finalized_qpc = stamp.QuadPart;
    }
    ++lane->stats->graph_finalizations;
    ++lane->stats->bucket_count;
    return bucket;
}

static bool to_fp16(double value, uint16_t *output)
{
    const double magnitude = fabs(value);
    const uint16_t sign = signbit(value) ? UINT16_C(0x8000) : 0;
    if (!isfinite(magnitude) || magnitude > HX1P_FP16_MAX) {
        return false;
    }
    int exponent = 0;
    double fraction = frexp(magnitude, &exponent);
    const bool subnormal = magnitude < 0x1p-14;
    double scaled = subnormal ? ldexp(magnitude, 24) : ldexp(fraction, 11);
    const uint16_t whole = (uint16_t)scaled;
    uint16_t mantissa = (uint16_t)(whole + (scaled - whole > 0.5 ||
                                            (scaled - whole == 0.5 && (whole & 1))));
    if (subnormal) {
        *output = (uint16_t)(sign | mantissa);
        return true;
    }
    if (mantissa == 2048) {
        ++exponent;
        mantissa = 1024;
    }
    *output = (uint16_t)(sign | ((uint16_t)(exponent + 14) << 10) | (mantissa - 1024));
    return true;
}

static double from_fp16(uint16_t bits)
{
    const int exponent = (bits >> 10) & 31;
    const int mantissa = bits & 1023;
    const double value = exponent == 0 ? ldexp(mantissa, -24) : ldexp(mantissa + 1024, exponent - 25);
    return exponent == 31 ? NAN : ((bits & UINT16_C(0x8000)) ? -value : value);
}

static bool pack_equilibrated(hx1p_htp_t *lane, const htp_bucket *bucket, size_t n, size_t k,
                              const hx1p_complex64_t *a, const hx1p_complex64_t *b)
{
    const size_t inner = bucket->inner;
    const size_t columns = bucket->columns;
    memset(lane->left, 0, bucket->rows * inner * sizeof(*lane->left));
    memset(lane->right, 0, inner * columns * sizeof(*lane->right));
    for (size_t row = 0; row < k; ++row) {
        for (size_t column = 0; column < n; ++column) {
            const hx1p_complex64_t left = a[row * n + column];
            const hx1p_complex64_t right = b[row * n + column];
            const double d = lane->diagonal[column];
            const size_t top = column * inner + row;
            const size_t bottom = (column + n) * inner + row;
            uint16_t ar, ai;
            if (!to_fp16(left.re / d, &ar) || !to_fp16(left.im / d, &ai) ||
                !to_fp16(right.re / d, &lane->right[row * columns + column]) ||
                !to_fp16(right.im / d, &lane->right[(row + k) * columns + column])) {
                return false;
            }
            lane->left[top] = ar;
            lane->left[top + k] = ai;
            lane->left[bottom] = ai ^ UINT16_C(0x8000);
            lane->left[bottom + k] = ar;
        }
    }
    return true;
}

static bool htp_execute(hx1p_htp_t *lane, const htp_bucket *bucket)
{
    Qnn_Tensor_t inputs[] = {bucket->tensors[0], bucket->tensors[1]};
    Qnn_Tensor_t output = bucket->tensors[2];
    const uint32_t count = bucket->rows * bucket->columns;
    for (uint32_t i = 0; i < count; ++i) {
        lane->product[i] = UINT16_C(0x7e00);
    }
    inputs[0].v1.clientBuf = (Qnn_ClientBuffer_t){
        lane->left, bucket->rows * bucket->inner * (uint32_t)sizeof(*lane->left)
    };
    inputs[1].v1.clientBuf = (Qnn_ClientBuffer_t){
        lane->right, bucket->inner * bucket->columns * (uint32_t)sizeof(*lane->right)
    };
    output.v1.clientBuf = (Qnn_ClientBuffer_t){lane->product, count * (uint32_t)sizeof(*lane->product)};
    if (!qnn_ok(lane, "execute_htp_matmul", lane->api->graphExecute(bucket->graph, inputs, 2, &output, 1, NULL, NULL))) {
        return false;
    }
    ++lane->stats->graph_executions;
    uint64_t digest = UINT64_C(14695981039346656037);
    for (uint32_t i = 0; i < count; ++i) {
        digest = (digest ^ lane->product[i]) * UINT64_C(1099511628211);
    }
    lane->stats->output_fingerprint = digest;
    return true;
}

static hx1p_complex64_t multiply(hx1p_complex64_t a, hx1p_complex64_t b)
{
    return (hx1p_complex64_t){a.re * b.re - a.im * b.im, a.re * b.im + a.im * b.re};
}

static bool invert_schur(hx1p_htp_t *lane, size_t n)
{
    hx1p_complex64_t *matrix = lane->schur;
    hx1p_complex64_t *inverse = lane->work_inverse;
    memset(inverse, 0, n * n * sizeof(*inverse));
    for (size_t i = 0; i < n; ++i) {
        inverse[i * n + i].re = 1.0;
    }
    for (size_t col = 0; col < n; ++col) {
        size_t pivot = col;
        double largest = 0.0;
        for (size_t row = col; row < n; ++row) {
            const hx1p_complex64_t value = matrix[row * n + col];
            const double norm = hypot(value.re, value.im);
            if (norm > largest) {
                pivot = row;
                largest = norm;
            }
        }
        if (!(largest > 1e-12) || !isfinite(largest)) {
            return false;
        }
        if (pivot != col) {
            for (size_t j = 0; j < n; ++j) {
                const hx1p_complex64_t hv = matrix[col * n + j];
                const hx1p_complex64_t iv = inverse[col * n + j];
                matrix[col * n + j] = matrix[pivot * n + j];
                inverse[col * n + j] = inverse[pivot * n + j];
                matrix[pivot * n + j] = hv;
                inverse[pivot * n + j] = iv;
            }
        }
        const hx1p_complex64_t diagonal = matrix[col * n + col];
        const hx1p_complex64_t divisor = {(diagonal.re / largest) / largest, (-diagonal.im / largest) / largest};
        for (size_t j = 0; j < n; ++j) {
            matrix[col * n + j] = multiply(matrix[col * n + j], divisor);
            inverse[col * n + j] = multiply(inverse[col * n + j], divisor);
        }
        for (size_t row = 0; row < n; ++row) {
            if (row == col) {
                continue;
            }
            const hx1p_complex64_t scale = matrix[row * n + col];
            for (size_t j = 0; j < n; ++j) {
                const hx1p_complex64_t hv = multiply(scale, matrix[col * n + j]);
                const hx1p_complex64_t iv = multiply(scale, inverse[col * n + j]);
                matrix[row * n + j].re -= hv.re;
                matrix[row * n + j].im -= hv.im;
                inverse[row * n + j].re -= iv.re;
                inverse[row * n + j].im -= iv.im;
            }
        }
    }
    for (size_t i = 0; i < n * n; ++i) {
        const hx1p_complex32_t converted = {(float)inverse[i].re, (float)inverse[i].im};
        if (!isfinite(converted.re) || !isfinite(converted.im)) {
            return false;
        }
        lane->inverse[i] = converted;
    }
    return true;
}

static bool assemble_schur(hx1p_htp_t *lane, const htp_bucket *bucket, size_t n, const hx1p_complex64_t *s)
{
    for (size_t i = 0; i < bucket->rows; ++i) {
        for (size_t j = 0; j < bucket->columns; ++j) {
            const double element = from_fp16(lane->product[i * bucket->columns + j]);
            if (!isfinite(element) || ((i >= 2 * n || j >= n) && element != 0.0)) {
                return false;
            }
        }
    }
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            const hx1p_complex64_t source = s[i * n + j];
            const double scaled_real = (source.re / lane->diagonal[i]) / lane->diagonal[j];
            const double scaled_imag = (source.im / lane->diagonal[i]) / lane->diagonal[j];
            if (!isfinite(scaled_real) || !isfinite(scaled_imag)) {
                return false;
            }
            lane->schur[i * n + j] = (hx1p_complex64_t){
                scaled_real - from_fp16(lane->product[i * bucket->columns + j]),
                scaled_imag - from_fp16(lane->product[(i + n) * bucket->columns + j])
            };
        }
    }
    return true;
}

bool hx1p_htp_schur_refine(hx1p_htp_t *lane, size_t n, size_t k,
                          const hx1p_complex64_t *a, const hx1p_complex64_t *b,
                          const hx1p_complex64_t *s, const hx1p_complex64_t *h,
                          const hx1p_complex64_t *rhs, hx1p_complex64_t *solution,
                          hx1p_complex64_t *residual, hx1p_ir_result_t *refinement)
{
    if (!lane || !lane->ready) {
        return false;
    }
    ++lane->stats->schur_calls;
    lane->stats->stage = "validate_schur_dimensions";
    if (!n || !k || n > HX1P_HTP_MAX_DIMENSION || k > HX1P_HTP_MAX_DIMENSION ||
        !a || !b || !s || !h || !rhs || !solution || !residual || !refinement) {
        return false;
    }
    lane->stats->stage = "equilibrate_fp64";
    if (!hx1p_equilibrate_fp16(n, h, rhs, lane->diagonal, lane->schur, lane->scaled_rhs)) {
        return false;
    }
    const htp_bucket *bucket = graph_for(lane, n, k);
    if (!bucket) {
        lane->ready = false;
        return false;
    }
    lane->stats->stage = "pack_equilibrated_fp16";
    if (!pack_equilibrated(lane, bucket, n, k, a, b) || !htp_execute(lane, bucket)) {
        return false;
    }
    lane->stats->stage = "assemble_htp_schur";
    if (!assemble_schur(lane, bucket, n, s)) {
        return false;
    }
    lane->stats->stage = "invert_htp_schur";
    if (!invert_schur(lane, n)) {
        return false;
    }
    lane->stats->stage = "neon_refinement";
    const hx1p_ir_status_t status = hx1p_oryon_ir_solve(
        n, h, rhs, lane->diagonal, lane->inverse, solution, residual, refinement);
    if (refinement->jacobi_sweeps) {
        ++lane->stats->jacobi_fallbacks;
    }
    if (status != HX1P_IR_CONVERGED) {
        return false;
    }
    if (refinement->sweeps && !refinement->jacobi_sweeps) {
        ++lane->stats->refinements;
    }
    lane->stats->stage = "passed";
    return true;
}

static bool release_qnn(hx1p_htp_t *lane, const char *stage, Qnn_ErrorHandle_t status)
{
    return status == QNN_SUCCESS || qnn_ok(lane, stage, status);
}

bool hx1p_htp_close(hx1p_htp_t *lane)
{
    if (!lane) {
        return false;
    }
    bool ok = true;
    lane->ready = false;
    if (lane->power_id_valid) {
        lane->stats->dcvs_vote_released = release_qnn(
            lane, "release_dcvs_vote", lane->perf->destroyPowerConfigId(lane->power_id));
        lane->power_id_valid = false;
        ok = lane->stats->dcvs_vote_released;
    }
    if (lane->context) {
        ok = release_qnn(lane, "free_htp_context", lane->api->contextFree(lane->context, NULL)) && ok;
        lane->context = NULL;
    }
    if (lane->device) {
        ok = release_qnn(lane, "free_htp_device", lane->api->deviceFree(lane->device)) && ok;
        lane->device = NULL;
    }
    if (lane->backend) {
        ok = release_qnn(lane, "free_htp_backend", lane->api->backendFree(lane->backend)) && ok;
        lane->backend = NULL;
    }
    if (lane->log) {
        ok = release_qnn(lane, "free_qnn_error_log", lane->api->logFree(lane->log)) && ok;
        lane->log = NULL;
    }
    if (lane->dll) {
        if (!FreeLibrary(lane->dll)) {
            lane->stats->stage = "free_qnn_htp_dll";
            lane->stats->win32_status = GetLastError();
            ok = false;
        }
        lane->dll = NULL;
    }
    if (lane->dll_directory) {
        if (!RemoveDllDirectory(lane->dll_directory)) {
            lane->stats->stage = "remove_qnn_dll_directory";
            lane->stats->win32_status = GetLastError();
            ok = false;
        }
        lane->dll_directory = NULL;
    }
    return ok;
}
