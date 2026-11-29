#include "hx1p_opencl.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

static cl_int select_device(hx1p_opencl_t *cl)
{
    cl_uint count;
    cl_int status = clGetPlatformIDs(0, NULL, &count);
    if (status != CL_SUCCESS || !count) return status ? status : CL_DEVICE_NOT_FOUND;
    cl_platform_id *platforms = calloc(count, sizeof(*platforms));
    if (!platforms) return CL_OUT_OF_HOST_MEMORY;
    status = clGetPlatformIDs(count, platforms, NULL);
    for (cl_uint p = 0; status == CL_SUCCESS && p < count && !cl->device; ++p) {
        cl_uint n = 0;
        status = clGetDeviceIDs(platforms[p], CL_DEVICE_TYPE_GPU, 0, NULL, &n);
        if (status == CL_DEVICE_NOT_FOUND) { status = CL_SUCCESS; continue; }
        if (status != CL_SUCCESS) break;
        cl_device_id *devices = calloc(n, sizeof(*devices));
        if (!devices) { status = CL_OUT_OF_HOST_MEMORY; break; }
        status = clGetDeviceIDs(platforms[p], CL_DEVICE_TYPE_GPU, n, devices, NULL);
        for (cl_uint i = 0; status == CL_SUCCESS && i < n; ++i) {
            cl_uint vendor = 0;
            status = clGetDeviceInfo(devices[i], CL_DEVICE_VENDOR_ID, sizeof(vendor), &vendor, NULL);
            if (status != CL_SUCCESS || vendor != 0x10de) continue;
            status = clGetDeviceInfo(devices[i], CL_DEVICE_NAME, sizeof(cl->name), cl->name, NULL);
            if (status == CL_SUCCESS && strstr(cl->name, "GTX 1060")) { cl->device = devices[i]; break; }
        }
        free(devices);
    }
    free(platforms);
    if (status != CL_SUCCESS) return status;
    return cl->device ? CL_SUCCESS : CL_DEVICE_NOT_FOUND;
}

cl_int hx1p_opencl_open(hx1p_opencl_t *cl, const char *source, size_t length, const char *entry)
{
    cl_int s = select_device(cl);
    if (s != CL_SUCCESS) return s;
    s = clGetDeviceInfo(cl->device, CL_DRIVER_VERSION, sizeof(cl->driver), cl->driver, NULL);
    if (s != CL_SUCCESS) return s;
    s = clGetDeviceInfo(cl->device, CL_DEVICE_HOST_UNIFIED_MEMORY, sizeof(cl->unified), &cl->unified, NULL);
    if (s != CL_SUCCESS) return s;
    cl->context = clCreateContext(NULL, 1, &cl->device, NULL, NULL, &s);
    if (s != CL_SUCCESS) return s;
    cl->queue = clCreateCommandQueue(cl->context, cl->device, CL_QUEUE_PROFILING_ENABLE, &s);
    if (s != CL_SUCCESS) return s;
    cl->program = clCreateProgramWithSource(cl->context, 1, &source, &length, &s);
    if (s != CL_SUCCESS) return s;
    s = clBuildProgram(cl->program, 1, &cl->device, "-cl-std=CL1.2", NULL, NULL);
    if (s != CL_SUCCESS) {
        char log[8192] = {0};
        clGetProgramBuildInfo(cl->program, cl->device, CL_PROGRAM_BUILD_LOG, sizeof(log)-1, log, NULL);
        fprintf(stderr, "OpenCL compiler (%d) %s\n", s, log);
        return s;
    }
    s = clGetProgramBuildInfo(cl->program, cl->device, CL_PROGRAM_BUILD_OPTIONS, sizeof(cl->options), cl->options, NULL);
    if (s == CL_SUCCESS) cl->kernel = clCreateKernel(cl->program, entry, &s);
    return s;
}

cl_int hx1p_opencl_unmap(hx1p_opencl_t *cl, cl_mem buffer, void *ptr)
{
    cl_int s = clEnqueueUnmapMemObject(cl->queue, buffer, ptr, 0, NULL, NULL);
    return s == CL_SUCCESS ? clFinish(cl->queue) : s;
}

void hx1p_opencl_close(hx1p_opencl_t *cl)
{
    for (int i = 0; i < 2; ++i) if (cl->slices[i]) clReleaseMemObject(cl->slices[i]);
    if (cl->formula) clReleaseMemObject(cl->formula);
    if (cl->kernel) clReleaseKernel(cl->kernel);
    if (cl->program) clReleaseProgram(cl->program);
    if (cl->queue) clReleaseCommandQueue(cl->queue);
    if (cl->context) clReleaseContext(cl->context);
}
