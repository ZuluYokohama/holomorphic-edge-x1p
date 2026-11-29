#pragma OPENCL FP_CONTRACT OFF
/* One work-item owns a chain, with neighboring chains adjacent in every plane. */

#define GUARD_WORDS 16u
#define HAS_WITNESS 1u
#define NONFINITE 2u
#define STAGNATED_48 4u
#define REVERSE_USED 8u
#define BASELINE_32 1u
#define CHECK_40 2u
#define CHECK_48 4u
#define STRIKE_40 8u
#define STRIKE_48 16u

static ulong chain_bits(ulong seed, ulong global_chain, ulong coordinate)
{
    ulong z = seed + 0x9e3779b97f4a7c15UL * (global_chain + 1UL) +
                     0xbf58476d1ce4e5b9UL * (coordinate + 1UL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9UL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebUL;
    return z ^ (z >> 31);
}

static float initial_value(ulong seed, ulong chain, ulong coordinate)
{
    return (float)(chain_bits(seed, chain, coordinate) >> 40) * 0x1.0p-23f - 1.0f;
}

static float2 complex_mul(float2 a, float2 b)
{
    return (float2)(fma(a.x, b.x, -a.y * b.y), fma(a.x, b.y, a.y * b.x));
}

static float2 literal_factor(float zr, float zi, int literal)
{
    const float sign = literal > 0 ? 1.0f : -1.0f;
    return (float2)(0.5f * (1.0f - sign * zr), -0.5f * sign * zi);
}

__kernel void hx1p_adreno_swarm_soa(
    __global const uint *formula, __global uint *slice,
    ulong seed, uint chain_offset, uint batch_count, uint stride, uint max_steps,
    uint variables, uint hard_count, uint row_count, uint literal_count, uint max_degree,
    ulong base_cost_lo, ulong base_cost_hi, uint previous_steps, uint target_steps)
{
    const uint lane = (uint)get_global_id(0);
    if (lane >= batch_count)
        return;

    const ulong global_chain = (ulong)chain_offset + lane;
    const __global uint *offsets = formula;
    const __global int *literals = (const __global int *)(offsets + row_count + 1);
    const __global uint *weights_lo = (const __global uint *)(literals + literal_count);
    const __global uint *weights_hi = weights_lo + row_count - hard_count;
    const __global float *soft_norm = (const __global float *)(weights_hi + row_count - hard_count);

    const __global int *reverse = (const __global int *)(slice + GUARD_WORDS);
    __global float *zr = (__global float *)(reverse + variables);
    const uint variable_cells = variables * stride;
    const uint hard_cells = hard_count * stride;
    const uint degree_cells = max_degree * stride;
    __global float *zi = zr + variable_cells;
    __global float *gr = zi + variable_cells;
    __global float *gi = gr + variable_cells;
    __global float *diagonal = gi + variable_cells;
    __global int *best_sign = (__global int *)(diagonal + variable_cells);
    __global float *best_phase = (__global float *)(best_sign + variable_cells);
    __global float *best_diagonal = best_phase + variable_cells;
    __global float *lam_r = best_diagonal + variable_cells;
    __global float *lam_i = lam_r + hard_cells;
    __global float *prefix_r = lam_i + hard_cells;
    __global float *prefix_i = prefix_r + degree_cells;
    __global uint *out = (__global uint *)(prefix_i + degree_cells);

    uint flags = 0, steps = 0, evaluations = 0, milestones = 0;
    ulong best_lo = 0, best_hi = 0;
    float rho = 8.0f, residual_at_32 = 0.0f, residual_at_40 = 0.0f, residual_at_48 = 0.0f;
    if (previous_steps == 0) {
        for (uint v = 0; v < variables; ++v) {
            const uint cell = v * stride + lane;
            zr[cell] = initial_value(seed, global_chain, 2UL * v);
            zi[cell] = 0.25f * initial_value(seed, global_chain, 2UL * v + 1UL);
            if (reverse[v] != 0 && (global_chain & 3UL) == 0) {
                zr[cell] = (float)reverse[v] * (0.80f + 0.10f * fabs(zr[cell]));
                flags |= REVERSE_USED;
            }
        }
        for (uint h = 0; h < hard_count; ++h) {
            lam_r[h * stride + lane] = 0.0f;
            lam_i[h * stride + lane] = 0.0f;
        }
    } else {
        if (out[14u * stride + lane] != previous_steps)
            return;
        flags = out[2u * stride + lane];
        out[14u * stride + lane] = target_steps;
        if (flags & (NONFINITE | STAGNATED_48))
            return;
        steps = out[0u * stride + lane];
        if (steps != previous_steps) {
            out[14u * stride + lane] = 0;
            return;
        }
        evaluations = out[1u * stride + lane];
        best_lo = ((ulong)out[4u * stride + lane] << 32) | out[3u * stride + lane];
        best_hi = ((ulong)out[6u * stride + lane] << 32) | out[5u * stride + lane];
        milestones = out[9u * stride + lane];
        residual_at_32 = as_float(out[10u * stride + lane]);
        residual_at_40 = as_float(out[11u * stride + lane]);
        residual_at_48 = as_float(out[12u * stride + lane]);
        rho = as_float(out[13u * stride + lane]);
    }
    const float tau_base = 0.25f * (float)((global_chain & 3UL) + 1UL);
    while (steps < target_steps) {
        const float progress = (float)steps / (float)max(1u, max_steps - 1u);
        const float tau = fma(1.0f - tau_base, progress, tau_base);
        const float gamma = fma(1.50f * progress, progress, 0.05f);
        for (uint v = 0; v < variables; ++v) {
            const uint cell = v * stride + lane;
            gr[cell] = 0.0f;
            gi[cell] = 0.0f;
            diagonal[cell] = 0.15f;
        }

        float max_hard_r2 = 0.0f;
        for (uint row = 0; row < row_count; ++row) {
            const uint begin = offsets[row];
            const uint degree = offsets[row + 1] - begin;
            float2 prefix = (float2)(1.0f, 0.0f);
            for (uint j = 0; j < degree; ++j) {
                prefix_r[j * stride + lane] = prefix.x;
                prefix_i[j * stride + lane] = prefix.y;
                const int literal = literals[begin + j];
                const uint cell = (abs(literal) - 1u) * stride + lane;
                prefix = complex_mul(prefix, literal_factor(zr[cell], zi[cell], literal));
            }
            const float r2 = fma(prefix.x, prefix.x, prefix.y * prefix.y);
            const bool hard = row < hard_count;
            float weight;
            float2 effective;
            if (hard) {
                const uint multiplier = row * stride + lane;
                max_hard_r2 = fmax(max_hard_r2, r2);
                weight = rho;
                effective = fma((float2)(rho, rho), prefix,
                                (float2)(lam_r[multiplier], lam_i[multiplier]));
            } else {
                const float soft_scale = progress < 0.25f ? 0.10f : 1.0f;
                weight = soft_scale * pow(fmax(soft_norm[row - hard_count], 1e-12f), tau) *
                         rsqrt(1.0f + 4.0f * r2);
                effective = weight * prefix;
            }
            if (!isfinite(r2) || !isfinite(effective.x) || !isfinite(effective.y)) {
                flags |= NONFINITE;
                break;
            }
            float2 suffix = (float2)(1.0f, 0.0f);
            for (uint j = degree; j != 0;) {
                --j;
                const int literal = literals[begin + j];
                const uint cell = (abs(literal) - 1u) * stride + lane;
                const float sign = literal > 0 ? 1.0f : -1.0f;
                const float2 before = (float2)(prefix_r[j * stride + lane], prefix_i[j * stride + lane]);
                const float2 derivative = (-0.5f * sign) * complex_mul(before, suffix);
                const float2 gradient = complex_mul((float2)(derivative.x, -derivative.y), effective);
                gr[cell] += gradient.x;
                gi[cell] += gradient.y;
                diagonal[cell] = fma(weight, fma(derivative.x, derivative.x, derivative.y * derivative.y)
                    + (hard ? 0.0f : 0.20f * r2), diagonal[cell]);
                suffix = complex_mul(suffix, literal_factor(zr[cell], zi[cell], literal));
            }
        }
        for (uint v = 0; v < variables && !(flags & NONFINITE); ++v) {
            const uint cell = v * stride + lane;
            const float r = zr[cell], i = zi[cell];
            const float2 pin = (float2)(fma(r, r, -i * i) - 1.0f, 2.0f * r * i);
            const float2 gradient = (float2)(gr[cell], gi[cell]) +
                gamma * complex_mul((float2)(2.0f * r, -2.0f * i), pin);
            const float hii = fma(4.0f * gamma, fma(r, r, i * i), diagonal[cell]);
            const float next_r = r - gradient.x / hii;
            const float next_i = i - gradient.y / hii;
            if (!isfinite(next_r) || !isfinite(next_i) || !isfinite(hii) || hii <= 0.0f) {
                flags |= NONFINITE;
                break;
            }
            zr[cell] = clamp(next_r, -1.5f, 1.5f);
            zi[cell] = clamp(next_i, -0.75f, 0.75f);
            diagonal[cell] = hii;
        }
        ++steps;
        if (flags & NONFINITE)
            break;
        if ((steps & 7u) != 0 && steps != max_steps)
            continue;

        ++evaluations;
        bool feasible = true;
        ulong cost_lo = base_cost_lo, cost_hi = base_cost_hi;
        for (uint row = 0; row < row_count; ++row) {
            bool satisfied = false;
            for (uint j = offsets[row]; j < offsets[row + 1]; ++j) {
                const int literal = literals[j];
                const float value = zr[(abs(literal) - 1u) * stride + lane];
                if ((value >= 0.0f) == (literal > 0)) {
                    satisfied = true;
                    break;
                }
            }
            if (satisfied)
                continue;
            if (row < hard_count) {
                feasible = false;
                break;
            }
            const uint w = row - hard_count;
            const ulong weight = ((ulong)weights_hi[w] << 32) | weights_lo[w];
            const ulong old = cost_lo;
            cost_lo += weight;
            cost_hi += cost_lo < old ? 1UL : 0UL;
        }
        if (feasible && (!(flags & HAS_WITNESS) || cost_hi < best_hi ||
                         (cost_hi == best_hi && cost_lo < best_lo))) {
            flags |= HAS_WITNESS;
            best_lo = cost_lo;
            best_hi = cost_hi;
            for (uint v = 0; v < variables; ++v) {
                const uint cell = v * stride + lane;
                best_sign[cell] = zr[cell] >= 0.0f ? 1 : -1;
                best_phase[cell] = fmin(1.0f, fabs(zr[cell]));
                best_diagonal[cell] = diagonal[cell];
            }
        }
        /* Archive the hard residual used by the decision before this step's primal update. */
        if (steps == 32u) {
            milestones |= BASELINE_32;
            residual_at_32 = max_hard_r2;
        } else if (steps == 40u) {
            milestones |= CHECK_40;
            residual_at_40 = max_hard_r2;
            if (max_hard_r2 > 1e-4f && max_hard_r2 > 0.95f * residual_at_32)
                milestones |= STRIKE_40;
        } else if (steps == 48u) {
            milestones |= CHECK_48;
            residual_at_48 = max_hard_r2;
            if ((milestones & STRIKE_40) && max_hard_r2 > 1e-4f &&
                max_hard_r2 > 0.95f * residual_at_40) {
                milestones |= STRIKE_48;
                flags |= STAGNATED_48;
                break;
            }
        }
        for (uint row = 0; row < hard_count; ++row) {
            float2 residual = (float2)(1.0f, 0.0f);
            for (uint j = offsets[row]; j < offsets[row + 1]; ++j) {
                const int literal = literals[j];
                const uint cell = (abs(literal) - 1u) * stride + lane;
                residual = complex_mul(residual, literal_factor(zr[cell], zi[cell], literal));
            }
            const uint cell = row * stride + lane;
            float2 next = fma((float2)(rho, rho), residual, (float2)(lam_r[cell], lam_i[cell]));
            const float magnitude = length(next);
            if (!isfinite(magnitude)) {
                flags |= NONFINITE;
                break;
            }
            if (magnitude > 1e4f)
                next *= 1e4f / magnitude;
            lam_r[cell] = next.x;
            lam_i[cell] = next.y;
        }
        if (flags & NONFINITE)
            break;
        if (max_hard_r2 > 1e-4f)
            rho = fmin(512.0f, rho * 1.5f);
    }

    out[0u * stride + lane] = steps;
    out[1u * stride + lane] = evaluations;
    out[2u * stride + lane] = flags;
    out[3u * stride + lane] = (uint)best_lo;
    out[4u * stride + lane] = (uint)(best_lo >> 32);
    out[5u * stride + lane] = (uint)best_hi;
    out[6u * stride + lane] = (uint)(best_hi >> 32);
    const ulong check_bits = chain_bits(seed, global_chain, 9UL);
    out[7u * stride + lane] = (uint)check_bits;
    out[8u * stride + lane] = (uint)(check_bits >> 32);
    out[9u * stride + lane] = milestones;
    out[10u * stride + lane] = as_uint(residual_at_32);
    out[11u * stride + lane] = as_uint(residual_at_40);
    out[12u * stride + lane] = as_uint(residual_at_48);
    out[13u * stride + lane] = as_uint(rho);
    out[14u * stride + lane] = target_steps;
}
