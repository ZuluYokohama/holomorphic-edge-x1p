/* Experiment adapter. The original CPU solver, GPU host and kernel are linked unchanged. */
#include "hx1p_cpu.h"
#include "hx1p_gate1_adreno.h"

#include <errno.h>
#include <inttypes.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    int8_t *seed;
    size_t bytes;
    hx1p_u128_t cost;
    uint64_t deadline;
    bool consumed;
} context_t;

static bool incumbent(void *opaque, int8_t *out, hx1p_u128_t *cost)
{
    context_t *ctx = opaque;
    if (ctx->seed == NULL) return false;
    memcpy(out, ctx->seed, ctx->bytes);
    *cost = ctx->cost;
    return true;
}

static bool cpu_seed(void *opaque, int8_t *out, hx1p_u128_t *cost)
{
    context_t *ctx = opaque;
    if (ctx->consumed) return false;
    ctx->consumed = true;
    return incumbent(opaque, out, cost);
}

static bool stop(void *opaque)
{
    context_t *ctx = opaque;
    return hx1p_now_ticks() >= ctx->deadline;
}

static bool parse_u64(const char *arg, uint64_t *out)
{
    char *end;
    errno = 0;
    unsigned long long value = strtoull(arg, &end, 10);
    if (arg[0] < '0' || arg[0] > '9' || *end || errno) return false;
    *out = (uint64_t)value;
    return true;
}

int main(int argc, char **argv)
{
    uint64_t rng_seed;
    context_t ctx = {0};
    if (argc != 7 || (strcmp(argv[1], "gpu") && strcmp(argv[1], "cpu")) ||
        !parse_u64(argv[5], &ctx.deadline) || !parse_u64(argv[6], &rng_seed)) return 2;

    hx1p_arena_t arena;
    if (!hx1p_arena_init(&arena, strcmp(argv[1], "gpu") == 0 ? HX1P_ARENA_LIMIT / 2 : HX1P_ARENA_LIMIT)) return 1;
    hx1p_wcnf_t formula;
    if (hx1p_wcnf_load(argv[2], &arena, &formula) != HX1P_OK) return 1;
    ctx.bytes = (size_t)formula.variables + 1;
    int8_t *answer = hx1p_arena_alloc(&arena, ctx.bytes, 1, 8);
    if (!answer) return 1;
    if (strcmp(argv[3], "-") != 0) {
        ctx.seed = hx1p_arena_alloc(&arena, ctx.bytes, 1, 8);
        FILE *input = fopen(argv[3], "rb");
        hx1p_u128_t actual;
        if (!ctx.seed || !input || !hx1p_witness_log(input, formula.variables, ctx.seed, &ctx.cost) ||
            !hx1p_exact_witness(&formula, ctx.seed, &actual) || hx1p_cost_cmp(ctx.cost, actual) ||
            fclose(input)) return 1;
    }

    hx1p_u128_t cost = {0};
    bool found;
    if (strcmp(argv[1], "cpu") == 0) {
        hx1p_search_hooks_t opts = {
            .seed = rng_seed, .stop = stop, .incumbent = cpu_seed, .context = &ctx, .max_learned = 65536
        };
        hx1p_search_result_t result = hx1p_cpu_solve_hooked(&formula, &arena, answer, &opts);
        found = result.status == HX1P_FEASIBLE || result.status == HX1P_OPTIMUM;
        cost = result.cost;
        printf("{\"decisions\":%" PRIu64 ",\"conflicts\":%" PRIu64 ",\"status\":%d,"
               "\"resource_limit\":%s,", result.decisions, result.conflicts, result.status,
               result.resource_limit ? "true" : "false");
    } else {
        hx1p_adreno_options_t opts = {
            .seed = rng_seed, .chains = 8, .batch_stride = 8, .max_steps = 192,
            .shard_steps = 16, .continuous = true, .deadline_qpc = ctx.deadline,
            .reverse = ctx.seed ? incumbent : NULL, .context = &ctx
        };
        hx1p_adreno_result_t result;
        hx1p_result_t status = hx1p_adreno_solve(&formula, &arena, argv[4], &opts, answer, &result);
        if (status != HX1P_OK || !result.guard_intact || !result.finite || !result.ordering_verified) {
            fprintf(stderr, "GPU status=%d stage=%s cl=%d guards=%d finite=%d ordering=%d\n",
                    status, result.stage, result.opencl_status, result.guard_intact, result.finite, result.ordering_verified);
            return 1;
        }
        found = result.found;
        cost = result.cost;
        printf("{\"dispatches\":%u,\"chains\":%u,\"partial_batches\":%u,"
               "\"host_verified\":%u,\"seed_accepted\":%u,\"seeded_chains\":%u,"
               "\"empty_assignments\":%u,\"stagnated_at_48\":%u,\"winner_chain\":%" PRIu64 ",",
               result.dispatches, result.chains_completed, result.partial_batches, result.host_verified,
               result.reverse_accepted, result.reverse_used, result.zero_device_assignments,
               result.stagnated_at_48, result.chain_id);
    }
    if (found) {
        hx1p_u128_t actual;
        if (!hx1p_exact_witness(&formula, answer, &actual) || hx1p_cost_cmp(actual, cost)) return 1;
        char decimal[40];
        hx1p_cost_format(cost, decimal);
        printf("\"candidate\":{\"cost\":\"%s\",\"bits\":\"", decimal);
        for (uint32_t i = 1; i <= formula.variables; ++i) putchar(answer[i] > 0 ? '1' : '0');
        fputs("\"}}\n", stdout);
    } else {
        fputs("\"candidate\":null}\n", stdout);
    }
    bool ok = hx1p_arena_ok(&arena);
    hx1p_arena_destroy(&arena);
    return ok ? 0 : 1;
}
