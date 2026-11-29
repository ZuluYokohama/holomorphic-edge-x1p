#define _GNU_SOURCE
#include "hx1p_wcnf.h"

#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static bool verify(const char *instance, const char *witness, hx1p_u128_t *actual, size_t *high_water)
{
    hx1p_arena_t arena;
    if (!hx1p_arena_init(&arena, HX1P_ARENA_LIMIT)) {
        return false;
    }
    hx1p_wcnf_t formula;
    bool ok = false;
    if (hx1p_wcnf_load(instance, &arena, &formula) == HX1P_OK) {
        int8_t *assignment = hx1p_arena_alloc(&arena, (size_t)formula.variables + 1, sizeof(*assignment), 1);
        FILE *file = NULL;
        if (assignment != NULL && (file = fopen(witness, "rb")) != NULL) {
            hx1p_u128_t claimed;
            ok = hx1p_witness_log(file, formula.variables, assignment, &claimed) &&
                 hx1p_exact_witness(&formula, assignment, actual) && hx1p_cost_cmp(*actual, claimed) == 0;
            ok = fclose(file) == 0 && ok;
        }
    }
    *high_water = arena.high_water_bytes;
    ok = hx1p_arena_ok(&arena) && ok;
    hx1p_arena_destroy(&arena);
    return ok;
}

static bool write_fixture(const char *path, const char *data)
{
    FILE *file = fopen(path, "wb");
    if (file == NULL) {
        return false;
    }
    bool ok = fputs(data, file) >= 0;
    return fclose(file) == 0 && ok;
}

static bool test_budget(void)
{
    hx1p_arena_t arena;
    if (hx1p_arena_init(&arena, HX1P_ARENA_LIMIT + 4096)) {
        hx1p_arena_destroy(&arena);
        return false;
    }
    if (!hx1p_arena_init(&arena, HX1P_ARENA_LIMIT)) {
        return false;
    }
    void *first = hx1p_arena_alloc(&arena, 1, 64, 64);
    bool guards = hx1p_arena_guards_intact(&arena);
    bool ok = first != NULL && (uintptr_t)first % 64 == 0 && guards &&
              hx1p_arena_alloc(&arena, HX1P_ARENA_LIMIT, 1, 1) == NULL &&
              hx1p_arena_alloc(&arena, SIZE_MAX, 2, 64) == NULL &&
              hx1p_arena_alloc(&arena, 1, 1, 3) == NULL && hx1p_arena_ok(&arena);
    hx1p_arena_destroy(&arena);
    return ok;
}

static int selftest(void)
{
    const char *modern = "c wide exact control\r\nh 1 0\r\nh 2 0\r\nh 3 0\r\n18446744073709551615 -1 0\r\n7 -2 0\r\n";
    const char *modern_log = "o 18446744073709551622\ns SATISFIABLE\nv 111\n";
    const char *legacy = "p wcnf 4 4 100\n100 1 0\n100 -1 2 0\n9 -2 0\n7 3 -3 0\n";
    const char *legacy_log = "o 9\ns SATISFIABLE\nv 1 2\nv -3 4 0\n";
    const char *bad_witness[] = {
        "o 18446744073709551622\nv 011\n", "o 18446744073709551623\nv 111\n",
        "o 6\nv 111\n", "o 18446744073709551622\nv 1111\n", "o 18446744073709551622\nv 11\n",
        "o 18446744073709551622\nv 1 2 4 0\n", "o 18446744073709551622\nv 1 2 0\n",
        "o 18446744073709551622\nv 1 2 3\n", "o 18446744073709551622\nv 1 -1 2 3 0\n",
        "o 18446744073709551622\nv 1 2 3 0 4\n", "o 18446744073709551622\nv 1 2 3 0\nv 111\n",
        "o 340282366920938463463374607431768211456\nv 111\n", "o -1\nv 111\n",
        "o 18446744073709551622oops\nv 111\n", "o 18446744073709551622\ns UNSATISFIABLE\nv 111\n",
        "v 111\n", "o 18446744073709551622\n", "o 18446744073709551622\nv 1 2 2147483648 0\n",
    };
    const char *bad_instance[] = {
        "", "h 1", "0 1 0\n", "18446744073709551616 1 0\n", "h -2147483648 0\n",
        "p wcnf 1 2 100\n100 1 0\n", "p wcnf 1 1 100\n100 2 0\n", "p cnf 1 1 100\n1 1 0\n",
        "p wcnf 1 1 0\n1 1 0\n", "p wcnf 1 1 100 extra\n1 1 0\n", "h 0\n",
    };
    char instance[] = "/tmp/hxi_XXXXXX";
    char witness[] = "/tmp/hxw_XXXXXX";
    int fd1 = mkstemp(instance);
    if (fd1 < 0) {
        return 1;
    }
    close(fd1);
    int fd2 = mkstemp(witness);
    if (fd2 < 0) {
        unlink(instance);
        return 1;
    }
    close(fd2);

    hx1p_u128_t actual = {0};
    size_t high_water = 0;
    bool valid = write_fixture(instance, modern) && write_fixture(witness, modern_log) &&
                 verify(instance, witness, &actual, &high_water);
    size_t max_used = high_water;
    char wide[40];
    hx1p_cost_format(actual, wide);
    bool legacy_ok = write_fixture(instance, legacy) && write_fixture(witness, legacy_log) &&
                     verify(instance, witness, &actual, &high_water) && actual.hi == 0 && actual.lo == 9;
    if (high_water > max_used) {
        max_used = high_water;
    }
    size_t rejected = 0;
    bool faults_io = write_fixture(instance, modern);
    for (size_t i = 0; i < sizeof(bad_witness) / sizeof(*bad_witness) && faults_io; ++i) {
        faults_io = write_fixture(witness, bad_witness[i]);
        if (faults_io && !verify(instance, witness, &actual, &high_water)) {
            ++rejected;
        }
    }
    faults_io = write_fixture(witness, modern_log) && faults_io;
    for (size_t i = 0; i < sizeof(bad_instance) / sizeof(*bad_instance) && faults_io; ++i) {
        faults_io = write_fixture(instance, bad_instance[i]);
        if (faults_io && !verify(instance, witness, &actual, &high_water)) {
            ++rejected;
        }
    }
    bool cleanup = unlink(instance) == 0;
    cleanup = unlink(witness) == 0 && cleanup;
    bool arena_ok = test_budget();
    size_t peak_rss = 0;
    bool memory_ok = hx1p_process_peak_rss(&peak_rss);
    bool passed = valid && strcmp(wide, "18446744073709551622") == 0 && legacy_ok && faults_io && cleanup &&
                  arena_ok && memory_ok && rejected == sizeof(bad_witness) / sizeof(*bad_witness) +
                                                       sizeof(bad_instance) / sizeof(*bad_instance);
    printf("{\"passed\":%s,\"wide_cost\":\"%s\",\"rejections\":%zu,\"dual_format\":%s,"
           "\"arena_guards\":%s,\"arena_limit_bytes\":%zu,\"arena_high_water_bytes\":%zu,"
           "\"process_peak_working_set_bytes\":%zu}\n",
           passed ? "true" : "false", wide, rejected, legacy_ok ? "true" : "false", arena_ok ? "true" : "false",
           HX1P_ARENA_LIMIT, max_used, peak_rss);
    return passed ? 0 : 1;
}

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--selftest-gate0") == 0) {
        return selftest();
    }
    if (argc != 3) {
        fputs("usage: hhx_wcnf_verify <instance.wcnf> <solver_output.log>\n"
              "       hhx_wcnf_verify --selftest-gate0\n", stderr);
        return 2;
    }
    hx1p_u128_t actual;
    size_t water = 0;
    if (!verify(argv[1], argv[2], &actual, &water)) {
        fputs("[VERIFY FAIL] invalid input, witness, cost, or resource limit\n", stderr);
        return HX1P_VERIFY_FAULT;
    }
    char cost[40];
    hx1p_cost_format(actual, cost);
    printf("[VERIFY PASS] hard_violations=0 soft_cost=%s arena_high_water_bytes=%zu\n", cost, water);
    return 0;
}
