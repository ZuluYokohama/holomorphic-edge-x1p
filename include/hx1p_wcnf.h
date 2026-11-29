#ifndef HX1P_WCNF_H
#define HX1P_WCNF_H

#include "hx1p_types.h"
#include <stdio.h>
#include <wchar.h>

enum { HX1P_UNKNOWN = 0, HX1P_FEASIBLE = 10, HX1P_UNSAT = 20,
       HX1P_OPTIMUM = 30, HX1P_VERIFY_FAULT = 42 };

typedef enum { HX1P_OK, HX1P_INVALID, HX1P_LIMIT, HX1P_IO } hx1p_result_t;

typedef struct {
    uint32_t offset;
    uint32_t count;
    /* Zero is reserved for hard clauses. */
    uint64_t weight;
} hx1p_clause_t;

typedef struct {
    uint32_t variables;
    uint32_t clauses;
    uint32_t literal_count;
    hx1p_clause_t *rows;
    int32_t *literals;
} hx1p_wcnf_t;

static inline uint32_t hx1p_var(int32_t lit) { return (uint32_t)(lit > 0 ? lit : -lit); }
static inline int hx1p_value(int32_t lit, const int8_t *assignment)
{
    int value = assignment[hx1p_var(lit)];
    return lit > 0 ? value : -value;
}

hx1p_result_t hx1p_wcnf_load(const wchar_t *path, hx1p_arena_t *arena, hx1p_wcnf_t *out);
bool hx1p_hard_up(const hx1p_wcnf_t *formula, int8_t *assignment);
bool hx1p_exact_witness(const hx1p_wcnf_t *formula, const int8_t *assignment, hx1p_u128_t *out);
bool hx1p_witness_log(FILE *file, uint32_t variables, int8_t *assignment, hx1p_u128_t *claimed);

#endif
