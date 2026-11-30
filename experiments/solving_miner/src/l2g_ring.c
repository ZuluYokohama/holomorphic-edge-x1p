#include <stdatomic.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <limits.h>

/* Caller-owned, bounded SPSC storage. Producer/consumer ownership is exclusive. */
typedef struct {
    _Atomic uint64_t write_at;
    _Atomic uint64_t read_at;
    uint32_t slots, bytes;
    unsigned char data[];
} l2g_ring;

size_t l2g_ring_bytes(uint32_t slots, uint32_t bytes)
{
    if (!slots || !bytes || bytes > UINT32_MAX - 4u ||
        slots > (SIZE_MAX - sizeof(l2g_ring)) / ((size_t)bytes + 4u)) return 0;
    return sizeof(l2g_ring) + (size_t)slots * ((size_t)bytes + 4u);
}

int l2g_ring_init(void *memory, size_t size, uint32_t slots, uint32_t bytes)
{
    size_t needed = l2g_ring_bytes(slots, bytes);
    if (!memory || (uintptr_t)memory % _Alignof(l2g_ring) || !needed || size < needed) return -1;
    l2g_ring *r = memory;
    atomic_init(&r->write_at, 0);
    atomic_init(&r->read_at, 0);
    r->slots = slots;
    r->bytes = bytes;
    return atomic_is_lock_free(&r->write_at) && atomic_is_lock_free(&r->read_at) ? 0 : -1;
}

int l2g_ring_push(void *memory, const void *data, uint32_t size)
{
    l2g_ring *r = memory;
    if (!data || size > r->bytes) return -1;
    uint64_t w = atomic_load_explicit(&r->write_at, memory_order_relaxed);
    uint64_t rd = atomic_load_explicit(&r->read_at, memory_order_acquire);
    if (w - rd >= r->slots) return 0;
    unsigned char *p = r->data + (w % r->slots) * ((size_t)r->bytes + 4u);
    memcpy(p, &size, 4);
    memcpy(p + 4, data, size);
    atomic_store_explicit(&r->write_at, w + 1, memory_order_release);
    return 1;
}

int l2g_ring_pop(void *memory, void *data, uint32_t capacity)
{
    l2g_ring *r = memory;
    uint64_t rd = atomic_load_explicit(&r->read_at, memory_order_relaxed);
    uint64_t w = atomic_load_explicit(&r->write_at, memory_order_acquire);
    if (w == rd) return 0;
    unsigned char *p = r->data + (rd % r->slots) * ((size_t)r->bytes + 4u);
    uint32_t size;
    memcpy(&size, p, 4);
    if (!data || size > capacity || size > INT_MAX) return -1;
    memcpy(data, p + 4, size);
    atomic_store_explicit(&r->read_at, rd + 1, memory_order_release);
    return (int)size;
}
