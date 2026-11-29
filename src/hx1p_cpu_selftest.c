#include "hx1p_cpu.h"

#define VARIABLES 7u
#define ROWS 30u

typedef struct {
    hx1p_clause_t rows[ROWS];
    int32_t lits[ROWS * 4];
    hx1p_wcnf_t formula;
} fixture_t;

static uint32_t sample(uint32_t *state)
{
    *state ^= *state << 13;
    *state ^= *state >> 17;
    *state ^= *state << 5;
    return *state;
}

static void new_fixture(fixture_t *fixture, uint32_t n)
{
    fixture->formula = (hx1p_wcnf_t){.variables = n, .rows = fixture->rows, .literals = fixture->lits};
}

static void add(fixture_t *fixture, uint64_t weight, const int32_t *lits, uint32_t count)
{
    uint32_t begin = fixture->formula.literal_count;
    fixture->rows[fixture->formula.clauses++] = (hx1p_clause_t){begin, count, weight};
    for (uint32_t i = 0; i < count; ++i) {
        fixture->lits[fixture->formula.literal_count++] = lits[i];
    }
}

static void pigeonhole(fixture_t *fixture)
{
    new_fixture(fixture, 6);
    for (int32_t i = 0; i < 3; ++i) {
        int32_t pair[] = {2 * i + 1, 2 * i + 2};
        add(fixture, 0, pair, 2);
    }
    for (int32_t a = 0; a < 3; ++a) {
        for (int32_t b = a + 1; b < 3; ++b) {
            for (int32_t hole = 1; hole <= 2; ++hole) {
                int32_t pair[] = {-(2 * a + hole), -(2 * b + hole)};
                add(fixture, 0, pair, 2);
            }
        }
    }
}

static void generated(fixture_t *fixture, uint32_t seed, bool force_feasible)
{
    static const uint64_t weights[] = {UINT64_MAX, UINT64_C(9223372036854775817), UINT64_C(17592186044457),
                                       UINT64_C(9007199254740995), 91, 7, 1};
    new_fixture(fixture, VARIABLES);
    if (force_feasible) {
        const int32_t positive[] = {1};
        const int32_t negative[] = {-1};
        add(fixture, 0, positive, 1);
        add(fixture, UINT64_MAX, negative, 1);
        add(fixture, 7, negative, 1);
    }
    uint32_t goal = sample(&seed) | 1u;
    for (uint32_t j = fixture->formula.clauses; j < ROWS; ++j) {
        int32_t lits[4];
        uint32_t size = 1 + sample(&seed) % 4;
        uint64_t weight = j % 3 == 0 ? 0 : weights[sample(&seed) % 7];
        for (uint32_t k = 0; k < size; ++k) {
            int32_t v = (int32_t)(1 + sample(&seed) % VARIABLES);
            lits[k] = (sample(&seed) & 1) != 0 ? v : -v;
        }
        if (force_feasible && weight == 0) {
            uint32_t v = (uint32_t)(lits[0] < 0 ? -lits[0] : lits[0]);
            lits[0] = (goal & (1u << (v - 1))) != 0 ? (int32_t)v : -(int32_t)v;
        }
        add(fixture, weight, lits, size);
    }
}

/* Enumerate Boolean masks and evaluate raw clauses independently of CDCL state. */
static bool oracle_cost(const hx1p_wcnf_t *f, uint32_t bits, hx1p_u128_t *cost)
{
    uint64_t lo = 0;
    uint64_t hi = 0;
    for (uint32_t row = 0; row < f->clauses; ++row) {
        const hx1p_clause_t *clause = &f->rows[row];
        bool true_lit = false;
        for (uint32_t j = 0; j < clause->count; ++j) {
            int32_t literal = f->literals[clause->offset + j];
            uint32_t bit = (uint32_t)(literal < 0 ? -literal : literal) - 1;
            true_lit |= ((bits >> bit) & 1u) == (literal > 0 ? 1u : 0u);
        }
        if (!true_lit) {
            if (clause->weight == 0) {
                return false;
            }
            hi += UINT64_MAX - lo < clause->weight ? 1u : 0u;
            lo += clause->weight;
        }
    }
    *cost = (hx1p_u128_t){lo, hi};
    return true;
}

static bool compare(const fixture_t *fixture, bool force_sat, bool force_conflict, size_t *water, uint64_t *learned)
{
    const hx1p_wcnf_t *formula = &fixture->formula;
    hx1p_u128_t best = {UINT64_MAX, UINT64_MAX};
    bool feasible = false;
    for (uint32_t i = 0; i < (1u << formula->variables); ++i) {
        hx1p_u128_t cost;
        if (oracle_cost(formula, i, &cost)) {
            feasible = true;
            if (cost.hi < best.hi || (cost.hi == best.hi && cost.lo < best.lo)) {
                best = cost;
            }
        }
    }
    hx1p_arena_t arena;
    if (!hx1p_arena_init(&arena, HX1P_ARENA_LIMIT)) {
        return false;
    }
    int8_t model[VARIABLES + 1] = {0};
    hx1p_search_result_t found = hx1p_cpu_solve(formula, &arena, model);
    *learned += found.learned;
    if (arena.high_water_bytes > *water) {
        *water = arena.high_water_bytes;
    }
    bool ok = !found.resource_limit && hx1p_arena_ok(&arena) && (!force_sat || feasible) &&
              (!force_conflict || (!feasible && found.learned > 0)) &&
              found.status == (feasible ? HX1P_OPTIMUM : HX1P_UNSAT);
    if (ok && feasible) {
        uint32_t bits = 0;
        for (uint32_t i = 1; i <= formula->variables; ++i) {
            ok = ok && (model[i] == 1 || model[i] == -1);
            bits |= model[i] > 0 ? 1u << (i - 1) : 0u;
        }
        hx1p_u128_t evaluated;
        ok = ok && oracle_cost(formula, bits, &evaluated) && evaluated.lo == best.lo && evaluated.hi == best.hi &&
             found.cost.lo == best.lo && found.cost.hi == best.hi && (!force_sat || best.hi > 0);
    }
    hx1p_arena_destroy(&arena);
    return ok;
}

int main(void)
{
    fixture_t fixture;
    size_t water = 0;
    uint64_t learned = 0;
    pigeonhole(&fixture);
    bool unsat = compare(&fixture, false, true, &water, &learned);
    unsigned optima = 0;
    for (uint32_t i = 1; i <= 5; ++i) {
        generated(&fixture, UINT32_C(0x44ddf11c) + i, true);
        optima += compare(&fixture, true, false, &water, &learned) ? 1u : 0u;
    }
    unsigned differential = 0;
    for (uint32_t i = 0; i < 128; ++i) {
        generated(&fixture, UINT32_C(0xaefd7512) + i * UINT32_C(0x592ef01), false);
        differential += compare(&fixture, false, false, &water, &learned) ? 1u : 0u;
    }
    bool ok = unsat && optima == 5 && differential == 128 && learned > 0 && water < HX1P_ARENA_LIMIT;
    printf("{\"passed\":%s,\"hard_unsat\":%s,\"optima\":%u,\"differential\":%u,"
           "\"learned\":%llu,\"arena_high_water_bytes\":%zu}\n",
           ok ? "true" : "false", unsat ? "true" : "false", optima, differential,
           (unsigned long long)learned, water);
    return ok ? 0 : 1;
}
