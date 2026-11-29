#include "startup.h"
#include "hx1p_cpu.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

enum { max_var = 32, max_rows = 64, max_literals = 128, max_points = 32 };

typedef struct {
    hx1p_wcnf_t f;
    hx1p_clause_t rows[max_rows];
    int32_t literals[max_literals];
} fixture;

static void reset(fixture *table, unsigned variables)
{
    *table = (fixture){0};
    table->f = (hx1p_wcnf_t){.variables=variables, .rows=table->rows, .literals=table->literals};
}

static void clause(fixture *table, uint64_t weight, int32_t a, int32_t b)
{
    hx1p_wcnf_t *f = &table->f;
    unsigned size = b == 0 ? 1 : 2;
    assert(f->clauses < max_rows && f->literal_count + size <= max_literals);
    f->rows[f->clauses++] = (hx1p_clause_t){f->literal_count, size, weight};
    f->literals[f->literal_count++] = a;
    if (b) f->literals[f->literal_count++] = b;
}

// Variables 1..20 are forced before branching. Variable 23 is the strongest free coordinate.
static void outside_first_block(fixture *table)
{
    reset(table,32);
    clause(table,0,1,0);
    for (int v = 1; v < 20; ++v) clause(table,0,-v,v+1);
    for (int i = 0; i < 6; ++i) clause(table,20,1,0);
    for (int i = 0; i < 3; ++i) clause(table,20,23,0);
    clause(table,1,24,0);
}

static void wide_known(fixture *table)
{
    reset(table,12);
    clause(table,0,1,0);
    clause(table,UINT64_MAX,-1,0);
    clause(table,5,-1,0);
    clause(table,7,3,4);
    clause(table,9,-5,9);
    clause(table,8,11,0);
}

enum override { no_override, same_sign_incumbent, same_sign_guidance };
typedef struct {
    hx1p_u128_t cost;
    int8_t model[max_var+1];
} point;
typedef struct {
    const hx1p_wcnf_t *formula;
    enum override replace;
    bool delivered;
    unsigned count;
    point points[max_points];
} callbacks;
typedef struct {
    callbacks cb;
    early_startup startup;
    hx1p_search_result_t result;
    int8_t model[max_var+1];
} outcome;

static void candidate(void *opaque, const int8_t *assignment, hx1p_u128_t reported)
{
    callbacks *cb = opaque;
    hx1p_u128_t exact;
    assert(hx1p_exact_witness(cb->formula,assignment,&exact) && hx1p_cost_cmp(exact,reported)==0);
    assert(cb->count < max_points);
    point *p = &cb->points[cb->count++];
    p->cost = reported;
    memcpy(p->model,assignment,cb->formula->variables+1);
}

static bool incumbent(void *opaque, int8_t *assignment, hx1p_u128_t *cost)
{
    callbacks *cb = opaque;
    if (cb->delivered || cb->replace != same_sign_incumbent) return false;
    assert(cb->formula->variables == max_var);
    for (unsigned i = 1; i <= max_var; ++i) assignment[i] = 1;
    assignment[24] = -1;
    assert(hx1p_exact_witness(cb->formula,assignment,cost) && cost->lo == 1 && !cost->hi);
    cb->delivered = true;
    return true;
}

static bool guidance(void *opaque, int8_t *phases)
{
    callbacks *cb = opaque;
    if (cb->delivered || cb->replace != same_sign_guidance) return false;
    memset(phases,0,cb->formula->variables+1);
    phases[23] = 1;
    cb->delivered = true;
    return true;
}

static void run(outcome *out, const hx1p_wcnf_t *formula, const char *mode, uint64_t seed,
                enum override replace)
{
    *out = (outcome){0};
    out->cb.formula = formula;
    out->cb.replace = replace;
    hx1p_search_hooks_t hooks = {.context=&out->cb, .candidate=candidate, .seed=seed,
                                 .incumbent=incumbent, .phase_guidance=guidance};
    hx1p_arena_t search, scratch;
    assert(hx1p_arena_init(&search,8u<<20) && hx1p_arena_init(&scratch,2u<<20));
    out->startup = (early_startup){.scratch=&scratch, .mode=mode, .origin_ns=hx1p_now_ticks()};
    if (mode) {
        out->result = early_cpu_solve(formula,&search,out->model,&hooks,&out->startup);
        assert(!out->startup.failed);
    } else {
        out->result = hx1p_cpu_solve_hooked(formula,&search,out->model,&hooks);
    }
    assert(!out->result.resource_limit && hx1p_arena_ok(&search) && hx1p_arena_ok(&scratch));
    hx1p_arena_destroy(&search);
    hx1p_arena_destroy(&scratch);
    out->startup.scratch = NULL;
}

static void parity(const outcome *a, const outcome *b, unsigned n)
{
    assert(a->result.status==b->result.status && hx1p_cost_cmp(a->result.cost,b->result.cost)==0);
    assert(a->result.decisions==b->result.decisions && a->result.conflicts==b->result.conflicts &&
           a->result.learned==b->result.learned);
    assert(memcmp(a->model,b->model,n+1)==0 && a->cb.count==b->cb.count);
    for (unsigned i=0; i<a->cb.count; ++i) {
        assert(hx1p_cost_cmp(a->cb.points[i].cost,b->cb.points[i].cost)==0);
        assert(memcmp(a->cb.points[i].model,b->cb.points[i].model,n+1)==0);
    }
}

static void assert_optimum(const outcome *out, hx1p_u128_t expected)
{
    hx1p_u128_t check;
    assert(out->result.status==HX1P_OPTIMUM && !hx1p_cost_cmp(out->result.cost,expected));
    assert(hx1p_exact_witness(out->cb.formula,out->model,&check) && !hx1p_cost_cmp(check,expected));
}

int main(void)
{
    const char *modes[] = {"baseline","compute-only","diagonal","rational"};
    fixture test;
    outcome original, variants[4];
    unsigned parity_runs = 0;
    for (int kind=0; kind<2; ++kind) {
        if (kind) wide_known(&test); else outside_first_block(&test);
        hx1p_u128_t expected = kind ? (hx1p_u128_t){4,1} : (hx1p_u128_t){0,0};
        for (unsigned seed=0; seed<3; ++seed) {
            run(&original,&test.f,NULL,seed,no_override);
            assert_optimum(&original,expected);
            for (unsigned i=0; i<4; ++i) {
                run(&variants[i],&test.f,modes[i],seed,no_override);
                assert_optimum(&variants[i],expected);
                if (i<2) {
                    parity(&original,&variants[i],test.f.variables);
                    assert(!variants[i].startup.changed_signs && !variants[i].startup.first_variable);
                    ++parity_runs;
                }
            }
            const early_startup *shadow = &variants[1].startup, *rational = &variants[3].startup;
            assert(shadow->selected_count == rational->selected_count);
            for (unsigned i=0; i<rational->selected_count; ++i) {
                early_selection s = shadow->selected[i], r = rational->selected[i];
                assert(s.variable==r.variable && s.seed_sign==r.seed_sign && s.proposal_sign==r.proposal_sign);
            }
            if (kind || seed!=1) continue;
            for (unsigned i=1; i<4; ++i) {
                const early_startup *start = &variants[i].startup;
                assert(start->prepared && start->free_variables==12 && start->selected_count==1);
                assert(start->selected[0].variable==23 && start->selected[0].seed_sign==-1 &&
                       start->selected[0].proposal_sign==1);
                if (i==1) continue;
                // Equal initial activities pick #21, #22, then #23. An unintended
                // activity boost for the map would have moved #23 to decision one.
                assert(start->changed_signs==1 && start->first_variable==23 && start->first_decision==3);
                assert(start->first_seed_sign==-1 && start->first_sign==1 && start->first_ticks>0);
            }
        }
    }

    outside_first_block(&test);
    for (unsigned which=1; which<=2; ++which) {
        run(&variants[0],&test.f,"rational",1,(enum override)which);
        assert_optimum(&variants[0],(hx1p_u128_t){0});
        assert(variants[0].cb.delivered && variants[0].startup.changed_signs==1);
        assert(!variants[0].startup.first_variable && variants[0].result.decisions>0);
    }

    reset(&test,12);
    clause(&test,0,1,0);
    clause(&test,0,-1,0);
    for (unsigned i=0; i<4; ++i) {
        run(&variants[i],&test.f,modes[i],1,no_override);
        assert(variants[i].result.status==HX1P_UNSAT && !variants[i].startup.prepared &&
               !variants[i].result.decisions && !variants[i].cb.count);
    }

    // Identical zero-bias soft pairs cancel exactly. Zero scores must not overwrite the seed.
    reset(&test,12);
    clause(&test,2,10,0);
    clause(&test,2,-10,0);
    for (unsigned i=1; i<4; ++i) {
        run(&variants[i],&test.f,modes[i],1,no_override);
        assert_optimum(&variants[i],(hx1p_u128_t){2,0});
        assert(!variants[i].startup.selected_count && !variants[i].startup.first_variable);
    }

    printf("{\"passed\":true,\"frozen_seed_parity_runs\":%u,\"known_costs\":[\"0\",\"2\","
           "\"18446744073709551620\"],\"hard_unsat_modes\":4,\"shadow_ranking_matched\":true,"
           "\"fixed_exclusion\":true,\"first_changed_variable\":23,\"first_changed_decision\":3,"
           "\"seed_sign\":-1,\"branch_sign\":1,\"late_guidance_overwrite\":true,"
           "\"verified_incumbent_overwrite\":true,\"zero_bias_modes\":3}\n",parity_runs);
    return 0;
}
