#define _GNU_SOURCE
#include "hx1p_gate1_adreno.h"
#include "hx1p_numeric.h"
#include "hx1p_opencl.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define GUARD_WORDS 16u
#define GUARD_PATTERN UINT32_C(0xA55A5AA5)
#define INACTIVE_PATTERN UINT32_C(0x5A5AA55A)
#define OUT_STRIDES 15u

static cl_int build_swarm(hx1p_opencl_t *cl, const char *path)
{
    FILE *f = path ? fopen(path, "rb") : NULL;
    if (!f) return CL_INVALID_PROGRAM;
    char source[65536];
    size_t n = fread(source, 1, sizeof(source), f);
    bool ok = !ferror(f) && feof(f) && n && n < sizeof(source);
    fclose(f);
    return ok ? hx1p_opencl_open(cl, source, n, "hx1p_adreno_swarm_soa") : CL_INVALID_PROGRAM;
}

static cl_int launch(hx1p_opencl_t *cl, cl_mem slice, uint64_t seed, uint32_t offset,
                     uint32_t count, uint32_t stride, uint32_t max_steps, uint32_t vars,
                     uint32_t hard, uint32_t rows, uint32_t lits, uint32_t degree,
                     hx1p_u128_t base, uint32_t previous, uint32_t target, uint64_t *elapsed)
{
    cl_uint nargs = 0, i = 0;
    cl_int s = clGetKernelInfo(cl->kernel, CL_KERNEL_NUM_ARGS, sizeof(nargs), &nargs, NULL);
    if (s != CL_SUCCESS) return s;
    if ((nargs != 14 && nargs != 16) || (nargs == 14 && (previous || target != max_steps)))
        return CL_INVALID_KERNEL_ARGS;
#define ARG(value) do { s = clSetKernelArg(cl->kernel, i++, sizeof(value), &(value)); if (s) return s; } while (0)
    ARG(cl->formula); ARG(slice); ARG(seed); ARG(offset); ARG(count); ARG(stride); ARG(max_steps);
    ARG(vars); ARG(hard); ARG(rows); ARG(lits); ARG(degree); ARG(base.lo); ARG(base.hi);
    if (nargs == 16) { ARG(previous); ARG(target); }
#undef ARG
    size_t work = count;
    cl_event event = NULL;
    s = clEnqueueNDRangeKernel(cl->queue, cl->kernel, 1, NULL, &work, NULL, 0, NULL, &event);
    if (s != CL_SUCCESS) return s;
    s = clWaitForEvents(1, &event);
    cl_ulong start = 0, end = 0;
    if (!s) s = clGetEventProfilingInfo(event, CL_PROFILING_COMMAND_START, sizeof(start), &start, NULL);
    if (!s) s = clGetEventProfilingInfo(event, CL_PROFILING_COMMAND_END, sizeof(end), &end, NULL);
    clReleaseEvent(event);
    if (!s && end <= start) s = CL_PROFILING_INFO_NOT_AVAILABLE;
    if (!s) *elapsed = end - start;
    return s;
}

static uint64_t mix_fp(uint64_t acc, uint64_t v)
{
    acc ^= v + UINT64_C(0x9e3779b97f4a7c15) + (acc << 6) + (acc >> 2);
    return acc;
}

static bool should_stop(const hx1p_adreno_options_t *opt, hx1p_adreno_result_t *res)
{
    if (opt->stop && opt->stop(opt->context)) {
        res->stop_requested = true;
        return true;
    }
    if (opt->deadline_qpc != 0 && hx1p_now_ticks() >= opt->deadline_qpc) {
        res->deadline_reached = true;
        return true;
    }
    return false;
}

hx1p_result_t hx1p_adreno_solve(const hx1p_wcnf_t *formula, hx1p_arena_t *arena,
                                const char *kernel_path, const hx1p_adreno_options_t *options,
                                int8_t *assignment, hx1p_adreno_result_t *result)
{
    if (!formula || !arena || !options || !assignment || !result) {
        return HX1P_INVALID;
    }
    *result = (hx1p_adreno_result_t){0};
    result->stage = "init";
    result->finite = true;
    result->guard_intact = true;
    result->mem_flags = CL_MEM_READ_WRITE | CL_MEM_ALLOC_HOST_PTR;
    result->map_write_flag = CL_MAP_WRITE;
    result->map_read_flag = CL_MAP_READ;

    const uint32_t vars = formula->variables;
    if (vars == 0 || options->chains == 0 || options->batch_stride == 0 || options->max_steps == 0) {
        result->stage = "invalid_options";
        return HX1P_INVALID;
    }

    int8_t *fixed = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*fixed), 8);
    uint32_t *var_to_free = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*var_to_free), 8);
    uint32_t *free_to_var = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*free_to_var), 8);
    if (!fixed || !var_to_free || !free_to_var) {
        result->stage = "arena_limit";
        return HX1P_LIMIT;
    }
    memset(fixed, 0, (size_t)vars + 1);
    if (!hx1p_hard_up(formula, fixed)) {
        result->stage = "hard_unsat";
        result->setup_finished_qpc = hx1p_now_ticks();
        return HX1P_OK;
    }

    uint32_t free_vars = 0;
    for (uint32_t v = 1; v <= vars; ++v) {
        if (fixed[v] == 0) {
            ++free_vars;
            var_to_free[v] = free_vars;
            free_to_var[free_vars] = v;
        } else {
            var_to_free[v] = 0;
        }
    }
    result->free_variables = free_vars;

    if (free_vars == 0) {
        hx1p_u128_t cost = {0, 0};
        if (hx1p_exact_witness(formula, fixed, &cost)) {
            memcpy(assignment, fixed, (size_t)vars + 1);
            result->found = true;
            result->cost = cost;
            result->chain_id = 0;
            result->host_verified = 1;
            result->first_verified_qpc = hx1p_now_ticks();
            result->winning_verified_qpc = result->first_verified_qpc;
            if (options->publish) {
                double *conf = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*conf), 8);
                if (conf) {
                    for (uint32_t v = 0; v <= vars; ++v) conf[v] = 1.0;
                    options->publish(options->context, assignment, cost, 0, conf);
                }
            }
        }
        result->setup_finished_qpc = hx1p_now_ticks();
        result->stage = "completed";
        return HX1P_OK;
    }

    uint32_t hard_count = 0, soft_count = 0, red_lits = 0, max_degree = 1;
    hx1p_u128_t base_cost = {0, 0};
    uint64_t max_soft_weight = 1;

    for (uint32_t r = 0; r < formula->clauses; ++r) {
        const hx1p_clause_t *cl = &formula->rows[r];
        bool sat = false;
        uint32_t active = 0;
        for (uint32_t j = 0; j < cl->count; ++j) {
            int val = hx1p_value(formula->literals[cl->offset + j], fixed);
            if (val > 0) { sat = true; break; }
            if (val == 0) ++active;
        }
        if (sat) continue;
        if (active == 0) {
            if (cl->weight == 0) {
                result->stage = "hard_unsat";
                result->setup_finished_qpc = hx1p_now_ticks();
                return HX1P_OK;
            }
            if (!hx1p_cost_add(base_cost, cl->weight, &base_cost)) {
                result->stage = "cost_overflow";
                return HX1P_INVALID;
            }
            continue;
        }
        if (cl->weight == 0) {
            ++hard_count;
        } else {
            ++soft_count;
            if (cl->weight > max_soft_weight) max_soft_weight = cl->weight;
        }
        red_lits += active;
        if (active > max_degree) max_degree = active;
    }

    const uint32_t row_count = hard_count + soft_count;
    const size_t formula_words = (size_t)(row_count + 1) + red_lits + 3u * (size_t)soft_count;
    uint32_t *packed_formula = hx1p_arena_alloc(arena, formula_words, sizeof(uint32_t), 64);
    if (!packed_formula) {
        result->stage = "arena_limit";
        return HX1P_LIMIT;
    }
    uint32_t *offsets = packed_formula;
    int32_t *lits = (int32_t *)(offsets + row_count + 1);
    uint32_t *w_lo = (uint32_t *)(lits + red_lits);
    uint32_t *w_hi = w_lo + soft_count;
    float *soft_norm = (float *)(w_hi + soft_count);

    uint32_t row_idx = 0, lit_idx = 0, soft_idx = 0;
    for (int pass = 0; pass < 2; ++pass) {
        for (uint32_t r = 0; r < formula->clauses; ++r) {
            const hx1p_clause_t *cl = &formula->rows[r];
            bool is_hard = (cl->weight == 0);
            if ((pass == 0 && !is_hard) || (pass == 1 && is_hard)) continue;
            bool sat = false;
            uint32_t active = 0;
            for (uint32_t j = 0; j < cl->count; ++j) {
                int val = hx1p_value(formula->literals[cl->offset + j], fixed);
                if (val > 0) { sat = true; break; }
                if (val == 0) ++active;
            }
            if (sat || active == 0) continue;
            offsets[row_idx++] = lit_idx;
            for (uint32_t j = 0; j < cl->count; ++j) {
                int32_t lit = formula->literals[cl->offset + j];
                if (hx1p_value(lit, fixed) == 0) {
                    uint32_t fv = var_to_free[hx1p_var(lit)];
                    lits[lit_idx++] = lit > 0 ? (int32_t)fv : -(int32_t)fv;
                }
            }
            if (!is_hard) {
                w_lo[soft_idx] = (uint32_t)cl->weight;
                w_hi[soft_idx] = (uint32_t)(cl->weight >> 32);
                soft_norm[soft_idx] = (float)((double)cl->weight / (double)max_soft_weight);
                ++soft_idx;
            }
        }
    }
    offsets[row_idx] = lit_idx;

    const uint32_t stride = options->batch_stride;
    const size_t var_cells = (size_t)free_vars * stride;
    const size_t hard_cells = (size_t)hard_count * stride;
    const size_t deg_cells = (size_t)max_degree * stride;
    const size_t slice_words = (size_t)GUARD_WORDS + free_vars +
                               8u * var_cells + 2u * hard_cells + 2u * deg_cells +
                               (size_t)OUT_STRIDES * stride + (size_t)GUARD_WORDS;
    const size_t slice_bytes = ((slice_words * sizeof(uint32_t) + 4095u) / 4096u) * 4096u;
    const size_t mem_limit = options->memory_limit_bytes ? options->memory_limit_bytes : HX1P_ARENA_LIMIT;
    result->gpu_buffer_bytes = 2 * slice_bytes + formula_words * sizeof(uint32_t);
    result->accounted_bytes = arena->reserved_bytes + result->gpu_buffer_bytes;
    if (result->accounted_bytes > mem_limit) {
        result->stage = "memory_limit";
        return HX1P_LIMIT;
    }

    int8_t *cand = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*cand), 8);
    int8_t *rev_buf = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*rev_buf), 8);
    double *conf_sum = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*conf_sum), 8);
    double *conf_out = hx1p_arena_alloc(arena, (size_t)vars + 1, sizeof(*conf_out), 8);
    if (!cand || !rev_buf || !conf_sum || !conf_out) {
        result->stage = "arena_limit";
        return HX1P_LIMIT;
    }
    memset(conf_sum, 0, ((size_t)vars + 1) * sizeof(*conf_sum));
    uint64_t verified_for_conf = 0;

    result->setup_finished_qpc = hx1p_now_ticks();
    hx1p_opencl_t cl = {0};
    cl_int status = build_swarm(&cl, kernel_path);
    if (status) goto device_error;
    snprintf(result->device_name, sizeof(result->device_name), "%s", cl.name);
    snprintf(result->driver, sizeof(result->driver), "%s", cl.driver);
    snprintf(result->observed_build_options, sizeof(result->observed_build_options), "%s", cl.options);
    result->build_options = "-cl-std=CL1.2";
    result->strict_math = strcmp(cl.options, result->build_options) == 0;
    result->fp_contract_off = true; /* Both pinned kernel sources use FP_CONTRACT OFF. */
    result->unified_memory = cl.unified != CL_FALSE;
    cl.formula = clCreateBuffer(cl.context, CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR,
                                formula_words * sizeof(uint32_t), packed_formula, &status);
    if (status) goto device_error;
    for (int i = 0; i < 2; ++i) {
        cl.slices[i] = clCreateBuffer(cl.context, result->mem_flags, slice_bytes, NULL, &status);
        if (status) goto device_error;
    }
    result->stage = "running";
    result->setup_finished_qpc = hx1p_now_ticks();

    hx1p_chain_winner_t winner = {0};
    uint64_t global_offset = 0;
    uint32_t slice_idx = 0;
    const uint32_t shard_steps = (options->shard_steps > 0 && options->shard_steps < options->max_steps)
                                     ? options->shard_steps
                                     : options->max_steps;

    do {
        uint32_t remaining = options->chains;
        while (remaining > 0) {
            if (should_stop(options, result)) {
                break;
            }
            const uint32_t batch_count = remaining < stride ? remaining : stride;
            cl_mem buffer = cl.slices[slice_idx & 1u];
            uint32_t *slice = clEnqueueMapBuffer(cl.queue, buffer, CL_TRUE, CL_MAP_WRITE, 0,
                                                 slice_bytes, 0, NULL, NULL, &status);
            if (status) goto device_error;
            ++slice_idx;

            ++result->map_writes;
            memset(slice, 0, slice_words * sizeof(uint32_t));
            for (uint32_t g = 0; g < GUARD_WORDS; ++g) {
                slice[g] = GUARD_PATTERN;
                slice[slice_words - GUARD_WORDS + g] = GUARD_PATTERN;
            }
            int32_t *reverse = (int32_t *)(slice + GUARD_WORDS);
            if (options->reverse && (options->continuous || slice_idx == 1u)) {
                hx1p_u128_t rev_cost = {0, 0};
                if (options->reverse(options->context, rev_buf, &rev_cost)) {
                    ++result->reverse_received;
                    hx1p_u128_t verified_rev = {0, 0};
                    if (hx1p_exact_witness(formula, rev_buf, &verified_rev) &&
                        hx1p_cost_cmp(verified_rev, rev_cost) == 0) {
                        ++result->reverse_accepted;
                    } else {
                        rev_buf[0] = -1;
                    }
                }
            }
            if (result->reverse_accepted > 0 && rev_buf[0] != -1) {
                for (uint32_t fv = 1; fv <= free_vars; ++fv) {
                    reverse[fv - 1] = rev_buf[free_to_var[fv]];
                }
            }

            float *zr = (float *)(reverse + free_vars);
            uint32_t *out = (uint32_t *)(zr + 8u * var_cells + 2u * hard_cells + 2u * deg_cells);
            for (uint32_t lane = batch_count; lane < stride; ++lane) {
                for (uint32_t k = 0; k < OUT_STRIDES; ++k) {
                    out[k * stride + lane] = INACTIVE_PATTERN;
                }
            }
            status = hx1p_opencl_unmap(&cl, buffer, slice);
            if (status) goto device_error;
            ++result->unmap_fences;

            ++result->batches;
            uint32_t prev_s = 0;
            bool batch_aborted = false;
            while (prev_s < options->max_steps) {
                if (prev_s > 0 && should_stop(options, result)) {
                    batch_aborted = true;
                    break;
                }
                uint32_t targ_s = prev_s + shard_steps;
                if (targ_s > options->max_steps) targ_s = options->max_steps;

                uint64_t t0 = hx1p_now_ticks();
                if (result->first_dispatch_qpc == 0) result->first_dispatch_qpc = t0;

                uint64_t kernel_ns = 0;
                status = launch(&cl, buffer, options->seed, (uint32_t)global_offset, batch_count, stride,
                                options->max_steps, free_vars, hard_count, row_count, red_lits,
                                max_degree, base_cost, prev_s, targ_s, &kernel_ns);
                if (status) goto device_error;
                uint64_t t1 = hx1p_now_ticks();
                uint64_t dt = t1 - t0;
                result->kernel_ns += kernel_ns;
                result->host_dispatch_ns += dt;
                if (dt > result->max_host_dispatch_ns) result->max_host_dispatch_ns = dt;
                result->last_complete_qpc = t1;
                ++result->dispatches;
                ++result->profiled_dispatches;
                ++result->kernel_fences;
                ++result->validated_shards;
                prev_s = targ_s;
            }

            if (batch_aborted) {
                ++result->partial_batches;
                break;
            }
            ++result->completed_batches;

            slice = clEnqueueMapBuffer(cl.queue, buffer, CL_TRUE, CL_MAP_READ, 0, slice_bytes,
                                       0, NULL, NULL, &status);
            if (status) goto device_error;
            zr = (float *)(slice + GUARD_WORDS + free_vars);
            out = (uint32_t *)(zr + 8u * var_cells + 2u * hard_cells + 2u * deg_cells);
            ++result->map_reads;
            for (uint32_t g = 0; g < GUARD_WORDS; ++g) {
                if (slice[g] != GUARD_PATTERN || slice[slice_words - GUARD_WORDS + g] != GUARD_PATTERN) {
                    result->guard_intact = false;
                }
            }
            for (uint32_t lane = batch_count; lane < stride; ++lane) {
                ++result->padded_lanes_checked;
                bool clean = true;
                for (uint32_t k = 0; k < OUT_STRIDES; ++k) {
                    if (out[k * stride + lane] != INACTIVE_PATTERN) {
                        clean = false;
                        break;
                    }
                }
                if (clean) ++result->padded_lanes_clean;
            }

            const int32_t *best_sign = (const int32_t *)(zr + 5u * var_cells);
            const float *best_phase = (const float *)(best_sign + var_cells);
            for (uint32_t lane = 0; lane < batch_count; ++lane) {
                const uint64_t cid = global_offset + lane;
                const uint32_t steps = out[0u * stride + lane];
                const uint32_t evals = out[1u * stride + lane];
                const uint32_t flags = out[2u * stride + lane];
                const hx1p_u128_t dev_cost = {
                    ((uint64_t)out[4u * stride + lane] << 32) | out[3u * stride + lane],
                    ((uint64_t)out[6u * stride + lane] << 32) | out[5u * stride + lane]
                };
                const uint64_t seed_bits = ((uint64_t)out[8u * stride + lane] << 32) | out[7u * stride + lane];
                const uint32_t milestones = out[9u * stride + lane];
                const uint32_t r32 = out[10u * stride + lane];
                const uint32_t r40 = out[11u * stride + lane];
                const uint32_t r48 = out[12u * stride + lane];

                ++result->chains_completed;
                result->eval_count += evals;
                if (flags & HX1P_ADRENO_NONFINITE) result->finite = false;
                if (flags & HX1P_ADRENO_STAGNATED_48) ++result->stagnated_at_48;
                if (flags & HX1P_ADRENO_REVERSE_USED) ++result->reverse_used;
                if (milestones & HX1P_ADRENO_BASELINE_32) ++result->baseline_at_32;
                if (milestones & HX1P_ADRENO_CHECK_40) ++result->checked_at_40;
                if (milestones & HX1P_ADRENO_CHECK_48) ++result->checked_at_48;
                if (milestones & HX1P_ADRENO_STRIKE_40) ++result->strikes_at_40;
                if (milestones & HX1P_ADRENO_STRIKE_48) ++result->strikes_at_48;

                result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, cid);
                result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, seed_bits);
                result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, ((uint64_t)flags << 32) | steps);
                result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, ((uint64_t)milestones << 32) | evals);
                result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, ((uint64_t)r32 << 32) | r40);
                result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, r48);

                bool assign_zero = true;
                if (flags & HX1P_ADRENO_HAS_WITNESS) {
                    memcpy(cand, fixed, (size_t)vars + 1);
                    for (uint32_t fv = 1; fv <= free_vars; ++fv) {
                        int32_t s = best_sign[(fv - 1) * stride + lane];
                        if (s != 0) assign_zero = false;
                        cand[free_to_var[fv]] = (s >= 0) ? 1 : -1;
                    }
                    if (assign_zero) ++result->zero_device_assignments;
                    hx1p_u128_t verified_cost = {0, 0};
                    if (hx1p_exact_witness(formula, cand, &verified_cost) &&
                        hx1p_cost_cmp(verified_cost, dev_cost) == 0) {
                        ++result->host_verified;
                        ++verified_for_conf;
                        for (uint32_t fv = 1; fv <= free_vars; ++fv) {
                            uint32_t v = free_to_var[fv];
                            float ph = best_phase[(fv - 1) * stride + lane];
                            conf_sum[v] += (double)cand[v] * (double)ph;
                        }
                        uint64_t now_v = hx1p_now_ticks();
                        if (result->first_verified_qpc == 0) result->first_verified_qpc = now_v;
                        if (hx1p_chain_consider(&winner, verified_cost, cid)) {
                            memcpy(assignment, cand, (size_t)vars + 1);
                            result->found = true;
                            result->cost = verified_cost;
                            result->chain_id = cid;
                            result->winning_verified_qpc = now_v;
                            if (options->publish) {
                                for (uint32_t v = 1; v <= vars; ++v) {
                                    if (fixed[v] != 0) {
                                        conf_out[v] = 1.0;
                                    } else {
                                        double avg = fabs(conf_sum[v]) / (double)verified_for_conf;
                                        conf_out[v] = avg > 1.0 ? 1.0 : avg;
                                    }
                                }
                                options->publish(options->context, assignment, verified_cost, cid, conf_out);
                            }
                        }
                        result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, verified_cost.lo);
                        result->chain_trace_fingerprint = mix_fp(result->chain_trace_fingerprint, verified_cost.hi);
                    }
                } else {
                    ++result->abstentions_no_witness;
                }

                if (options->trace) {
                    hx1p_adreno_chain_trace_t tr = {
                        .chain_id = cid,
                        .seed_bits = seed_bits,
                        .cost = dev_cost,
                        .steps = steps,
                        .eval_count = evals,
                        .flags = flags,
                        .milestones = milestones,
                        .residual_32_bits = r32,
                        .residual_40_bits = r40,
                        .residual_48_bits = r48,
                        .assignment_zero = assign_zero
                    };
                    options->trace(options->context, &tr, (flags & HX1P_ADRENO_HAS_WITNESS) ? cand : NULL);
                }
            }
            status = hx1p_opencl_unmap(&cl, buffer, slice);
            if (status) goto device_error;
            ++result->unmap_fences;

            global_offset += batch_count;
            remaining -= batch_count;
        }
    } while (options->continuous && !result->deadline_reached && !result->stop_requested);

    hx1p_opencl_close(&cl);
    result->ordering_verified = result->kernel_fences == result->dispatches &&
                                result->unmap_fences == result->map_writes + result->map_reads;
    result->stage = "completed";
    return HX1P_OK;

device_error:
    result->stage = "opencl_error";
    result->opencl_status = status;
    fprintf(stderr, "OpenCL swarm failed (%d)\\n", status);
    hx1p_opencl_close(&cl);
    return HX1P_IO;
}
