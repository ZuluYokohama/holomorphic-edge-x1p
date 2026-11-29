#define _GNU_SOURCE
#include "hx1p_types.h"

#include <cpuid.h>
#include <dlfcn.h>
#include "hx1p_opencl.h"
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

static void print_json_str(const char *s)
{
    putchar('"');
    for (; s && *s; ++s) {
        if (*s == '"' || *s == '\\') {
            putchar('\\');
        }
        putchar(*s);
    }
    putchar('"');
}

static bool probe_cpu_brand(char brand[128])
{
    uint32_t regs[4];
    brand[0] = '\0';
    __cpuid(0x80000000u, regs[0], regs[1], regs[2], regs[3]);
    if (regs[0] < 0x80000004u) {
        snprintf(brand, 128, "x86_64");
        return false;
    }
    uint32_t *out = (uint32_t *)brand;
    for (uint32_t i = 0; i < 3; ++i) {
        __cpuid(0x80000002u + i, out[i * 4 + 0], out[i * 4 + 1], out[i * 4 + 2], out[i * 4 + 3]);
    }
    brand[48] = '\0';
    return true;
}

static bool test_pingpong_slices(uint32_t *sum_a, uint32_t *sum_b)
{
    const size_t slice_bytes = 4096u * 3u;
    void *s0 = mmap(NULL, slice_bytes, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    void *s1 = mmap(NULL, slice_bytes, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (s0 == MAP_FAILED || s1 == MAP_FAILED) {
        if (s0 != MAP_FAILED) munmap(s0, slice_bytes);
        if (s1 != MAP_FAILED) munmap(s1, slice_bytes);
        return false;
    }
    bool ok = mprotect((char *)s0 + 4096, 4096, PROT_READ | PROT_WRITE) == 0 &&
              mprotect((char *)s1 + 4096, 4096, PROT_READ | PROT_WRITE) == 0;
    if (ok) {
        uint32_t *p0 = (uint32_t *)((char *)s0 + 4096);
        uint32_t *p1 = (uint32_t *)((char *)s1 + 4096);
        uint32_t acc0 = 0, acc1 = 0;
        for (uint32_t i = 0; i < 64; ++i) {
            p0[i] = i * 3u + 1u;
            p1[i] = i * 5u + 2u;
        }
        for (uint32_t i = 0; i < 64; ++i) {
            p0[i] = p0[i] * 2u + 7u;
            p1[i] = p1[i] * 2u + 11u;
            acc0 += p0[i];
            acc1 += p1[i];
        }
        *sum_a = acc0;
        *sum_b = acc1;
        ok = (acc0 == 12672u && acc1 == 21120u);
    }
    munmap(s0, slice_bytes);
    munmap(s1, slice_bytes);
    return ok;
}

static int probe_device(hx1p_opencl_t *cl, bool *matched)
{
    const char code[] = "__kernel void ping(__global uint *a) {"
                        "uint i=get_global_id(0); a[i]=3u*a[i]+7u; }";
    cl_int s = hx1p_opencl_open(cl, code, sizeof(code)-1, "ping");
    if (s) return s;
    size_t n = 257, bytes = n * sizeof(cl_uint);
    cl->slices[0] = clCreateBuffer(cl->context, CL_MEM_READ_WRITE | CL_MEM_ALLOC_HOST_PTR, bytes, NULL, &s);
    if (s) return s;
    cl_mem buffer = cl->slices[0];
    cl_uint *a = clEnqueueMapBuffer(cl->queue, buffer, CL_TRUE, CL_MAP_WRITE, 0, bytes, 0, NULL, NULL, &s);
    if (s) return s;
    for (size_t i = 0; i < n; ++i) a[i] = (cl_uint)i;
    if ((s = hx1p_opencl_unmap(cl, buffer, a))) return s;
    if ((s = clSetKernelArg(cl->kernel, 0, sizeof(buffer), &buffer))) return s;
    if ((s = clEnqueueNDRangeKernel(cl->queue, cl->kernel, 1, NULL, &n, NULL, 0, NULL, NULL))) return s;
    a = clEnqueueMapBuffer(cl->queue, buffer, CL_TRUE, CL_MAP_READ, 0, bytes, 0, NULL, NULL, &s);
    if (s) return s;
    *matched = true;
    for (size_t i = 0; i < n; ++i) if (a[i] != 3*i+7) *matched = false;
    return hx1p_opencl_unmap(cl, buffer, a);
}

int main(void)
{
    char brand[128];
    probe_cpu_brand(brand);
    uint32_t a = 0, b = 0;
    bool host_ok = test_pingpong_slices(&a, &b);
    hx1p_opencl_t cl = {0};
    bool matched = false;
    int status = probe_device(&cl, &matched);
    bool cpu = __builtin_cpu_supports("avx2") && __builtin_cpu_supports("f16c");
    bool ok = sysconf(_SC_PAGESIZE) == 4096 && cpu && host_ok && status == 0 && matched;
    printf("{\"schema\":\"hhx.linux-hardware.v2\",\"passed\":%s,\"cpu\":", ok ? "true" : "false");
    print_json_str(brand);
    printf(",\"avx2_f16c\":%s,\"host_slice_check\":%s,\"device\":", cpu?"true":"false",host_ok?"true":"false");
    print_json_str(cl.name);
    printf(",\"driver\":"); print_json_str(cl.driver);
    cl_ulong memory = 0;
    if (cl.device) clGetDeviceInfo(cl.device, CL_DEVICE_GLOBAL_MEM_SIZE, sizeof(memory), &memory, NULL);
    printf(",\"device_global_memory_bytes\":%" PRIu64, (uint64_t)memory);
    printf(",\"opencl_status\":%d,\"device_readback\":%s}\n",status,matched&&!status?"true":"false");
    hx1p_opencl_close(&cl);
    return ok ? 0 : 1;
}
