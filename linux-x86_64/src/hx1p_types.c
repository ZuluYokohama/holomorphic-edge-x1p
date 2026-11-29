#define _GNU_SOURCE
#include "hx1p_types.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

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
    long page_size = sysconf(_SC_PAGESIZE);
    if (page_size != 4096) {
        return false;
    }
    void *mapped = mmap(NULL, budget, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mapped == MAP_FAILED) {
        return false;
    }
    arena->reservation = (unsigned char *)mapped;
    arena->base = arena->reservation + 4096;
    arena->reserved_bytes = budget;
    size_t interior = budget - 2u * 4096u;
    if (mprotect(arena->base, 4096, PROT_READ | PROT_WRITE) != 0 ||
        (interior > 4096 && mprotect(arena->base + interior - 4096, 4096,
                                     PROT_READ | PROT_WRITE) != 0)) {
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
        if (mprotect(arena->base + arena->committed_bytes, committed - arena->committed_bytes,
                     PROT_READ | PROT_WRITE) != 0) {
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

static bool page_is_prot_none(uintptr_t addr)
{
    FILE *maps = fopen("/proc/self/maps", "r");
    if (!maps) {
        return false;
    }
    char line[512];
    bool found = false;
    while (fgets(line, sizeof(line), maps)) {
        unsigned long long start = 0, end = 0;
        char perms[8] = {0};
        if (sscanf(line, "%llx-%llx %7s", &start, &end, perms) == 3) {
            if (addr >= (uintptr_t)start && addr < (uintptr_t)end) {
                found = (strncmp(perms, "---", 3) == 0);
                break;
            }
        }
    }
    fclose(maps);
    return found;
}

bool hx1p_arena_guards_intact(const hx1p_arena_t *arena)
{
    if (!arena || arena->borrowed || !arena->reservation || arena->reserved_bytes < 3u * 4096u) {
        return false;
    }
    uintptr_t front = (uintptr_t)arena->reservation;
    uintptr_t back = (uintptr_t)(arena->reservation + arena->reserved_bytes - 4096u);
    return page_is_prot_none(front) && page_is_prot_none(back);
}

void hx1p_arena_destroy(hx1p_arena_t *arena)
{
    if (!arena->borrowed && arena->reservation != NULL) {
        munmap(arena->reservation, arena->reserved_bytes);
    }
    *arena = (hx1p_arena_t){0};
}

uint64_t hx1p_now_ticks(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return (uint64_t)ts.tv_sec * HX1P_QPC_HZ + (uint64_t)ts.tv_nsec;
}

bool hx1p_process_peak_rss(size_t *out_bytes)
{
    if (!out_bytes) {
        return false;
    }
    struct rusage ru;
    if (getrusage(RUSAGE_SELF, &ru) == 0 && ru.ru_maxrss > 0) {
        *out_bytes = (size_t)ru.ru_maxrss * 1024u;
        return true;
    }
    FILE *f = fopen("/proc/self/status", "r");
    if (!f) {
        return false;
    }
    char line[256];
    bool ok = false;
    while (fgets(line, sizeof(line), f)) {
        unsigned long kb = 0;
        if (sscanf(line, "VmHWM: %lu kB", &kb) == 1) {
            *out_bytes = (size_t)kb * 1024u;
            ok = true;
            break;
        }
    }
    fclose(f);
    return ok;
}
