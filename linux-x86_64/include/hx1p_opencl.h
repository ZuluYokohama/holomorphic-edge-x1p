#ifndef HX1P_OPENCL_H
#define HX1P_OPENCL_H
#define CL_TARGET_OPENCL_VERSION 120
#include <CL/cl.h>
#include <stdbool.h>
typedef struct {
    cl_device_id device;
    cl_context context;
    cl_command_queue queue;
    cl_program program;
    cl_kernel kernel;
    cl_mem formula, slices[2];
    char name[128], driver[128], options[128];
    cl_bool unified;
} hx1p_opencl_t;

cl_int hx1p_opencl_open(hx1p_opencl_t *cl, const char *source, size_t length, const char *entry);
cl_int hx1p_opencl_unmap(hx1p_opencl_t *cl, cl_mem buffer, void *ptr);
void hx1p_opencl_close(hx1p_opencl_t *cl);
#endif
