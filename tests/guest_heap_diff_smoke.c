// Differential test of the guest heap: replays long random HeapAlloc/HeapFree/
// HeapReAlloc/HeapSize/HeapCreate/HeapDestroy sequences, with guest writes into
// payloads, slack and the bytes past the heap top, against a verbatim copy of
// the previous first-fit list allocator (commit 54925f6) running on a private
// zeroed buffer. Every return value and every heap byte must match.
//
//   codrecomp_guest_heap_diff_smoke            default seeds (ctest)
//   codrecomp_guest_heap_diff_smoke long       many more operations
#include <stdio.h>
#include <stdlib.h>
#include "recomp_rt.h"
#include "runtime/heap_lifecycle.h"

#define HEAP_BASE 0x60000000u
#define HEAP_SIZE 0x10000000u

// ------------------------------------------------ reference (old allocator)
static uint8_t *ref_mem;  // guest [HEAP_BASE, HEAP_BASE + HEAP_SIZE)
#define RG(a) (ref_mem + ((uint32_t)(a) - HEAP_BASE))
static uint32_t ref_top = HEAP_BASE;
typedef struct ref_block {
    uint32_t base, span, size;
    struct ref_block *next;
    uint32_t owner;
} ref_block;
static uint32_t ref_handles[128], ref_next_handle = 0x00710001u;
static int ref_handle_valid(uint32_t handle) {
    if (handle == 0x00710000u) return 1;
    for (unsigned i = 0; i < 128; i++) if (ref_handles[i] == handle && handle) return 1;
    return 0;
}
static ref_block *ref_live[4096], *ref_free_list;
static unsigned ref_hash(uint32_t address) { return (address >> 4) & 4095; }
static ref_block *ref_find(uint32_t address) {
    for (ref_block *b = ref_live[ref_hash(address)]; b; b = b->next)
        if (b->base + 16 == address) return b;
    return NULL;
}
static uint32_t ref_alloc(uint32_t size) {
    uint64_t span64 = 16 + (((uint64_t)(size ? size : 1) + 15) & ~15ull);
    if (span64 > HEAP_SIZE) return 0;
    uint32_t span = (uint32_t)span64;
    ref_block *b = NULL;
    ref_block **link = &ref_free_list;
    while (*link && (*link)->span < span) link = &(*link)->next;
    if (*link) {
        b = *link;
        if (b->span > span) {
            ref_block *rest = malloc(sizeof *rest);
            if (!rest) return 0;
            *rest = (ref_block){b->base + span, b->span - span, 0, b->next, 0};
            *link = rest;
        } else *link = b->next;
    } else {
        if ((uint64_t)ref_top + span > (uint64_t)HEAP_BASE + HEAP_SIZE) return 0;
        b = malloc(sizeof *b); if (!b) return 0;
        b->base = ref_top; ref_top += span;
    }
    b->span = span; b->size = size; b->owner = 0x00710000u;
    uint32_t p = b->base + 16;
    unsigned hash = ref_hash(p); b->next = ref_live[hash]; ref_live[hash] = b;
    memcpy(RG(b->base), &size, 4);
    memset(RG(p), 0, size); return p;
}
static int ref_free(uint32_t address) {
    ref_block **live = &ref_live[ref_hash(address)];
    while (*live && (*live)->base + 16 != address) live = &(*live)->next;
    if (!*live) return 0;
    ref_block *b = *live; *live = b->next; b->size = 0;
    ref_block **link = &ref_free_list, *previous = NULL;
    while (*link && (*link)->base < b->base) { previous = *link; link = &(*link)->next; }
    b->next = *link; *link = b;
    if (b->next && b->base + b->span == b->next->base) {
        ref_block *next = b->next; b->span += next->span; b->next = next->next; free(next);
    }
    if (previous && previous->base + previous->span == b->base) {
        previous->span += b->span; previous->next = b->next; free(b);
    }
    return 1;
}
static uint32_t ref_size(uint32_t address) {
    ref_block *b = ref_find(address); return b ? b->size : UINT32_MAX;
}
static uint32_t ref_realloc(uint32_t address, uint32_t size, uint32_t flags) {
    ref_block *b = ref_find(address); if (!b) return 0;
    if (size <= b->span - 16) {
        if ((flags & 8) && size > b->size) memset(RG(address + b->size), 0, size - b->size);
        b->size = size; memcpy(RG(b->base), &size, 4); return address;
    }
    if (flags & 0x10) return 0;
    uint32_t p = ref_alloc(size); if (!p) return 0;
    ref_find(p)->owner = b->owner;
    memcpy(RG(p), RG(address), b->size < size ? b->size : size);
    ref_free(address); return p;
}
static uint32_t ref_create(void) {
    for (unsigned i = 0; i < 128; i++) if (!ref_handles[i]) {
        if (ref_next_handle == UINT32_MAX) return 0;
        return ref_handles[i] = ref_next_handle++;
    }
    return 0;
}
static int ref_destroy(uint32_t handle) {
    if (!ref_handle_valid(handle) || handle == 0x00710000u) return 0;
    for (unsigned i = 0; i < 4096; i++) {
        ref_block *b = ref_live[i];
        while (b) {
            ref_block *next = b->next;
            if (b->owner == handle) ref_free(b->base + 16);
            b = next;
        }
    }
    for (unsigned i = 0; i < 128; i++) if (ref_handles[i] == handle) ref_handles[i] = 0;
    return 1;
}
static uint32_t ref_owned_alloc(uint32_t handle, uint32_t size) {
    if (!ref_handle_valid(handle)) return 0;
    uint32_t p = ref_alloc(size);
    if (p) ref_find(p)->owner = handle;
    return p;
}
static int ref_owns(uint32_t handle, uint32_t address) {
    ref_block *b = ref_find(address);
    return ref_handle_valid(handle) && b && b->owner == handle;
}

// ------------------------------------------------ driver
static uint64_t rng;
static uint32_t rnd(void) {
    rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
    return (uint32_t)(rng >> 16);
}
static uint32_t rnd_below(uint32_t n) { return n ? rnd() % n : 0; }
static uint32_t rnd_size(void) {
    uint32_t r = rnd_below(1000);
    if (r < 10) return 0;
    if (r < 12) return UINT32_MAX - rnd_below(64);           // always fails
    if (r < 14) return HEAP_SIZE - 16 - rnd_below(64);       // fails once anything is live
    if (r < 650) return 1 + rnd_below(256);
    if (r < 900) return 256 + rnd_below(64 << 10);
    if (r < 995) return (64 << 10) + rnd_below(1 << 20);     // sound buffers
    return (1 << 20) + rnd_below(24 << 20);
}

typedef struct { uint32_t address, handle; } live_t;
static live_t live[8192];
static unsigned live_count;
static uint32_t heaps[16];
static unsigned heap_count;
static uint32_t high;  // highest heap byte ever handed out (== old heap_top)
static unsigned long long checked_bytes, failed_allocs, moved_reallocs;

static int fail(const char *what, unsigned long long op, uint32_t a, uint32_t b) {
    printf("guest heap diff: %s at op %llu (%08x vs %08x)\n", what, op, a, b);
    return 1;
}
static int compare_range(uint32_t begin, uint32_t end, unsigned long long op) {
    if (end <= begin) return 0;
    checked_bytes += end - begin;
    if (memcmp(G(begin), RG(begin), end - begin)) {
        for (uint32_t a = begin; a < end; a++)
            if (*G(a) != *RG(a)) return fail("heap byte differs", op, a, *G(a) << 8 | *RG(a));
    }
    return 0;
}
static int compare_block(uint32_t p, unsigned long long op) {
    uint32_t s = ref_size(p);
    ref_block *b = ref_find(p);
    if (!b || guest_heap_size(p) != s) return fail("block metadata", op, p, s);
    return compare_range(b->base, b->base + b->span, op);
}
static void track_high(uint32_t p) {
    ref_block *b = ref_find(p);
    if (b && b->base + b->span > high) high = b->base + b->span;
}
static uint32_t pick_handle(void) {
    uint32_t r = rnd_below(100);
    if (r < 2) return 0x00710000u + 0x1000u + rnd_below(4);  // invalid handle
    if (!heap_count || r < 60) return 0x00710000u;
    return heaps[rnd_below(heap_count)];
}
static void scribble(uint32_t begin, uint32_t end) {
    if (end <= begin) return;
    uint32_t n = 1 + rnd_below(end - begin > 4096 ? 4096 : end - begin);
    uint32_t at = begin + rnd_below(end - begin - n + 1);
    uint8_t v = (uint8_t)rnd() | 1;
    memset(G(at), v, n); memset(RG(at), v, n);
}

static int run(uint64_t seed, unsigned long long ops) {
    rng = seed;
    for (unsigned long long op = 0; op < ops; op++) {
        uint32_t r = rnd_below(1000);
        unsigned pressure = live_count > 3000 ? 300 : 0;
        if (r < 380 - pressure / 2 && live_count < 8192) {
            uint32_t h = pick_handle(), size = rnd_size();
            uint32_t p = guest_heap_owned_alloc(h, size), q = ref_owned_alloc(h, size);
            if (p != q) return fail("HeapAlloc address", op, p, q);
            failed_allocs += !p;
            if (p) {
                live[live_count++] = (live_t){p, h};
                track_high(p);
                if (compare_block(p, op)) return 1;
            }
        } else if (r < 700) {
            if (!live_count) continue;
            unsigned i = rnd_below(live_count);
            uint32_t h = live[i].handle, a = live[i].address;
            uint32_t mode = rnd_below(100);
            if (mode < 3) a += 16;                               // not a block start
            else if (mode < 5) h = h == 0x00710000u && heap_count ? heaps[0] : 0x00710000u;
            int x = guest_heap_owned_free(h, a), y = ref_owns(h, a) ? ref_free(a) : 0;
            if (x != y) return fail("HeapFree result", op, (uint32_t)x, (uint32_t)y);
            if (x) live[i] = live[--live_count];
        } else if (r < 850) {
            if (!live_count) continue;
            unsigned i = rnd_below(live_count);
            uint32_t h = live[i].handle, a = live[i].address, size;
            static const uint32_t flag_set[4] = {0, 8, 0x10, 0x18};
            uint32_t flags = flag_set[rnd_below(4)], cur = ref_size(a), m = rnd_below(100);
            if (m < 40) size = cur ? rnd_below(cur + 1) : 0;                 // shrink
            else if (m < 70) size = cur + rnd_below(16);                    // slack
            else if (m < 97) size = cur + rnd_below(cur < (1u << 20) ? cur * 2 + 64 : 1u << 20);
            else size = rnd_size();
            uint32_t p = guest_heap_owned_realloc(h, a, size, flags);
            uint32_t q = ref_owns(h, a) ? ref_realloc(a, size, flags) : 0;
            if (p != q) return fail("HeapReAlloc address", op, p, q);
            moved_reallocs += p && p != a;
            if (p) {
                live[i].address = p;
                track_high(p);
                if (compare_block(p, op)) return 1;
            }
        } else if (r < 880) {
            uint32_t a = live_count ? live[rnd_below(live_count)].address : HEAP_BASE + 16;
            uint32_t h = rnd_below(10) ? (live_count ? live[rnd_below(live_count)].handle : 0x00710000u)
                                       : 0x00710000u;
            uint32_t x = guest_heap_owned_size(h, a), y = ref_owns(h, a) ? ref_size(a) : UINT32_MAX;
            if (x != y) return fail("HeapSize", op, x, y);
        } else if (r < 985) {
            if (!live_count) continue;
            uint32_t a = live[rnd_below(live_count)].address;
            ref_block *b = ref_find(a);
            if (rnd_below(4)) scribble(a, a + b->size);
            else scribble(a, b->base + b->span);                 // payload slack too
            if (high & 4095) {                                   // committed bytes past the top
                uint32_t page_end = (high & ~4095u) + 4096;
                if (rnd_below(8) == 0 && guest_committed(high)) scribble(high, page_end);
            }
        } else if (r < 993) {
            if (heap_count < 16) {
                uint32_t x = guest_heap_create(), y = ref_create();
                if (x != y) return fail("HeapCreate", op, x, y);
                if (x) heaps[heap_count++] = x;
            }
        } else {
            if (!heap_count) continue;
            unsigned i = rnd_below(heap_count);
            uint32_t h = rnd_below(20) ? heaps[i] : 0x00710000u;
            int x = guest_heap_destroy(h), y = ref_destroy(h);
            if (x != y) return fail("HeapDestroy", op, (uint32_t)x, (uint32_t)y);
            if (x) {
                heaps[i] = heaps[--heap_count];
                for (unsigned j = 0; j < live_count;)
                    if (live[j].handle == h) live[j] = live[--live_count]; else j++;
            }
        }
        if (op % 50000 == 49999 && compare_range(HEAP_BASE, high, op)) return 1;
    }
    for (unsigned i = 0; i < live_count; i++) {
        uint32_t s = guest_heap_size(live[i].address);
        if (s != ref_size(live[i].address)) return fail("final HeapSize", ops, live[i].address, s);
    }
    return compare_range(HEAP_BASE, high, ops);
}

int main(int argc, char **argv) {
    int long_run = argc > 1 && !strcmp(argv[1], "long");
    guest_init();
    ref_mem = calloc(1, HEAP_SIZE);
    if (!ref_mem) { puts("guest heap diff: no reference buffer"); return 2; }
    // One process, one heap: every seed continues on the state the previous
    // one left behind, which keeps fragmentation growing across seeds.
    static const uint64_t seeds[] = {0x9e3779b97f4a7c15ull, 0x0123456789abcdefull,
                                     0xdeadbeefcafef00dull, 0x5151515151515151ull};
    unsigned long long per_seed = long_run ? 1500000ull : 100000ull, total = 0;
    for (unsigned s = 0; s < sizeof seeds / sizeof *seeds; s++) {
        if (run(seeds[s], per_seed)) return 1;
        total += per_seed;
        // Drain half of the survivors so the next seed sees a fragmented heap.
        for (unsigned i = 0; i < live_count; i += 2) {
            int x = guest_heap_owned_free(live[i].handle, live[i].address);
            int y = ref_owns(live[i].handle, live[i].address) ? ref_free(live[i].address) : 0;
            if (x != y || !x) return fail("drain", total, live[i].address, (uint32_t)y);
            live[i] = live[--live_count];
        }
    }
    printf("guest heap diff passed: %llu ops, %llu failed allocs, %llu moved reallocs, "
           "%u live, top %08x, %llu MiB compared\n", total, failed_allocs, moved_reallocs,
           live_count, high, checked_bytes >> 20);
    return 0;
}
