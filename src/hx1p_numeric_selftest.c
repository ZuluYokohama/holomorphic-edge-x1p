#include "hx1p_numeric.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>

enum {
    ORDER = 4,
    CHAINS = 229,
    BATCH_STRIDE = 64
};

typedef struct {
    hx1p_complex64_t h[ORDER * ORDER];
    hx1p_complex64_t b[ORDER];
    hx1p_complex64_t known_solution[ORDER];
} fixture_t;

typedef struct {
    bool ok;
    hx1p_ir_result_t ir;
    double oracle_relative_residual;
    double max_solution_error;
    double largest_packed_abs;
} solve_test_t;

static hx1p_complex64_t scalar_row_product(
    const hx1p_complex64_t *row,
    const hx1p_complex64_t *x)
{
    volatile double re = 0.0;
    volatile double im = 0.0;
    for (size_t j = 0; j < ORDER; ++j) {
        re += row[j].re * x[j].re - row[j].im * x[j].im;
        im += row[j].re * x[j].im + row[j].im * x[j].re;
    }
    return (hx1p_complex64_t){re, im};
}

static fixture_t make_fixture(const double diagonal_scales[ORDER])
{
    const hx1p_complex64_t normalized_solution[ORDER] = {
        {0.5, -0.125}, {-0.25, 0.25}, {0.125, 0.5}, {-0.75, -0.5}
    };
    fixture_t fixture = {0};
    for (size_t i = 0; i < ORDER; ++i) {
        const double scale = diagonal_scales[i];
        fixture.h[i * ORDER + i] = (hx1p_complex64_t){scale * scale, 0.0};
        fixture.known_solution[i] = (hx1p_complex64_t){
            normalized_solution[i].re / scale, normalized_solution[i].im / scale
        };
        for (size_t j = i + 1; j < ORDER; ++j) {
            const double d = scale * diagonal_scales[j];
            const double re = d * (0.0125 * (double)(i + j + 1));
            const double im = d * (0.0075 * (double)(j - i));
            fixture.h[i * ORDER + j] = (hx1p_complex64_t){re, im};
            fixture.h[j * ORDER + i] = (hx1p_complex64_t){re, -im};
        }
    }
    for (size_t i = 0; i < ORDER; ++i) {
        fixture.b[i] = scalar_row_product(&fixture.h[i * ORDER], fixture.known_solution);
    }
    return fixture;
}

static double scalar_oracle(
    const fixture_t *fixture,
    const hx1p_complex64_t solution[ORDER],
    double *max_solution_error)
{
    double worst_residual = 0.0;
    double b_norm = 0.0;
    *max_solution_error = 0.0;
    for (size_t i = 0; i < ORDER; ++i) {
        const hx1p_complex64_t prediction = scalar_row_product(&fixture->h[i * ORDER], solution);
        const hx1p_complex64_t b = fixture->b[i];
        const hx1p_complex64_t known = fixture->known_solution[i];
        const double residual = hypot(b.re - prediction.re, b.im - prediction.im);
        const double solution_error = hypot(known.re - solution[i].re, known.im - solution[i].im);
        if (!isfinite(residual) || !isfinite(solution_error)) {
            return -1.0;
        }
        worst_residual = fmax(worst_residual, residual);
        b_norm = fmax(b_norm, hypot(b.re, b.im));
        *max_solution_error = fmax(*max_solution_error, solution_error);
    }
    return worst_residual / b_norm;
}

static double maximum_abs(double current, hx1p_complex64_t value)
{
    return fmax(current, fmax(fabs(value.re), fabs(value.im)));
}

static solve_test_t test_system(const double diagonal_scales[ORDER], bool force_jacobi)
{
    solve_test_t test = {false, {-1.0, 0, 0}, -1.0, -1.0, -1.0};
    const fixture_t fixture = make_fixture(diagonal_scales);
    __declspec(align(64)) double d[ORDER];
    __declspec(align(64)) hx1p_complex64_t scaled_h[ORDER * ORDER];
    __declspec(align(64)) hx1p_complex64_t scaled_b[ORDER];
    if (!hx1p_equilibrate_fp16(ORDER, fixture.h, fixture.b, d, scaled_h, scaled_b)) {
        return test;
    }

    bool scaling_matches = true;
    test.largest_packed_abs = 0.0;
    for (size_t i = 0; i < ORDER; ++i) {
        const double physical_scale = diagonal_scales[i];
        scaling_matches = scaling_matches && d[i] == physical_scale &&
            fabs(scaled_h[i * ORDER + i].re - 1.0) < 1e-15 &&
            scaled_h[i * ORDER + i].im == 0.0 &&
            fabs(scaled_b[i].re * physical_scale - fixture.b[i].re) < 1e-10 &&
            fabs(scaled_b[i].im * physical_scale - fixture.b[i].im) < 1e-10;
        test.largest_packed_abs = maximum_abs(test.largest_packed_abs, scaled_b[i]);
        for (size_t j = 0; j < ORDER; ++j) {
            const double factor = physical_scale * diagonal_scales[j];
            const hx1p_complex64_t entry = scaled_h[i * ORDER + j];
            const hx1p_complex64_t source = fixture.h[i * ORDER + j];
            scaling_matches = scaling_matches &&
                fabs(entry.re * factor - source.re) <= 1e-13 * fmax(1.0, fabs(source.re)) &&
                fabs(entry.im * factor - source.im) <= 1e-13 * fmax(1.0, fabs(source.im));
            test.largest_packed_abs = maximum_abs(test.largest_packed_abs, entry);
        }
    }
    hx1p_complex32_t inverse[ORDER * ORDER] = {0};
    if (!force_jacobi) {
        for (size_t i = 0; i < ORDER; ++i) {
            inverse[i * ORDER + i].re = 0.97f;
        }
    }
    __declspec(align(64)) hx1p_complex64_t computed[ORDER];
    __declspec(align(64)) hx1p_complex64_t scratch[ORDER];
    const hx1p_ir_status_t status = hx1p_oryon_ir_solve(
        ORDER, fixture.h, fixture.b, d, inverse, computed, scratch, &test.ir);
    if (status != HX1P_IR_CONVERGED) {
        return test;
    }
    test.oracle_relative_residual = scalar_oracle(&fixture, computed, &test.max_solution_error);
    const bool correct_branch = force_jacobi ? test.ir.jacobi_sweeps > 0 :
        test.ir.sweeps > 1 && test.ir.jacobi_sweeps == 0;
    test.ok = scaling_matches && correct_branch && test.largest_packed_abs <= HX1P_FP16_MAX &&
        test.oracle_relative_residual >= 0.0 && test.oracle_relative_residual < HX1P_IR_RELATIVE_LIMIT &&
        test.ir.relative_residual >= 0.0 && test.ir.relative_residual < HX1P_IR_RELATIVE_LIMIT &&
        test.max_solution_error < 1e-10;
    return test;
}

static bool test_invalid_equilibration(void)
{
    const hx1p_complex64_t h[1] = {{1.0, 0.0}};
    const hx1p_complex64_t huge_rhs[1] = {{HX1P_FP16_MAX + 1.0, 0.0}};
    double d[1];
    hx1p_complex64_t scaled_h[1], scaled_b[1];
    return !hx1p_equilibrate_fp16(1, h, huge_rhs, d, scaled_h, scaled_b);
}

static bool test_nonconvergence_is_rejected(void)
{
    const hx1p_complex64_t h[4] = {{1.0, 0.0}, {1.0, 0.0}, {1.0, 0.0}, {1.0, 0.0}};
    const hx1p_complex64_t b[2] = {{1.0, 0.0}, {2.0, 0.0}};
    const double d[2] = {1.0, 1.0};
    const hx1p_complex32_t zero_inverse[4] = {0};
    hx1p_complex64_t solution[2], residual[2];
    hx1p_ir_result_t report;
    return hx1p_oryon_ir_solve(2, h, b, d, zero_inverse, solution, residual, &report) ==
        HX1P_IR_NOT_CONVERGED && report.relative_residual >= HX1P_IR_RELATIVE_LIMIT;
}

static hx1p_u128_t fixture_cost(uint64_t chain_id, uint64_t bits)
{
    const uint64_t wide = UINT64_C(1) << 44;
    if (chain_id == 65 || chain_id == 228) {
        return (hx1p_u128_t){wide + 4, 0};
    }
    if (chain_id == 63) {
        return (hx1p_u128_t){wide + 5, 0};
    }
    if (chain_id == 5) {
        return (hx1p_u128_t){2, 1};
    }
    return (hx1p_u128_t){wide + 16 + (bits & UINT64_C(0xffffff)), 0};
}

static hx1p_chain_winner_t run_partition(size_t stride, uint64_t rng[CHAINS])
{
    const uint64_t seed = UINT64_C(0x0123456789abcdef);
    hx1p_chain_winner_t winner = {0};
    for (size_t offset = 0; offset < CHAINS; offset += stride) {
        const size_t remaining = CHAINS - offset;
        const size_t count = remaining < stride ? remaining : stride;
        for (size_t i = 0; i < count; ++i) {
            const uint64_t chain_id = offset + i;
            rng[chain_id] = hx1p_chain_splitmix64(seed, chain_id, 9);
            hx1p_chain_consider(&winner, fixture_cost(chain_id, rng[chain_id]), chain_id);
        }
    }
    return winner;
}

static bool test_wide_ties(void)
{
    const uint64_t wide = UINT64_C(1) << 44;
    hx1p_chain_winner_t winner = {0};
    hx1p_chain_consider(&winner, (hx1p_u128_t){4, 2}, 1);
    hx1p_chain_consider(&winner, (hx1p_u128_t){0, 1}, 9);
    hx1p_chain_consider(&winner, (hx1p_u128_t){0, 1}, 5);
    const bool high_limb_wins = winner.cost.hi == 1 && winner.cost.lo == 0 && winner.chain_id == 5;
    hx1p_chain_consider(&winner, (hx1p_u128_t){wide + 5, 0}, 1);
    hx1p_chain_consider(&winner, (hx1p_u128_t){wide + 4, 0}, 228);
    hx1p_chain_consider(&winner, (hx1p_u128_t){wide + 4, 0}, 65);
    return high_limb_wins && winner.found && winner.cost.hi == 0 &&
        winner.cost.lo == wide + 4 && winner.chain_id == 65;
}

static bool test_chain_determinism(hx1p_chain_winner_t *winner)
{
    uint64_t monolithic[CHAINS], sliced[CHAINS];
    *winner = run_partition(CHAINS, monolithic);
    const hx1p_chain_winner_t other = run_partition(BATCH_STRIDE, sliced);
    if (!winner->found || !other.found || winner->chain_id != 65 || winner->chain_id != other.chain_id ||
        hx1p_cost_cmp(winner->cost, other.cost) != 0) {
        return false;
    }
    for (size_t i = 0; i < CHAINS; ++i) {
        if (monolithic[i] != sliced[i]) {
            return false;
        }
    }
    return monolithic[0] == UINT64_C(0x17750eb173161435) &&
        monolithic[63] == UINT64_C(0xc827064d69cb4dce) &&
        monolithic[64] == UINT64_C(0xc73c494761968686) &&
        monolithic[191] == UINT64_C(0xc0bca703ff97eb1a) &&
        monolithic[192] == UINT64_C(0xb26fb8ddfc240836) &&
        monolithic[228] == UINT64_C(0x12485e893ee16d3f);
}

static const char *json_bool(bool value)
{
    return value ? "true" : "false";
}

static void print_metric(const char *name, double value)
{
    if (isfinite(value) && value >= 0.0) {
        printf(",\"%s\":%.17g", name, value);
    } else {
        printf(",\"%s\":null", name);
    }
}

int main(void)
{
    const double unit_scales[ORDER] = {1.0, 1.0, 1.0, 1.0};
    const double moderate_scales[ORDER] = {1.0, 4.0, 16.0, sqrt(1000.0)};
    const double wide_scales[ORDER] = {1.0, 10.0, 200.0, 1000.0};
    const solve_test_t neon = test_system(unit_scales, false);
    const solve_test_t moderate = test_system(moderate_scales, false);
    const solve_test_t weighted = test_system(wide_scales, false);
    const solve_test_t fallback = test_system(unit_scales, true);
    const bool fp16_overflow_rejected = test_invalid_equilibration();
    const bool nonconvergence_rejected = test_nonconvergence_is_rejected();
    const bool wide_tiebreak = test_wide_ties();
    hx1p_chain_winner_t winner;
    const bool same_chains = test_chain_determinism(&winner);
    const bool chain_ok = same_chains && wide_tiebreak;
    const bool equilibration_ok = moderate.ok && weighted.ok && fp16_overflow_rejected;
    const bool ok = neon.ok && equilibration_ok && fallback.ok && nonconvergence_rejected && chain_ok;

    printf("{\"schema\":\"hx1p.numeric_selftest.v1\",\"ok\":%s,"
        "\"scope\":\"native_arm64_neon_and_host_only\",\"neon_ir\":{\"ok\":%s,\"sweeps\":%u",
        json_bool(ok), json_bool(neon.ok), neon.ir.sweeps);
    print_metric("relative_residual", neon.ir.relative_residual);
    print_metric("oracle_relative_residual", neon.oracle_relative_residual);
    printf("},\"fp16_equilibration\":{\"ok\":%s,\"ratio\":1000000,\"overflow_rejected\":%s",
        json_bool(equilibration_ok), json_bool(fp16_overflow_rejected));
    print_metric("largest_packed_abs", weighted.largest_packed_abs);
    print_metric("oracle_relative_residual", weighted.oracle_relative_residual);
    print_metric("max_solution_error", weighted.max_solution_error);
    printf(",\"moderate_ratio\":1000,\"moderate_passed\":%s", json_bool(moderate.ok));
    print_metric("moderate_largest_packed_abs", moderate.largest_packed_abs);
    print_metric("moderate_oracle_relative_residual", moderate.oracle_relative_residual);
    printf("},\"jacobi_fallback\":{\"ok\":%s,\"sweeps\":%u,\"nonconvergence_rejected\":%s",
        json_bool(fallback.ok), fallback.ir.jacobi_sweeps, json_bool(nonconvergence_rejected));
    print_metric("oracle_relative_residual", fallback.oracle_relative_residual);
    printf("},\"host_chain_determinism\":{\"ok\":%s,\"chains\":%u,\"batch_stride\":%u,\"tail\":%u,"
        "\"winning_chain_id\":%" PRIu64 ",\"cost_lo\":\"%" PRIu64 "\",\"cost_hi\":\"%" PRIu64
        "\",\"wide_cost_tiebreak\":%s}}\n",
        json_bool(chain_ok), (unsigned)CHAINS, (unsigned)BATCH_STRIDE,
        (unsigned)(CHAINS % BATCH_STRIDE), winner.chain_id, winner.cost.lo, winner.cost.hi,
        json_bool(wide_tiebreak));
    return ok ? 0 : 1;
}
