#include "hx1p_cpu.h"

int wmain(int argc, wchar_t **argv)
{
    if (argc != 2) {
        fputs("usage: hx1p_cpu.exe <instance.wcnf>\n", stderr);
        return 2;
    }
    hx1p_arena_t arena;
    hx1p_wcnf_t formula;
    if (!hx1p_arena_init(&arena, HX1P_ARENA_LIMIT)) {
        fputs("s UNKNOWN\n", stdout);
        return HX1P_UNKNOWN;
    }
    hx1p_result_t loaded = hx1p_wcnf_load(argv[1], &arena, &formula);
    if (loaded != HX1P_OK) {
        hx1p_arena_destroy(&arena);
        fputs("s UNKNOWN\n", stdout);
        return loaded == HX1P_LIMIT ? HX1P_UNKNOWN : 2;
    }
    int8_t *model = hx1p_arena_alloc(&arena, (size_t)formula.variables + 1, 1, 1);
    hx1p_search_result_t result = {0};
    if (model != NULL) {
        result = hx1p_cpu_solve(&formula, &arena, model);
    }
    if (!hx1p_arena_ok(&arena)) {
        hx1p_arena_destroy(&arena);
        return 2;
    }
    if (result.status == HX1P_OPTIMUM || result.status == HX1P_FEASIBLE) {
        hx1p_u128_t actual;
        if (!hx1p_exact_witness(&formula, model, &actual) || hx1p_cost_cmp(actual, result.cost) != 0) {
            hx1p_arena_destroy(&arena);
            return 2;
        }
        char cost[40];
        hx1p_cost_format(actual, cost);
        printf("o %s\ns %s\nv ", cost, result.status == HX1P_OPTIMUM ? "OPTIMUM FOUND" : "SATISFIABLE");
        if (formula.variables == 0) {
            putchar('0');
        }
        for (uint32_t v = 1; v <= formula.variables; ++v) {
            putchar(model[v] > 0 ? '1' : '0');
        }
        putchar('\n');
    } else {
        printf("s %s\n", result.status == HX1P_UNSAT ? "UNSATISFIABLE" : "UNKNOWN");
    }
    if (result.resource_limit) {
        fputs("c exact search stopped at its resource bound\n", stdout);
    }
    hx1p_arena_destroy(&arena);
    return result.status;
}
