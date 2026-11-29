#include "hx1p_types.h"

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string.h>

/* Base 2^32 limbs keep decimal conversion independent of compiler extensions. */
bool hx1p_cost_parse(const char *text, hx1p_u128_t *out)
{
    uint32_t words[4] = {0};
    if (*text == '\0') {
        return false;
    }
    for (; *text != '\0'; ++text) {
        if (*text < '0' || *text > '9') {
            return false;
        }
        uint64_t carry = (uint64_t)(*text - '0');
        for (size_t i = 0; i < 4; ++i) {
            uint64_t product = (uint64_t)words[i] * 10u + carry;
            words[i] = (uint32_t)product;
            carry = product >> 32;
        }
        if (carry != 0) {
            return false;
        }
    }
    *out = (hx1p_u128_t){((uint64_t)words[1] << 32) | words[0],
                        ((uint64_t)words[3] << 32) | words[2]};
    return true;
}

void hx1p_cost_format(hx1p_u128_t value, char text[40])
{
    uint32_t words[4] = {(uint32_t)value.lo, (uint32_t)(value.lo >> 32),
                         (uint32_t)value.hi, (uint32_t)(value.hi >> 32)};
    size_t digits = 0;
    do {
        uint64_t rem = 0;
        for (size_t i = 4; i > 0; --i) {
            uint64_t partial = (rem << 32) | words[i - 1];
            words[i - 1] = (uint32_t)(partial / 10u);
            rem = partial % 10u;
        }
        text[digits++] = (char)('0' + rem);
    } while ((words[0] | words[1] | words[2] | words[3]) != 0);
    for (size_t i = 0; i < digits / 2; ++i) {
        char digit = text[i];
        text[i] = text[digits - i - 1];
        text[digits - i - 1] = digit;
    }
    text[digits] = '\0';
}

static size_t round_up(size_t value, size_t alignment)
{
    return (value + alignment - 1) & ~(alignment - 1);
}

bool hx1p_arena_init(hx1p_arena_t *arena, size_t budget)
{
    *arena = (hx1p_arena_t){0};
    if (budget > HX1P_ARENA_LIMIT || budget < 3u * 4096u || budget % 4096u != 0) {
        return false;
    }
    SYSTEM_INFO info;
    GetNativeSystemInfo(&info);
    if (info.dwPageSize != 4096 || info.wProcessorArchitecture != PROCESSOR_ARCHITECTURE_ARM64) {
        return false;
    }
    arena->reservation = VirtualAlloc(NULL, budget, MEM_RESERVE, PAGE_NOACCESS);
    if (arena->reservation == NULL) {
        return false;
    }
    arena->base = arena->reservation + 4096;
    arena->reserved_bytes = budget;
    size_t interior = budget - 2u * 4096u;
    if (VirtualAlloc(arena->base, 4096, MEM_COMMIT, PAGE_READWRITE) == NULL ||
        (interior > 4096 && VirtualAlloc(arena->base + interior - 4096, 4096,
                                        MEM_COMMIT, PAGE_READWRITE) == NULL)) {
        hx1p_arena_destroy(arena);
        return false;
    }
    arena->committed_bytes = 4096;
    *(uint64_t *)arena->base = HX1P_CANARY;
    *(uint64_t *)(arena->base + interior - sizeof(uint64_t)) = HX1P_CANARY;
    arena->used_bytes = sizeof(uint64_t);
    arena->high_water_bytes = arena->used_bytes;
    return true;
}

bool hx1p_arena_slice(hx1p_arena_t *parent, size_t bytes, hx1p_arena_t *slice)
{
    *slice = (hx1p_arena_t){0};
    if (bytes < 64 || bytes % 64 != 0) {
        return false;
    }
    unsigned char *base = hx1p_arena_alloc(parent, bytes, 1, 64);
    if (base == NULL) {
        return false;
    }
    *slice = (hx1p_arena_t){.base = base, .reserved_bytes = bytes, .committed_bytes = bytes,
                            .used_bytes = 8, .high_water_bytes = 8, .borrowed = true};
    *(uint64_t *)base = HX1P_CANARY;
    *(uint64_t *)(base + bytes - 8) = HX1P_CANARY;
    return true;
}

void hx1p_arena_reset_slice(hx1p_arena_t *arena)
{
    if (arena->borrowed && arena->used_bytes >= 8) {
        memset(arena->base + 8, 0, arena->used_bytes - 8);
        arena->used_bytes = 8;
    }
}

void *hx1p_arena_alloc(hx1p_arena_t *arena, size_t count, size_t width, size_t alignment)
{
    if (arena->base == NULL || width == 0 || alignment == 0 || alignment > 4096 ||
        (alignment & (alignment - 1)) != 0 || count > SIZE_MAX / width) {
        return NULL;
    }
    size_t offset = round_up(arena->used_bytes, alignment);
    size_t guard_bytes = arena->borrowed ? 0u : 2u * 4096u;
    size_t usable = arena->reserved_bytes - guard_bytes - sizeof(uint64_t);
    size_t bytes = count * width;
    if (offset > usable || bytes > usable - offset) {
        return NULL;
    }
    size_t used = offset + bytes;
    size_t committed = round_up(used, 4096);
    if (!arena->borrowed && committed > arena->committed_bytes) {
        if (VirtualAlloc(arena->base + arena->committed_bytes, committed - arena->committed_bytes,
                         MEM_COMMIT, PAGE_READWRITE) == NULL) {
            return NULL;
        }
        arena->committed_bytes = committed;
    }
    arena->used_bytes = used;
    if (used > arena->high_water_bytes) {
        arena->high_water_bytes = used;
    }
    return arena->base + offset;
}

bool hx1p_arena_ok(const hx1p_arena_t *arena)
{
    size_t guard_bytes = arena->borrowed ? 0u : 8192u;
    return arena->base != NULL && *(const uint64_t *)arena->base == HX1P_CANARY &&
           *(const uint64_t *)(arena->base + arena->reserved_bytes - guard_bytes - sizeof(uint64_t)) == HX1P_CANARY;
}

void hx1p_arena_destroy(hx1p_arena_t *arena)
{
    if (!arena->borrowed && arena->reservation != NULL) {
        VirtualFree(arena->reservation, 0, MEM_RELEASE);
    }
    *arena = (hx1p_arena_t){0};
}
