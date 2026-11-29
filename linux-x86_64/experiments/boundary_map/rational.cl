#pragma OPENCL FP_CONTRACT OFF
// One work-group owns a 16-row local system. Row lanes share every iterate.
__kernel void apply_boundary(__global const float *matrix, __global const float *inputs,
                             __global float *outputs, const uint steps)
{
    const uint g = get_group_id(0), i = get_local_id(0);
    __local float e[256], z[16], rhs[16], next[16];
    // Consecutive lanes load consecutive elements from global memory.
    for (uint k=0; k<16; ++k) e[16*k+i] = matrix[256*g+16*k+i];
    z[i] = inputs[16*g+i];
    barrier(CLK_LOCAL_MEM_FENCE);
    for (uint pass=0; pass<2; ++pass) {
        float dot=0;
        for (uint j=0; j<16; ++j) dot += e[i*16+j]*z[j];
        rhs[i]=z[i]+0.25f*dot;
        for (uint iteration=0; iteration<steps; ++iteration) {
            dot=0;
            for (uint j=0; j<16; ++j) dot += e[i*16+j]*z[j];
            next[i]=rhs[i]-0.75f*dot;
            barrier(CLK_LOCAL_MEM_FENCE);
            z[i]=next[i];
            barrier(CLK_LOCAL_MEM_FENCE);
        }
    }
    outputs[16*g+i]=z[i];
}
