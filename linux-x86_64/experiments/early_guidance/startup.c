#include "startup.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

bool early_valid_mode(const char *name)
{
    return name && (!strcmp(name, "baseline") || !strcmp(name, "compute-only") ||
                    !strcmp(name, "diagonal") || !strcmp(name, "rational"));
}

/* Accumulate only the right-hand side and diagonal of the frozen Schur model. */
static void diagonal_scores(const hx1p_wcnf_t *formula, double *scores)
{
    double max_weight = 1.0;
    double diagonal[BM_LIMIT];
    for (unsigned row = 0; row < formula->clauses; ++row)
        max_weight = fmax(max_weight, (double)formula->rows[row].weight);
    for (unsigned v = 0; v < formula->variables; ++v)
        diagonal[v] = 6.0 - 0.25 * 0.25;
    for (unsigned row = 0; row < formula->clauses; ++row) {
        const hx1p_clause_t *clause = &formula->rows[row];
        double weight = clause->weight ? 0.25 + 0.75 * ((double)clause->weight / max_weight) : 1.0;
        double scale = weight / (clause->count ? clause->count : 1);
        for (unsigned j = 0; j < clause->count; ++j) {
            int32_t lit = formula->literals[clause->offset + j];
            unsigned index = hx1p_var(lit) - 1;
            scores[index] += lit > 0 ? scale : -scale;
            diagonal[index] += 0.25 * scale;
        }
    }
    for (unsigned v = 0; v < formula->variables; ++v)
        scores[v] /= diagonal[v];
}

static void select_signs(early_startup *startup, unsigned n, const int8_t *values,
                         int8_t *phases, double *scores, bool apply)
{
    /* A strict comparison and ascending traversal settle ties by variable ID. */
    while (startup->selected_count < startup->free_variables / 10) {
        unsigned best = 0;
        double magnitude = 0.0;
        for (unsigned v = 1; v <= n; ++v) {
            double strength = fabs(scores[v - 1]);
            if (!values[v] && strength > magnitude) {
                magnitude = strength;
                best = v;
            }
        }
        if (!best) break;
        int proposed = scores[best - 1] > 0 ? 1 : -1;
        scores[best - 1] = 0;
        startup->selected[startup->selected_count++] = (early_selection){best, phases[best], proposed};
        if (apply && proposed != phases[best]) {
            startup->live_seed_sign[best] = phases[best];
            ++startup->changed_signs;
            phases[best] = (int8_t)proposed;
        }
    }
}

bool early_prepare(early_startup *startup, const hx1p_wcnf_t *formula,
                   const int8_t *values, int8_t *phases, unsigned free_variables)
{
    startup->prep_start_ns = hx1p_now_ticks() - startup->origin_ns;
    startup->free_variables = free_variables;
    bool ok = formula->variables <= BM_LIMIT && early_valid_mode(startup->mode);
    if (ok && strcmp(startup->mode, "baseline")) {
        double scores[BM_LIMIT] = {0};
        if (!strcmp(startup->mode, "diagonal")) {
            diagonal_scores(formula, scores);
        } else {
            bm_result stats = {0};
            ok = startup->scratch && bm_solve(formula, 0, startup->scratch, false, NULL, scores, &stats);
        }
        if (ok) select_signs(startup, formula->variables, values, phases, scores,
                             strcmp(startup->mode, "compute-only") != 0);
    }
    startup->prep_end_ns = hx1p_now_ticks() - startup->origin_ns;
    startup->prepared = ok;
    startup->failed = !ok;
    return ok;
}

void early_json(const early_startup *s)
{
    printf("{\"mode\":\"%s\",\"prepared\":%s,\"failed\":%s,\"free_variables\":%u,"
           "\"prep_start_ns\":%" PRIu64 ",\"prep_end_ns\":%" PRIu64 ",\"prep_ns\":%" PRIu64
           ",\"changed_signs\":%u,\"selected\":[",
           s->mode, s->prepared ? "true" : "false", s->failed ? "true" : "false",
           s->free_variables, s->prep_start_ns, s->prep_end_ns,
           s->prep_end_ns - s->prep_start_ns, s->changed_signs);
    for (unsigned i = 0; i < s->selected_count; ++i) {
        const early_selection *pick = &s->selected[i];
        printf("%s{\"variable\":%u,\"seed_sign\":%d,\"proposal_sign\":%d}",
               i ? "," : "", pick->variable, pick->seed_sign, pick->proposal_sign);
    }
    fputs("],\"first_changed_branch\":", stdout);
    if (s->first_variable) {
        printf("{\"variable\":%u,\"seed_sign\":%d,\"sign\":%d,"
               "\"decision\":%" PRIu64 ",\"ticks\":%" PRIu64 "}",
               s->first_variable, s->first_seed_sign, s->first_sign, s->first_decision, s->first_ticks);
    } else fputs("null", stdout);
    putchar('}');
}
