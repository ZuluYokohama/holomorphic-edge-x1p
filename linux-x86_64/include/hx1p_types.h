#ifndef HX1P_TYPES_H
#define HX1P_TYPES_H

#if !defined(__linux__) || !defined(__x86_64__)
#error The HHX Linux port requires native Linux x86_64.
#endif

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define HX1P_ARENA_LIMIT ((size_t)64 * 1024 * 1024)
#define HX1P_DISK_LIMIT UINT64_C(4000000000)
#define HX1P_CANARY UINT64_C(0xC0DEC0FFEE74D37F)
#define HX1P_QPC_HZ UINT64_C(1000000000)

typedef struct {
    uint64_t lo;
    uint64_t hi;
} hx1p_u128_t;

static inline int hx1p_cost_cmp(hx1p_u128_t a, hx1p_u128_t b)
{
    if (a.hi != b.hi) {
        return a.hi < b.hi ? -1 : 1;
    }
    return (a.lo > b.lo) - (a.lo < b.lo);
}

static inline bool hx1p_cost_add(hx1p_u128_t a, uint64_t value, hx1p_u128_t *out)
{
    uint64_t lo = a.lo + value;
    uint64_t carry = lo < a.lo ? 1u : 0u;
    if (carry != 0 && a.hi == UINT64_MAX) {
        return false;
    }
    *out = (hx1p_u128_t){lo, a.hi + carry};
    return true;
}

bool hx1p_cost_parse(const char *text, hx1p_u128_t *out);
void hx1p_cost_format(hx1p_u128_t value, char text[40]);

typedef struct {
    unsigned char *reservation;
    unsigned char *base;
    size_t reserved_bytes;
    size_t committed_bytes;
    size_t used_bytes;
    size_t high_water_bytes;
    bool borrowed;
} hx1p_arena_t;

bool hx1p_arena_init(hx1p_arena_t *arena, size_t budget);
bool hx1p_arena_slice(hx1p_arena_t *parent, size_t bytes, hx1p_arena_t *slice);
void hx1p_arena_reset_slice(hx1p_arena_t *arena);
void *hx1p_arena_alloc(hx1p_arena_t *arena, size_t count, size_t width, size_t alignment);
bool hx1p_arena_ok(const hx1p_arena_t *arena);
bool hx1p_arena_guards_intact(const hx1p_arena_t *arena);
void hx1p_arena_destroy(hx1p_arena_t *arena);

uint64_t hx1p_now_ticks(void);
bool hx1p_process_peak_rss(size_t *out_bytes);

#endif
