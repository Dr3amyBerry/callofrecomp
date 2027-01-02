// Portable runtime for recompiled 32-bit x86 modules: guest address space,
// multi-module dispatch, host thunks and a PE section loader.
#include "recomp_rt.h"
#include "guest_addresses.h"
#include "module_lifecycle.h"
#include "heap_lifecycle.h"
#include "dispatch_index.h"
#include "pe_loader_bounds.h"
#include "commit_runs.h"
#include "gl_mt.h"
#ifdef CODRECOMP_NATIVE_X87_REGION
#include "native_x87_bridge.h"
#include <signal.h>
#include <ucontext.h>
static int native_x87_enabled;
static struct sigaction native_previous_segv,native_previous_bus;
#endif
#include "ui_aspect.h"
#if defined(CODRECOMP_HOT_X87_FASTPATH)
#include "hot_x87_transform.h"
#endif
#if defined(CODRECOMP_CFG14_GEOM_REGION)
#include "cfg_hot_regions.h"
#endif

#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <strings.h>
#if defined(__i386__) || defined(__x86_64__)
#include <x86intrin.h>
#endif

#ifdef _WIN32
#include <windows.h>
#else
#include <signal.h>
#include <sys/mman.h>
#include <unistd.h>
#include <time.h>
#endif

uint8_t *MEM;
uint8_t R[0x2000];
uint8_t U[0x400000];
uint32_t PC;
int recomp_miss;
int recomp_depth;  // nesting of direct chunk calls (pcode2c --fast-direct-calls)

#define THUNK_BASE GUEST_THUNK_BASE
#define THUNK_MAX 4096
#define HEAP_BASE 0x60000000u
#ifndef CODRECOMP_HEAP_SIZE
#define CODRECOMP_HEAP_SIZE 0x10000000u
#endif
#define HEAP_SIZE CODRECOMP_HEAP_SIZE
#ifndef CODRECOMP_STACK_TOP  // another game's modules can be linked over the default stack
#define CODRECOMP_STACK_TOP 0x10100000u
#endif
#define STACK_TOP CODRECOMP_STACK_TOP
#define STACK_SIZE 0x00400000u
// The full stack is 0x0FD00000..0x10100000. Keep host service pages below it.
#define SCRATCH 0x0FC00000u
#define TIB 0x0FC10000u

void guest_fatal(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("FATAL pc=%08x: ", PC);
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
    fflush(stdout);
    exit(5);
}

void unsupported(const char *what) { guest_fatal("unsupported %s", what); }

#ifdef CODRECOMP_X87_DOUBLE_SLOTS
// Referenced by every module translated with pcode2c --x87-double-slots: a
// runtime built without the define does not link with them.
const int recomp_x87_double_slots_abi = 1;
#endif

u128 cpuid_ptr(void) { return SCRATCH; }  // zeroed: report no CPU features

u128 rdtsc_val(void) {
    if (shim_realtime) {
#if defined(__i386__) || defined(__x86_64__)
        return __rdtsc();
#else
        return host_counter(); // portable virtual 1-GHz counter
#endif
    }
    static uint64_t t;
    return t += 1000;
}

// ---------------------------------------------------------------- memory

static uint8_t committed[1u << 20];  // one flag per 4 KiB page

void guest_commit(uint32_t addr, uint32_t size) {
    if ((uint64_t)addr + size > (1ull << 32)) guest_fatal("commit outside guest memory");
    uint32_t first = addr >> 12, last = (uint32_t)(((uint64_t)addr + size + 4095) >> 12);
    uint32_t cursor = first, p, count;
    while (commit_next_run(committed, &cursor, last, &p, &count)) {
        size_t length = (size_t)count << 12;
#ifdef _WIN32
        if (!VirtualAlloc(MEM + ((uint64_t)p << 12), length, MEM_COMMIT, PAGE_READWRITE))
#else
        if (mprotect(MEM + ((uint64_t)p << 12), length, PROT_READ | PROT_WRITE))
#endif
            guest_fatal("commit failed at %08x", p << 12);
        memset(committed + p, 1, count);
    }
}

int guest_committed(uint32_t addr) { return committed[addr >> 12]; }

/* "Allow cheats" of the settings, off by default (tests: CODRECOMP_FORCE_CHEATS=1,
 * set when profile/force_cheats exists): CoD 1.5 SP rejects cheat commands even with sv_cheats 1 at start.
 * gamex86 CheatsOk (0x20016bf0) reads its vmCvar copy of sv_cheats at
 * 0x2029762c, refreshed from the engine only when the cvar changes, so writing
 * 1 there once per frame makes god, give, notarget and noclip work. */
static volatile int cheats_allowed;
void guest_allow_cheats(int allowed) { cheats_allowed = allowed != 0; }
void guest_debug_force_cheats(void) {
    static int enabled = -1;
    if (enabled < 0) { const char *v = getenv("CODRECOMP_FORCE_CHEATS"); enabled = v && v[0] == '1'; }
    static int applied;
    const int on = enabled || cheats_allowed;
    if ((!on && !applied) || !MEM || !guest_committed(GAME_CHEATS_INTEGER)) return;
    if (mem32(GAME_CHEATS_INTEGER) != (uint32_t)on) wr(G(GAME_CHEATS_INTEGER), 4, (uint32_t)on);
    applied = on;
}

/* Guest heap. Observable contract (tests/guest_heap_diff_smoke.c replays it
 * against the previous list-based allocator): every block is a 16-byte header
 * (requested size at base) followed by the payload, spans are 16-byte multiples
 * carved first-fit by lowest address from the free space below heap_top and
 * then from heap_top, adjacent free spans always coalesce, and the payload's
 * first `size` bytes read as zero whatever the HEAP_ZERO_MEMORY flag says.
 *
 * Free spans live in a treap ordered by address and augmented with the largest
 * span of each subtree, so first fit, neighbour lookup and coalescing are
 * O(log n) instead of a walk of the whole free list. Treap priorities only
 * shape the tree; they never change which span is chosen. */
static uint32_t heap_top = HEAP_BASE;
typedef struct heap_block {
    uint32_t base, span, size, owner;
    uint32_t max_span, prio;          // free treap only
    struct heap_block *next;          // live hash chain, spare node list
    struct heap_block *left, *right;  // free treap only
} heap_block;
static uint32_t heap_handles[128], next_heap_handle = 0x00710001u;
static int heap_handle_valid(uint32_t handle) {
    if (handle == 0x00710000u) return 1;
    for (unsigned i = 0; i < 128; i++) if (heap_handles[i] == handle && handle) return 1;
    return 0;
}
#define HEAP_LIVE_BUCKETS 65536u
static heap_block *heap_live[HEAP_LIVE_BUCKETS], *heap_free_root, *heap_spare;
static uint32_t heap_prio_state = 0x9e3779b9u;
static unsigned heap_hash(uint32_t address) { return (address >> 4) & (HEAP_LIVE_BUCKETS - 1); }
static heap_block *heap_find(uint32_t address) {
    for (heap_block *b = heap_live[heap_hash(address)]; b; b = b->next)
        if (b->base + 16 == address) return b;
    return NULL;
}
static heap_block *heap_node(void) {
    heap_block *b = heap_spare;
    if (b) { heap_spare = b->next; return b; }
    enum { CHUNK = 1024 };
    heap_block *chunk = malloc(CHUNK * sizeof *chunk);
    if (!chunk) return NULL;
    for (unsigned i = 1; i + 1 < CHUNK; i++) chunk[i].next = &chunk[i + 1];
    chunk[CHUNK - 1].next = NULL; heap_spare = &chunk[1];
    return chunk;
}
static void heap_release(heap_block *b) { b->next = heap_spare; heap_spare = b; }
static uint32_t heap_max(const heap_block *t) { return t ? t->max_span : 0; }
static void heap_pull(heap_block *t) {
    uint32_t m = t->span, l = heap_max(t->left), r = heap_max(t->right);
    if (l > m) m = l;
    if (r > m) m = r;
    t->max_span = m;
}
static heap_block *heap_merge(heap_block *a, heap_block *b) { // every key of a < every key of b
    if (!a) return b;
    if (!b) return a;
    if (a->prio > b->prio) { a->right = heap_merge(a->right, b); heap_pull(a); return a; }
    b->left = heap_merge(a, b->left); heap_pull(b); return b;
}
static void heap_split(heap_block *t, uint32_t key, heap_block **lo, heap_block **hi) {
    if (!t) { *lo = *hi = NULL; return; }
    if (t->base < key) { heap_split(t->right, key, &t->right, hi); heap_pull(t); *lo = t; }
    else { heap_split(t->left, key, lo, &t->left); heap_pull(t); *hi = t; }
}
static heap_block *heap_insert(heap_block *t, heap_block *n) {
    if (!t) return n;
    if (n->prio > t->prio) { heap_split(t, n->base, &n->left, &n->right); heap_pull(n); return n; }
    if (n->base < t->base) t->left = heap_insert(t->left, n); else t->right = heap_insert(t->right, n);
    heap_pull(t); return t;
}
static heap_block *heap_erase(heap_block *t, uint32_t key) {
    if (t->base == key) return heap_merge(t->left, t->right);
    if (key < t->base) t->left = heap_erase(t->left, key); else t->right = heap_erase(t->right, key);
    heap_pull(t); return t;
}
static void heap_refresh(heap_block *t, uint32_t key) { // span of the node at key changed
    if (key < t->base) heap_refresh(t->left, key);
    else if (key > t->base) heap_refresh(t->right, key);
    heap_pull(t);
}
static heap_block *heap_first_fit(uint32_t span) { // lowest-address free span >= span
    heap_block *t = heap_free_root;
    if (heap_max(t) < span) return NULL;
    for (;;) {
        if (heap_max(t->left) >= span) t = t->left;
        else if (t->span >= span) return t;
        else t = t->right;
    }
}
/* Zero [p, p + size) before guest_commit: pages committed only now were never
 * writable, so they already read as zero and are left untouched. */
static void heap_clear(uint32_t p, uint32_t size) {
    uint32_t end = p + size;
    while (p < end) {
        uint8_t c = committed[p >> 12];
        uint32_t stop = p;
        do stop = (stop & ~4095u) + 4096; while (stop < end && committed[stop >> 12] == c);
        if (stop > end) stop = end;
        if (c) memset(G(p), 0, stop - p);
        p = stop;
    }
}
// `keep` leading payload bytes are about to be overwritten by the caller.
static uint32_t heap_alloc(uint32_t size, uint32_t keep) {
    uint64_t span64 = 16 + (((uint64_t)(size ? size : 1) + 15) & ~15ull);
    if (span64 > HEAP_SIZE) return 0;
    uint32_t span = (uint32_t)span64;
    heap_block *b, *f = heap_first_fit(span);
    if (f) {
        if (f->span > span) {
            if (!(b = heap_node())) return 0;
            b->base = f->base; f->base += span; f->span -= span;
            heap_refresh(heap_free_root, f->base);
        } else { heap_free_root = heap_erase(heap_free_root, f->base); b = f; }
    } else {
        if ((uint64_t)heap_top + span > (uint64_t)HEAP_BASE + HEAP_SIZE) return 0;
        if (!(b = heap_node())) return 0;
        b->base = heap_top; heap_top += span;
    }
    b->span = span; b->size = size; b->owner = 0x00710000u;
    uint32_t p = b->base + 16;
    unsigned hash = heap_hash(p); b->next = heap_live[hash]; heap_live[hash] = b;
    if (keep < size) heap_clear(p + keep, size - keep);
    guest_commit(b->base, span); wr(G(b->base), 4, size);
    return p;
}
uint32_t guest_heap_alloc(uint32_t size) { return heap_alloc(size, 0); }
/* Inside the heap as used so far: its pages are never taken back. */
int guest_heap_holds(uint32_t address, uint32_t size) {
    return address >= HEAP_BASE && address <= heap_top && size <= heap_top - address;
}
int guest_heap_free(uint32_t address) {
    heap_block **live = &heap_live[heap_hash(address)];
    while (*live && (*live)->base + 16 != address) live = &(*live)->next;
    if (!*live) return 0;
    heap_block *b = *live, *pred = NULL, *succ = NULL; *live = b->next;
    for (heap_block *t = heap_free_root; t;) {
        if (t->base < b->base) { pred = t; t = t->right; } else { succ = t; t = t->left; }
    }
    int join_next = succ && b->base + b->span == succ->base;
    int join_prev = pred && pred->base + pred->span == b->base;
    if (join_prev) {
        pred->span += b->span;
        if (join_next) {
            pred->span += succ->span;
            heap_free_root = heap_erase(heap_free_root, succ->base);
            heap_release(succ);
        }
        heap_refresh(heap_free_root, pred->base);
        heap_release(b);
    } else if (join_next) {
        succ->base = b->base; succ->span += b->span; // still between pred and succ's successor
        heap_refresh(heap_free_root, succ->base);
        heap_release(b);
    } else {
        b->size = 0; b->left = b->right = NULL; b->max_span = b->span;
        heap_prio_state ^= heap_prio_state << 13; heap_prio_state ^= heap_prio_state >> 17;
        heap_prio_state ^= heap_prio_state << 5; b->prio = heap_prio_state;
        heap_free_root = heap_insert(heap_free_root, b);
    }
    return 1;
}
uint32_t guest_heap_size(uint32_t address) {
    heap_block *b = heap_find(address); return b ? b->size : UINT32_MAX;
}
uint32_t guest_heap_realloc(uint32_t address, uint32_t size, uint32_t flags) {
    heap_block *b = heap_find(address); if (!b) return 0;
    if (size <= b->span - 16) {
        if ((flags & 8) && size > b->size) memset(G(address + b->size), 0, size - b->size);
        b->size = size; wr(G(b->base), 4, size); return address;
    }
    if (flags & 0x10) return 0; // HEAP_REALLOC_IN_PLACE_ONLY
    uint32_t copy = b->size < size ? b->size : size;
    uint32_t p = heap_alloc(size, copy); if (!p) return 0;
    heap_find(p)->owner = b->owner;
    memcpy(G(p), G(address), copy);
    guest_heap_free(address); return p;
}

uint32_t guest_heap_create(void) {
    for (unsigned i = 0; i < 128; i++) if (!heap_handles[i]) {
        if (next_heap_handle == UINT32_MAX) return 0;
        return heap_handles[i] = next_heap_handle++;
    }
    return 0;
}
int guest_heap_destroy(uint32_t handle) {
    if (!heap_handle_valid(handle) || handle == 0x00710000u) return 0;
    for (unsigned i = 0; i < HEAP_LIVE_BUCKETS; i++) {
        heap_block *b = heap_live[i];
        while (b) {
            heap_block *next = b->next;
            if (b->owner == handle) guest_heap_free(b->base + 16);
            b = next;
        }
    }
    for (unsigned i = 0; i < 128; i++) if (heap_handles[i] == handle) heap_handles[i] = 0;
    return 1;
}
uint32_t guest_heap_owned_alloc(uint32_t handle, uint32_t size) {
    if (!heap_handle_valid(handle)) return 0;
    uint32_t p = guest_heap_alloc(size);
    if (p) heap_find(p)->owner = handle;
    return p;
}
static int heap_owns(uint32_t handle, uint32_t address) {
    heap_block *b = heap_find(address);
    return heap_handle_valid(handle) && b && b->owner == handle;
}
int guest_heap_owned_free(uint32_t handle, uint32_t address) {
    return heap_owns(handle, address) ? guest_heap_free(address) : 0;
}
uint32_t guest_heap_owned_size(uint32_t handle, uint32_t address) {
    return heap_owns(handle, address) ? guest_heap_size(address) : UINT32_MAX;
}
uint32_t guest_heap_owned_realloc(uint32_t handle, uint32_t address, uint32_t size, uint32_t flags) {
    return heap_owns(handle, address) ? guest_heap_realloc(address, size, flags) : 0;
}

uint32_t guest_alloc(uint32_t size) {
    uint32_t p = guest_heap_alloc(size);
    if (!p) guest_fatal("guest heap exhausted (%u bytes)", size);
    return p;
}

// Virtual reservations are independent of the CRT heap and module images.
#define VIRTUAL_BASE 0x80000000u
#define VIRTUAL_END  0xF0000000ull
typedef struct virtual_region {
    uint32_t base, size;
    struct virtual_region *next;
} virtual_region;
static virtual_region *virtual_regions;
static void guest_decommit(uint32_t base, uint32_t size) {
    if (!size) return;
#ifdef _WIN32
    if (!VirtualFree(MEM + base, size, MEM_DECOMMIT)) guest_fatal("decommit failed");
#else
    if (madvise(MEM + base, size, MADV_DONTNEED) || mprotect(MEM + base, size, PROT_NONE))
        guest_fatal("decommit failed");
#endif
    memset(committed + (base >> 12), 0, size >> 12);
}
static virtual_region *virtual_find(uint32_t base, uint64_t end) {
    for (virtual_region *r = virtual_regions; r; r = r->next)
        if (base >= r->base && base < (uint64_t)r->base + r->size
                && end <= (uint64_t)r->base + r->size) return r;
    return NULL;
}
uint32_t guest_virtual_alloc(uint32_t address, uint32_t size, uint32_t flags) {
    if (!size || !(flags & 0x3000) || (flags & ~0x103000u)) return 0;
    uint64_t end = (uint64_t)address + size;
    if (end > (1ull << 32)) return 0;
    uint32_t base = address & ~4095u;
    uint64_t rounded_end = (end + 4095) & ~4095ull;
    if (!address || (flags & 0x2000)) {
        if (address) base = address & ~65535u;
        else {
            base = VIRTUAL_BASE;
            for (virtual_region *r = virtual_regions; r; r = r->next) {
                if ((uint64_t)base + ((size + 4095ull) & ~4095ull) <= r->base) break;
                base = (uint32_t)(((uint64_t)r->base + r->size + 65535) & ~65535ull);
            }
            rounded_end = (uint64_t)base + ((size + 4095ull) & ~4095ull);
        }
        if (base < VIRTUAL_BASE || rounded_end > VIRTUAL_END) return 0;
        virtual_region **link = &virtual_regions;
        while (*link && (*link)->base < base) {
            if ((uint64_t)(*link)->base + (*link)->size > base) return 0;
            link = &(*link)->next;
        }
        if (*link && rounded_end > (*link)->base) return 0;
        virtual_region *r = malloc(sizeof *r); if (!r) return 0;
        *r = (virtual_region){base, (uint32_t)(rounded_end - base), *link}; *link = r;
    } else if (!virtual_find(base, rounded_end)) return 0;
    if (flags & 0x1000) guest_commit(base, (uint32_t)(rounded_end - base));
    return base;
}
int guest_virtual_free(uint32_t address, uint32_t size, uint32_t flags) {
    virtual_region *r = virtual_find(address, (uint64_t)address + size);
    if (!r) return 0;
    if (flags == 0x8000) {
        if (size || address != r->base) return 0;
        guest_decommit(r->base, r->size);
        virtual_region **link = &virtual_regions; while (*link != r) link = &(*link)->next;
        *link = r->next; free(r); return 1;
    }
    if (flags != 0x4000) return 0;
    uint32_t base = address & ~4095u;
    uint64_t end = ((uint64_t)address + size + 4095) & ~4095ull;
    if (!size) { if (address != r->base) return 0; end = (uint64_t)r->base + r->size; }
    if (end > (uint64_t)r->base + r->size) return 0;
    guest_decommit(base, (uint32_t)(end - base)); return 1;
}

uint32_t guest_strdup(const char *s) {
    uint32_t n = (uint32_t)strlen(s), p = guest_alloc(n + 2);  // double NUL for env blocks
    memcpy(G(p), s, n);
    return p;
}

static struct { uint32_t pc, esp, seh; } fault_history[64];
static uint32_t fault_history_count;
static int trace_fault;
static void on_fault_report(uint64_t host_addr) {
    printf("CRASH guest_addr=%08llx pc=%08x\n", (unsigned long long)(host_addr - (uint64_t)(uintptr_t)MEM), PC);
    printf("REG eax=%08x ecx=%08x edx=%08x ebx=%08x esp=%08x ebp=%08x esi=%08x edi=%08x\n",
        reg32(0), reg32(4), reg32(8), reg32(12), reg32(16), reg32(20), reg32(24), reg32(28));
    uint32_t count = fault_history_count < 64 ? fault_history_count : 64;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t slot = (fault_history_count - count + i) & 63;
        printf("TRACE pc=%08x esp=%08x seh=%08x\n", fault_history[slot].pc, fault_history[slot].esp, fault_history[slot].seh);
    }
    fflush(stdout);
}

#ifdef _WIN32
static LONG CALLBACK on_fault(EXCEPTION_POINTERS *e) {
    if (e->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION) return EXCEPTION_CONTINUE_SEARCH;
    on_fault_report(e->ExceptionRecord->ExceptionInformation[1]);
    ExitProcess(3);
    return EXCEPTION_CONTINUE_SEARCH;
}
#else
static void on_fault(int sig, siginfo_t *info, void *ctx) {
#if defined(CODRECOMP_NATIVE_X87_REGION) && defined(__ANDROID__)
    const native_x87_context *active=native_x87_active;
    ucontext_t *u=ctx;
    x87_native_state state;uint32_t guest_pc;
    if(active && u->uc_mcontext.fpregs &&
       native_x87_decode_fault(active,(uintptr_t)u->uc_mcontext.gregs[REG_RIP],
          (const uint8_t *)u->uc_mcontext.fpregs,&state,&guest_pc)) {
        x87_native_state_to_registers(R,&state);PC=guest_pc;
        on_fault_report((uint64_t)(uintptr_t)info->si_addr);_exit(3);
    }
    /* Preserve Android/ART's existing signal ownership for unrelated faults. */
    const struct sigaction *previous=sig==SIGBUS?&native_previous_bus:&native_previous_segv;
    if(previous->sa_handler==SIG_IGN) return;
    if(previous->sa_handler==SIG_DFL) {
        sigaction(sig,previous,NULL);raise(sig);return;
    }
    if(previous->sa_flags&SA_SIGINFO) previous->sa_sigaction(sig,info,ctx);
    else previous->sa_handler(sig);
    return;
#endif
    (void)sig;
    (void)ctx;
    on_fault_report((uint64_t)(uintptr_t)info->si_addr);
    _exit(3);
}
#endif

void guest_init(void) {
#ifdef CODRECOMP_NATIVE_X87_REGION
    native_x87_enabled=getenv("CODRECOMP_NATIVE_X87_REGION")!=NULL;
    printf("codrecomp: native x87 enabled=%d\n",native_x87_enabled);
    if(native_x87_enabled) {
        struct sigaction native_action={0};
        native_action.sa_sigaction=on_fault;
        native_action.sa_flags=SA_SIGINFO|SA_ONSTACK;
        sigemptyset(&native_action.sa_mask);
        sigaction(SIGSEGV,&native_action,&native_previous_segv);
        sigaction(SIGBUS,&native_action,&native_previous_bus);
    }
#endif
    trace_fault = getenv("CODRECOMP_TRACE_FAULT") != NULL;
    fault_history_count = 0;
#ifdef _WIN32
    MEM = VirtualAlloc(NULL, 1ull << 32, MEM_RESERVE, PAGE_NOACCESS);
    AddVectoredExceptionHandler(1, on_fault);
#else
    MEM = mmap(NULL, 1ull << 32, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (MEM == MAP_FAILED) MEM = NULL;
#ifndef __ANDROID__
    // Android's managed runtime/native bridge owns fault signals. Installing a
    // guest-only handler process-wide interferes with Java/native transitions.
    struct sigaction sa = {0};
    sa.sa_sigaction = on_fault;
    sa.sa_flags = SA_SIGINFO;
    sigaction(SIGSEGV, &sa, NULL);
    sigaction(SIGBUS, &sa, NULL);
#endif
#endif
    if (!MEM) guest_fatal("cannot reserve 4 GiB guest space");
    // Ghidra x86 register layout / FINIT state. CRT control-word updates retain
    // exception-mask bits; zero would incorrectly enable every x87 exception.
    wr(R + 0x10a0, 2, 0x037f); // FPUControlWord
    wr(R + 0x10a2, 2, 0);      // FPUStatusWord
    wr(R + 0x10a4, 2, 0xffff); // FPUTagWord: all registers empty
    guest_commit(STACK_TOP - STACK_SIZE, STACK_SIZE);
    guest_commit(SCRATCH, 0x1000);
    // Minimal thread information block for fs:[...]: empty SEH chain, stack bounds, self pointer.
    guest_commit(TIB, 0x1000);
    wr(G(TIB + 0x00), 4, 0xFFFFFFFFu);
    wr(G(TIB + 0x04), 4, STACK_TOP);
    wr(G(TIB + 0x08), 4, STACK_TOP - STACK_SIZE);
    wr(G(TIB + 0x18), 4, TIB);
    set_reg32(REG_FS_OFFSET, TIB);
    set_reg32(REG_ESP, STACK_TOP - 64);
}

// ---------------------------------------------------------------- thunks

typedef struct { const char *dll, *name; thunk_fn fn; int pop; } thunk_slot;
static thunk_slot thunks[THUNK_MAX];
static int thunk_count;
static const thunk_def *shim_tables[64];
static int shim_table_count;

void shims_register(const thunk_def *table) { shim_tables[shim_table_count++] = table; }

uint32_t thunk_address(const char *dll, const char *name, thunk_fn fn, int pop) {
    const thunk_fn direct = fn;
    if (!strncmp(name, "gl", 2) && !strcasecmp(dll, "opengl32.dll") && gl_mt_wanted()) fn = gl_mt_call;
    for (int i = 0; i < thunk_count; i++)
        if (thunks[i].fn == fn && !strcasecmp(thunks[i].dll, dll) && !strcmp(thunks[i].name, name))
            return THUNK_BASE + 16 * i;
    if (thunk_count == THUNK_MAX) guest_fatal("too many thunks");
    thunks[thunk_count] = (thunk_slot){dll, name, fn, pop};
    if (fn == gl_mt_call) gl_mt_bind(thunk_count, name, direct, pop);
    return THUNK_BASE + 16 * thunk_count++;
}

int gl_mt_slot_now(void) { return (int)((PC - THUNK_BASE) / 16); }

static uint32_t missing_import(uint32_t esp) {
    thunk_slot *t = &thunks[(PC - THUNK_BASE) / 16];
    guest_fatal("import %s!%s not implemented (ret=%08x)", t->dll, t->name, mem32(esp));
    return 0;
}

uint32_t shim_lookup(const char *dll, const char *name) {
    for (int t = 0; t < shim_table_count; t++)
        for (const thunk_def *d = shim_tables[t]; d->name; d++)
            if (!strcasecmp(d->dll, dll) && !strcmp(d->name, name)) return thunk_address(d->dll, d->name, d->fn, d->pop);
    return 0;
}

// Host-provided DLLs (e.g. opengl32.dll) loadable through LoadLibraryA.
static const char *host_dlls[16];
static int host_dll_count;
#define HOST_DLL_BASE 0x7F000000u

void host_dll_register(const char *name) { host_dlls[host_dll_count++] = name; }

static void dll_basename(const char *in, char *out, size_t cap) {
    const char *b = in;
    for (const char *p = in; *p; p++)
        if (*p == '\\' || *p == '/') b = p + 1;
    snprintf(out, cap, "%s%s", b, strchr(b, '.') ? "" : ".dll");
}

uint32_t host_dll_handle(const char *name) {
    char base[128];
    dll_basename(name, base, sizeof base);
    for (int i = 0; i < host_dll_count; i++)
        if (!strcasecmp(host_dlls[i], base)) return HOST_DLL_BASE + 0x10000u * (uint32_t)i;
    return 0;
}

uint32_t host_dll_proc(uint32_t handle, const char *name) {
    uint32_t i = (handle - HOST_DLL_BASE) / 0x10000u;
    if (handle < HOST_DLL_BASE || i >= (uint32_t)host_dll_count) return 0;
    return shim_lookup(host_dlls[i], name);
}

static uint32_t resolve_import(const char *dll, const char *name) {
    uint32_t t = shim_lookup(dll, name);
    if (t) return t;
    const recomp_module *m = module_by_name(dll);
    if (m) {
        uint32_t va = module_export(m, name);
        if (va) return va;
    }
    return thunk_address(dll, name, missing_import, 0);
}

// ---------------------------------------------------------------- modules

static const recomp_module *loaded[16];
static unsigned loaded_references[16];
static int loaded_count;
static struct { const recomp_module *m; const char *path; } available[16];
static int available_count;
static recomp_chunk all_chunks[4096];
static int all_chunk_count;
static dispatch_index code_index;

#if defined(__ANDROID__) && defined(CODRECOMP_CPU_PROFILING)
#include "profile_sampler.h"
/* Local, opt-in CPU diagnostics. Sample calls rather than logging each branch. */
static int cpu_profile = -1;
static uint32_t profile_sequence = UINT32_C(0x9e3779b9);
enum { PROFILE_SLOTS = 4096 + THUNK_MAX };
static uint64_t profile_time[PROFILE_SLOTS], profile_count[PROFILE_SLOTS], profile_report;
static uint64_t profile_clock(int clock) {
    struct timespec t;
    clock_gettime(clock, &t);
    return (uint64_t)t.tv_sec * 1000000000u + t.tv_nsec;
}
static uint64_t profile_begin(void) {
    if (cpu_profile < 0) cpu_profile = getenv("CODRECOMP_CPU_STATS") != NULL;
    return cpu_profile && profile_sampler_next(&profile_sequence)
        ? profile_clock(CLOCK_THREAD_CPUTIME_ID) : 0;
}
static void profile_end(unsigned slot, uint64_t start) {
    if (!start) return;
    profile_time[slot] += profile_clock(CLOCK_THREAD_CPUTIME_ID) - start;
    profile_count[slot]++;
    uint64_t now = profile_clock(CLOCK_MONOTONIC);
    if (!profile_report) profile_report = now;
    if (now - profile_report < 5000000000ull) return;
    for (int rank = 0; rank < 6; rank++) {
        unsigned best = 0;
        for (unsigned i = 1; i < PROFILE_SLOTS; i++)
            if (profile_time[i] > profile_time[best]) best = i;
        if (!profile_time[best]) break;
        if (best >= 4096) {
            thunk_slot *host = &thunks[best - 4096];
            fprintf(stdout, "cpu sample: host %s!%s time_us=%llu calls=%llu\n",
                host->dll, host->name, (unsigned long long)(profile_time[best] / 1000),
                (unsigned long long)profile_count[best]);
        } else {
            fprintf(stdout, "cpu sample: chunk %08x-%08x time_us=%llu calls=%llu\n",
                all_chunks[best].start, all_chunks[best].end,
                (unsigned long long)(profile_time[best] / 1000),
                (unsigned long long)profile_count[best]);
        }
        profile_time[best] = 0;
    }
    memset(profile_time, 0, sizeof profile_time);
    memset(profile_count, 0, sizeof profile_count);
    profile_report = now;
}
#else
#define profile_begin() 0
#define profile_end(slot, start) ((void)0)
#endif

const recomp_module *module_by_name(const char *name) {
    for (int i = 0; i < loaded_count; i++)
        if (!strcasecmp(loaded[i]->name, name)) return loaded[i];
    return NULL;
}

const recomp_module *module_loaded_at(uint32_t base) {
    for (int i = 0; i < loaded_count; i++)
        if (loaded[i]->image_base == base) return loaded[i];
    return NULL;
}

uint32_t module_export(const recomp_module *m, const char *name) {
    for (const recomp_export *e = m->exports; e->name; e++)
        if (!strcmp(e->name, name)) return e->va;
    return 0;
}

void module_register_available(const recomp_module *m, const char *path) {
    available[available_count].m = m;
    available[available_count++].path = path;
}

const char *module_available_path(const char *name, const recomp_module **out) {
    for (int i = 0; i < available_count; i++) {
        const char *base = strrchr(name, '\\');
        base = base ? base + 1 : name;
        const char *base2 = strrchr(base, '/');
        base = base2 ? base2 + 1 : base;
        if (!strcasecmp(available[i].m->name, base)) {
            *out = available[i].m;
            return available[i].path;
        }
    }
    return NULL;
}

// guest_run takes the FULL/SPLIT-page shortcut (dispatch_index.h) before its
// checks for the exit PC, thunks and entry hooks; those pages never get it.
static void code_index_rebuild(void) {
    dispatch_index_build(&code_index, all_chunks, all_chunk_count);
    dispatch_index_unmark_full(&code_index, GUEST_EXIT_PC);
    for (uint32_t offset = 0; offset < 16u * THUNK_MAX; offset += 0x1000u)
        dispatch_index_unmark_full(&code_index, THUNK_BASE + offset);
#ifdef CODRECOMP_CFG14_GEOM_REGION
    dispatch_index_unmark_full(&code_index, UINT32_C(0x0041c017));
#endif
#if defined(CODRECOMP_NATIVE_X87_REGION) || defined(CODRECOMP_HOT_X87_FASTPATH)
    dispatch_index_unmark_full(&code_index, UINT32_C(0x005061b0));
#endif
}

static int cmp_chunk(const void *a, const void *b) {
    uint32_t x = ((const recomp_chunk *)a)->start, y = ((const recomp_chunk *)b)->start;
    return x < y ? -1 : x > y;
}

unsigned module_references(uint32_t base) {
    for (int i = 0; i < loaded_count; i++)
        if (loaded[i]->image_base == base) return loaded_references[i];
    return 0;
}

int module_unload(uint32_t base) {
    for (int i = 0; i < loaded_count; i++) {
        if (loaded[i]->image_base != base) continue;
        if (--loaded_references[i]) return 1;
        memset(G(base), 0, loaded[i]->image_size);
        memmove(loaded + i, loaded + i + 1, (loaded_count - i - 1) * sizeof *loaded);
        memmove(loaded_references + i, loaded_references + i + 1,
            (loaded_count - i - 1) * sizeof *loaded_references);
        loaded_count--;
        all_chunk_count = 0;
        for (int j = 0; j < loaded_count; j++)
            for (int k = 0; k < loaded[j]->chunk_count; k++)
                all_chunks[all_chunk_count++] = loaded[j]->chunks[k];
        qsort(all_chunks, all_chunk_count, sizeof all_chunks[0], cmp_chunk);
        code_index_rebuild();
        return 1;
    }
    return 0;
}

int module_load(const recomp_module *m, const char *path) {
    for (int i = 0; i < loaded_count; i++) {
        if (!strcasecmp(loaded[i]->name, m->name)) {
            if (loaded_references[i] == UINT32_MAX) return 0;
            loaded_references[i]++;
            return 1;
        }
    }
#ifdef CODRECOMP_X87_DOUBLE_SLOTS
    // x87 slots are shared by all modules: a binary80 module would misread them.
    if (!m->x87_double_slots)
        guest_fatal("%s was not translated with --x87-double-slots", m->name);
#endif
    if (loaded_count == 16 || m->chunk_count < 0
            || m->chunk_count > 4096 - all_chunk_count) return 0;
    if (!m->image_size ||
        (uint64_t)m->image_base + m->image_size > UINT64_C(0x100000000)) return 0;
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    if (fseek(f, 0, SEEK_END)) { fclose(f); return 0; }
    long n = ftell(f);
    if (n < 64 || n > 512L * 1024 * 1024 || fseek(f, 0, SEEK_SET)) {
        fclose(f); errno = ENOEXEC; return 0;
    }
    uint8_t *buf = malloc((size_t)n);
    if (!buf) { fclose(f); return 0; }
    int ok = fread(buf, 1, (size_t)n, f) == (size_t)n;
    if (fclose(f)) ok = 0;
    pe_plan plan;
    if (!ok || !pe_prepare(buf, (size_t)n, m->image_size, &plan)) {
        free(buf); errno = ENOEXEC; return 0;
    }
    for (const recomp_import *im = m->imports; im->dll; ++im) {
        uint64_t offset = (uint64_t)im->iat_va - m->image_base;
        if (im->iat_va < m->image_base || offset + 4 > m->image_size) {
            free(buf); errno = ENOEXEC; return 0;
        }
    }
    guest_commit(m->image_base, m->image_size);
    memset(G(m->image_base), 0, m->image_size);
    memcpy(G(m->image_base), buf, plan.headers);
    for (unsigned i = 0; i < plan.count; i++) {
        pe_copy s = plan.sec[i];
        if (s.n) memcpy(G(m->image_base + s.dst), buf + s.src, s.n);
    }
    free(buf);

    loaded_references[loaded_count] = 1;
    loaded[loaded_count++] = m;
    for (int i = 0; i < m->chunk_count; i++) all_chunks[all_chunk_count++] = m->chunks[i];
    qsort(all_chunks, all_chunk_count, sizeof all_chunks[0], cmp_chunk);
    code_index_rebuild();
    for (const recomp_import *im = m->imports; im->dll; im++) wr(G(im->iat_va), 4, resolve_import(im->dll, im->name));
    return 1;
}

// ---------------------------------------------------------------- execution

// ------------------------------------------------- 2D aspect (ui_aspect.h)
// pcode2c --entry-hook calls these at the entry of the CoDSP 1.5 back-end
// 2D emitters, on every path (dispatcher, direct chunk calls, fnlevel). They
// change only X positions/widths of 2D quads in guest memory, before the
// emitter reads them. CODRECOMP_UI_ASPECT=0 turns the correction off; the
// launcher's "stretched" setting (mode 2) keeps it for the gameplay HUD only.
#define REG_EDI 0x1cu
static int ui_aspect_enabled = -1;  // 0 off, 1 menus and HUD, 2 HUD only (menus stretched)
static int ui_aspect_text_zone_now = UI_ZONE_CENTRE;  // zone of the string being drawn

void guest_configure_ui_aspect(int mode) { ui_aspect_enabled = mode >= 0 && mode <= 2 ? mode : 1; }

static int ui_aspect_current(ui_aspect *a) {
    if (ui_aspect_enabled < 0) {
        const char *v = getenv("CODRECOMP_UI_ASPECT");
        ui_aspect_enabled = !(v && v[0] == '0');
    }
    if (!ui_aspect_enabled || !MEM || !guest_committed(GAME_VID_WIDTH)) return 0;
    *a = ui_aspect_for((int)mem32(GAME_VID_WIDTH), (int)mem32(GAME_VID_HEIGHT));
    // HUD anchoring only while playing: no UI menu (bit 2) or console (bit 1).
    a->hud = guest_committed(GAME_KEY_CATCHERS) && (mem32(GAME_KEY_CATCHERS) & 3u) == 0;
    if (ui_aspect_enabled == 2 && !a->hud) return 0;  // "stretched" setting: menus full width
    static float logged_width = -1.0f, logged_height = -1.0f;
    if (a->width != logged_width || a->height != logged_height) {
        logged_width = a->width;
        logged_height = a->height;
        fprintf(stdout, "codrecomp: 2D aspect %s (%.0fx%.0f, x scale %.5f)\n",
                ui_aspect_active(a) ? "corrected" : "unchanged",
                a->width, a->height, a->scale);
    }
    return ui_aspect_active(a);
}

// Menu backdrops are drawn inside the centred 4:3 area; first paint the two side
// bars black (scissored clear, GL state restored) so they never show stale
// frames. Runs on the GL thread, inside the back end, before the quad is drawn;
// in menus nothing else is drawn in the bars.
#ifdef __ANDROID__
#ifndef GL_SCISSOR_TEST
#define GL_SCISSOR_TEST 0x0C11
#define GL_SCISSOR_BOX 0x0C10
#define GL_COLOR_CLEAR_VALUE 0x0C22
#define GL_COLOR_BUFFER_BIT 0x00004000
#endif
extern unsigned char glIsEnabled(unsigned int cap);
extern void glEnable(unsigned int cap);
extern void glDisable(unsigned int cap);
extern void glGetIntegerv(unsigned int pname, int *data);
extern void glGetFloatv(unsigned int pname, float *data);
extern void glScissor(int x, int y, int width, int height);
extern void glClearColor(float r, float g, float b, float a);
extern void glClear(unsigned int mask);
static ui_aspect ui_aspect_fill_pending;  // scale > 0: this frame drew a menu backdrop
static void ui_aspect_clear_bars_gl(void *arg) {
    const ui_aspect *a = arg;
    const int bar = (int)floorf(0.5f * a->width * (1.0f - a->scale));
    if (bar <= 0) return;
    int box[4];
    float colour[4];
    const unsigned char scissor = glIsEnabled(GL_SCISSOR_TEST);
    glGetIntegerv(GL_SCISSOR_BOX, box);
    glGetFloatv(GL_COLOR_CLEAR_VALUE, colour);
    glEnable(GL_SCISSOR_TEST);
    glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
    glScissor(0, 0, bar, (int)a->height);
    glClear(GL_COLOR_BUFFER_BIT);
    glScissor((int)a->width - bar, 0, bar, (int)a->height);
    glClear(GL_COLOR_BUFFER_BIT);
    glClearColor(colour[0], colour[1], colour[2], colour[3]);
    glScissor(box[0], box[1], box[2], box[3]);
    if (!scissor) glDisable(GL_SCISSOR_TEST);
    ui_aspect_fill_pending = *a;  // fill the bars with mirrored art before the swap
}
static void ui_aspect_clear_side_bars(const ui_aspect *a) { ui_aspect copy = *a; gl_mt_run(ui_aspect_clear_bars_gl, &copy); }
#ifdef CODRECOMP_GAME_UO
static void ui_aspect_no_fill(void *arg) { (void)arg; ui_aspect_fill_pending.scale = 0.0f; }
#endif

// Before the swap of a frame that drew a menu backdrop: copy the strip of the
// 4:3 picture next to each bar and draw it mirrored into the bar, fading to
// dark towards the border, so menus and loading screens have no black bars
// while the menu items still line up with their artwork. Every GL state it
// touches is saved and restored (the engine caches its own GL state).
extern void glGenTextures(int n, unsigned int *textures);
extern void glBindTexture(unsigned int target, unsigned int texture);
extern void glTexParameteri(unsigned int target, unsigned int pname, int param);
extern void glTexImage2D(unsigned int target, int level, int internal, int width, int height,
                         int border, unsigned int format, unsigned int type, const void *data);
extern void glCopyTexSubImage2D(unsigned int target, int level, int xoff, int yoff,
                                int x, int y, int width, int height);
extern void glTexEnvi(unsigned int target, unsigned int pname, int param);
extern void glGetTexEnviv(unsigned int target, unsigned int pname, int *params);
extern void glActiveTexture(unsigned int texture);
extern void glMatrixMode(unsigned int mode);
extern void glPushMatrix(void);
extern void glPopMatrix(void);
extern void glLoadIdentity(void);
extern void glOrtho(double l, double r, double b, double t, double n, double f);
extern void glViewport(int x, int y, int width, int height);
extern void glBegin(unsigned int mode);
extern void glEnd(void);
extern void glColor4f(float r, float g, float b, float a);
extern void glTexCoord2f(float s, float t);
extern void glVertex2f(float x, float y);
// Draws texture coordinates [s0,s1]x[t0,t1] over the framebuffer rectangle
// (x0,y0)-(x1,y1); brightness c0 at x0 fading to c1 at x1.
static void ui_aspect_fill_quad(float x0, float y0, float x1, float y1, float s0, float s1,
                                float c0, float c1) {
    glBegin(0x0007 /* GL_QUADS */);
    glColor4f(c0, c0, c0, 1.0f); glTexCoord2f(s0, 0.0f); glVertex2f(x0, y0);
    glColor4f(c1, c1, c1, 1.0f); glTexCoord2f(s1, 0.0f); glVertex2f(x1, y0);
    glColor4f(c1, c1, c1, 1.0f); glTexCoord2f(s1, 1.0f); glVertex2f(x1, y1);
    glColor4f(c0, c0, c0, 1.0f); glTexCoord2f(s0, 1.0f); glVertex2f(x0, y1);
    glEnd();
}
static void ui_aspect_fill_linear(void) {
    glTexParameteri(0x0DE1, 0x2801, 0x2601);  // MIN_FILTER  LINEAR
    glTexParameteri(0x0DE1, 0x2800, 0x2601);  // MAG_FILTER  LINEAR
    glTexParameteri(0x0DE1, 0x2802, 0x812F);  // WRAP_S      CLAMP_TO_EDGE
    glTexParameteri(0x0DE1, 0x2803, 0x812F);  // WRAP_T      CLAMP_TO_EDGE
}
static void ui_aspect_fill_texture(unsigned int *tex, int *tw, int *th, int w, int h) {
    enum { TEX2D = 0x0DE1 };
    if (!*tex) glGenTextures(1, tex);
    glBindTexture(TEX2D, *tex);
    if (*tw != w || *th != h) {
        glTexImage2D(TEX2D, 0, 0x1907, w, h, 0, 0x1907, 0x1401, NULL);  // RGB, UNSIGNED_BYTE
        *tw = w; *th = h;
    }
    ui_aspect_fill_linear();
}
// Blurred copy of the framebuffer columns [src, src+bar) into side texture
// `side`: the strip is halved four times (each bilinear half-size draw averages
// 2x2 texels, a box filter) inside the bar area at `scratch`, which the final
// draw overwrites, then grown back x4 so the last x4 stretch stays smooth.
// Only the colours of the artwork remain, no readable text.
enum { FILL_LEVELS = 5 };
static unsigned int fill_tex[FILL_LEVELS + 2];
static int fill_tw[FILL_LEVELS + 2], fill_th[FILL_LEVELS + 2];
static void ui_aspect_fill_blur(int src, int scratch, int bar, int h, int side) {
    enum { TEX2D = 0x0DE1 };
    int lw = bar, lh = h;
    ui_aspect_fill_texture(&fill_tex[0], &fill_tw[0], &fill_th[0], lw, lh);
    glCopyTexSubImage2D(TEX2D, 0, 0, 0, src, 0, lw, lh);
    for (int level = 1; level < FILL_LEVELS; level++) {
        lw = lw / 2 > 0 ? lw / 2 : 1;
        lh = lh / 2 > 0 ? lh / 2 : 1;
        ui_aspect_fill_quad((float)scratch, 0.0f, (float)(scratch + lw), (float)lh, 0.0f, 1.0f, 1.0f, 1.0f);
        ui_aspect_fill_texture(&fill_tex[level], &fill_tw[level], &fill_th[level], lw, lh);
        glCopyTexSubImage2D(TEX2D, 0, 0, 0, scratch, 0, lw, lh);
    }
    const int uw = fill_tw[2], uh = fill_th[2];  // back up to 1/4 of the strip
    ui_aspect_fill_quad((float)scratch, 0.0f, (float)(scratch + uw), (float)uh, 0.0f, 1.0f, 1.0f, 1.0f);
    ui_aspect_fill_texture(&fill_tex[FILL_LEVELS + side], &fill_tw[FILL_LEVELS + side],
                           &fill_th[FILL_LEVELS + side], uw, uh);
    glCopyTexSubImage2D(TEX2D, 0, 0, 0, scratch, 0, uw, uh);
}
void guest_ui_aspect_fill_bars(void) {
    static int age = 1000;  // frames since the blurred sides were refreshed
    if (ui_aspect_fill_pending.scale <= 0.0f) { age = 1000; return; }
    const ui_aspect a = ui_aspect_fill_pending;
    ui_aspect_fill_pending.scale = 0.0f;
    const int w = (int)a.width, h = (int)a.height;
    const int bar = (int)floorf(0.5f * a.width * (1.0f - a.scale));
    if (bar < 16 || 2 * bar > w || h < 16) return;
    enum { TEX2D = 0x0DE1, BLEND = 0x0BE2, DEPTH = 0x0B71, CULL = 0x0B44, ALPHA = 0x0BC0,
           FOG = 0x0B60, SCISSOR = 0x0C11, UNIT0 = 0x84C0 };
    int active = UNIT0, bound = 0, viewport[4], matrix_mode = 0x1700, env = 0x2100;
    float colour[4];
    glGetIntegerv(0x84E0 /* GL_ACTIVE_TEXTURE */, &active);
    glActiveTexture(UNIT0 + 1);
    const unsigned char tex1 = glIsEnabled(TEX2D);
    if (tex1) glDisable(TEX2D);
    glActiveTexture(UNIT0);
    const unsigned char tex0 = glIsEnabled(TEX2D), blend = glIsEnabled(BLEND),
        depth = glIsEnabled(DEPTH), cull = glIsEnabled(CULL), alpha = glIsEnabled(ALPHA),
        fog = glIsEnabled(FOG), scissor = glIsEnabled(SCISSOR);
    glGetIntegerv(0x8069 /* GL_TEXTURE_BINDING_2D */, &bound);
    glGetIntegerv(0x0BA2 /* GL_VIEWPORT */, viewport);
    glGetIntegerv(0x0BA0 /* GL_MATRIX_MODE */, &matrix_mode);
    glGetFloatv(0x0B00 /* GL_CURRENT_COLOR */, colour);
    glGetTexEnviv(0x2300, 0x2200 /* GL_TEXTURE_ENV_MODE */, &env);

    glEnable(TEX2D);
    glDisable(BLEND); glDisable(DEPTH); glDisable(CULL); glDisable(ALPHA);
    glDisable(FOG); glDisable(SCISSOR);
    glTexEnvi(0x2300, 0x2200, 0x2100);  // MODULATE
    glViewport(0, 0, w, h);
    glMatrixMode(0x1701); glPushMatrix(); glLoadIdentity(); glOrtho(0, w, 0, h, -1, 1);
    glMatrixMode(0x1700); glPushMatrix(); glLoadIdentity();
    glMatrixMode(0x1702); glPushMatrix(); glLoadIdentity();
    // The artwork behind a menu barely changes: refresh the blur every 8 frames.
    if (++age >= 8 || fill_tw[0] != bar || fill_th[0] != h) {
        ui_aspect_fill_blur(bar, 0, bar, h, 0);              // left: columns next to the bar
        ui_aspect_fill_blur(w - 2 * bar, w - bar, bar, h, 1); // right
        age = 0;
    }
    const float in = 0.62f, out = 0.30f;  // brightness at the 4:3 edge / at the border
    glBindTexture(TEX2D, fill_tex[FILL_LEVELS]);      // mirrored about x = bar
    ui_aspect_fill_linear();
    ui_aspect_fill_quad(0.0f, 0.0f, (float)bar, (float)h, 1.0f, 0.0f, out, in);
    glBindTexture(TEX2D, fill_tex[FILL_LEVELS + 1]);  // mirrored about x = w - bar
    ui_aspect_fill_linear();
    ui_aspect_fill_quad((float)(w - bar), 0.0f, (float)w, (float)h, 1.0f, 0.0f, in, out);

    glMatrixMode(0x1702); glPopMatrix();
    glMatrixMode(0x1700); glPopMatrix();
    glMatrixMode(0x1701); glPopMatrix();
    glMatrixMode((unsigned int)matrix_mode);
    glViewport(viewport[0], viewport[1], viewport[2], viewport[3]);
    glTexEnvi(0x2300, 0x2200, env);
    glColor4f(colour[0], colour[1], colour[2], colour[3]);
    glBindTexture(TEX2D, (unsigned int)bound);
    if (!tex0) glDisable(TEX2D);
    if (blend) glEnable(BLEND);
    if (depth) glEnable(DEPTH);
    if (cull) glEnable(CULL);
    if (alpha) glEnable(ALPHA);
    if (fog) glEnable(FOG);
    if (scissor) glEnable(SCISSOR);
    if (tex1) { glActiveTexture(UNIT0 + 1); glEnable(TEX2D); }
    glActiveTexture((unsigned int)active);
}
#else
static void ui_aspect_clear_side_bars(const ui_aspect *a) { (void)a; }  // host tests: no GL
void guest_ui_aspect_fill_bars(void) {}
#endif

// Guest range [addr, addr + size) inside committed memory.
static int ui_aspect_guest_span(uint32_t addr, uint32_t size) {
    return addr <= UINT32_MAX - size && guest_committed(addr) &&
           guest_committed(addr + size - 1);
}

// 0x004cd300 (x, y, w, h, s1, t1, s2, t2, color*): cdecl, x at ESP+4.
// Callers: stretch-pic command 2, every text glyph (via 0x004cdc10) and the
// full-screen capture blend (command 10, left unchanged as full width).
void codsp_ui_aspect_stretch_pic(uint8_t *regs, uint8_t *mem) {
    ui_aspect a;
    if (!ui_aspect_current(&a)) return;
    uint32_t esp;
    memcpy(&esp, regs + REG_ESP, sizeof esp);
    if (esp > UINT32_MAX - 4u || !ui_aspect_guest_span(esp, 36u)) return;
    // Glyphs (called from 0x004cdc10) follow the zone chosen for their whole
    // string, so a centred subtitle never splits across anchors.
    uint32_t ret = mem32(esp);
    uint8_t *args = mem + esp + 4u;
    int zone = UI_ZONE_AUTO;
    if (ret >= GAME_GLYPH_LO && ret < GAME_GLYPH_HI) {
        zone = ui_aspect_text_zone_now;
    } else {
        float x = ui_aspect_ld(args), w = ui_aspect_ld(args + 8);
        if (ui_aspect_menu_backdrop(&a, &x, &w)) {
            ui_aspect_st(args, x);
            ui_aspect_st(args + 8, w);
            ui_aspect_clear_side_bars(&a);
            return;
        }
    }
    ui_aspect_rewrite_stretch_args_z(&a, args, zone);
}

#ifdef CODRECOMP_GAME_UO
// 0x408120 CIN_DrawCinematic(handle): the picture goes to RE_StretchRaw (0x4d7e90),
// which draws at once. On screens wider than 4:3 the engine queues a black
// full-screen quad first (0x41168c); the original runs the queue in StretchRaw
// but leaves that quad in the back end's batch, so it lands on top of the video.
// Run the queue and flush the batch before the picture, and give the picture
// the centred 4:3 area. A video inside a menu (end of campaign) keeps the
// original order: its "skip" button is that last batch and shows on top.
void codsp_ui_aspect_video(uint8_t *regs, uint8_t *mem) {
    enum { RUN_COMMANDS = 0x4d9c80, END_SURFACE = 0x4fce40, RENDERER_READY = 0x47a9080, FRAME_DATA = 0x47a73c4,
           SKIP_BACK_END = 0x47bdea8, BATCH_INDICES = 0x4699844, COMMANDS = 0x28d700, COMMANDS_USED = 0x2cd700,
           MOVIES = 0x877558, MOVIE_SIZE = 0x1d8, MOVIE_RECT = 0x108, MOVIE_STATUS = 0x13c, MOVIE_PICTURE = 0x1c4,
           FINISHED = 2, CINEMATIC = 3 };
    uint32_t esp;
    memcpy(&esp, regs + REG_ESP, sizeof esp);
    if (!ui_aspect_guest_span(esp, 8u) || !guest_committed(RENDERER_READY) || !mem32(RENDERER_READY)) return;
    const uint32_t handle = mem32(esp + 4u);
    if (handle >= 16u) return;
    const uint32_t movie = MOVIES + handle * MOVIE_SIZE;
    if (mem32(movie + MOVIE_STATUS) == FINISHED || !mem32(movie + MOVIE_PICTURE)) return;
    uint8_t saved[32];
    memcpy(saved, regs, sizeof saved);  // EAX..EDI
    const uint32_t frame = mem32(FRAME_DATA), used = mem32(frame + COMMANDS_USED);
    if (used) {
        memset(mem + frame + COMMANDS + used, 0, 4);  // end of list
        memset(mem + frame + COMMANDS_USED, 0, 4);
        if (!mem32(mem32(SKIP_BACK_END) + 0x20)) {
            set_reg32(REG_EAX, frame + COMMANDS);
            guest_call(RUN_COMMANDS, 0, NULL);
        }
    }
    if (mem32(BATCH_INDICES) && mem32(GAME_CLIENT_STATE) == CINEMATIC) guest_call(END_SURFACE, 0, NULL);
    memcpy(regs, saved, sizeof saved);
    // The rectangle is in virtual 640x480 units and stays in the movie until the
    // menu sets it again: map each new one once.
    static int32_t mapped[16][4];
    int32_t box[4];
    memcpy(box, mem + movie + MOVIE_RECT, sizeof box);
    ui_aspect a;
    if (ui_aspect_enabled == 2 || !ui_aspect_current(&a)) return;
    if (memcmp(box, mapped[handle], sizeof box)) {
        const float s = a.scale;
        const int32_t x0 = (int32_t)lrintf(320.0f + ((float)box[0] - 320.0f) * s);
        const int32_t x1 = (int32_t)lrintf(320.0f + ((float)(box[0] + box[2]) - 320.0f) * s);
        box[0] = x0;
        box[2] = x1 - x0;
        memcpy(mapped[handle], box, sizeof box);
        memcpy(mem + movie + MOVIE_RECT, box, sizeof box);
    }
#ifdef __ANDROID__
    ui_aspect_clear_side_bars(&a);
    gl_mt_run(ui_aspect_no_fill, NULL);  // black bars beside a video, not mirrored art
#endif
}
#endif

// 0x004cdcc0 (x, y, font, scale, ...): text command; x at ESP+4, y at ESP+8.
void codsp_ui_aspect_text(uint8_t *regs, uint8_t *mem) {
    ui_aspect a;
    ui_aspect_text_zone_now = UI_ZONE_CENTRE;
    if (!ui_aspect_current(&a)) return;
    uint32_t esp;
    memcpy(&esp, regs + REG_ESP, sizeof esp);
    if (esp > UINT32_MAX - 8u || !ui_aspect_guest_span(esp + 4u, 8u)) return;
    ui_aspect_text_zone_now = ui_aspect_text_zone(&a, ui_aspect_ld(mem + esp + 4u), ui_aspect_ld(mem + esp + 8u));
}

// cgame: the crosshair (0x3000ff00) and the point where a direction meets the
// screen (0x3000f500) turn degrees into 640-unit positions with refdef.fov_x,
// the field of view of the whole wide screen. Those positions end in the 4:3
// area, so the horizontal gap came out narrower than the vertical one. Give
// them the field of view of that area. The scene is already drawn, nothing
// else reads fov_x afterwards and the next frame computes it again.
void codsp_ui_aspect_crosshair(uint8_t *regs, uint8_t *mem) {
    (void)regs;
    ui_aspect a;
    if (!ui_aspect_current(&a) || !guest_committed(GAME_REFDEF_FOV_X)) return;
    const float fov_y = ui_aspect_ld(mem + GAME_REFDEF_FOV_X + 4u);
    if (!(fov_y > 0.0f && fov_y < 170.0f)) return;
    ui_aspect_st(mem + GAME_REFDEF_FOV_X, ui_aspect_fov_x(fov_y));
}

// cgame 0x30022ee0 (x, y, w, h, 0, t1, 1, t2, angle, shader): only draws the
// four crosshair bars. Up/down have angle 0; right/left 90, with t1 0 or 1.
void codsp_ui_aspect_crosshair_bar(uint8_t *regs, uint8_t *mem) {
    ui_aspect a;
    if (!ui_aspect_current(&a) || !guest_committed(GAME_CG_WEAPON)) return;
    uint32_t esp, weapon;
    memcpy(&esp, regs + REG_ESP, sizeof esp);
    if (esp > UINT32_MAX - 44u || !ui_aspect_guest_span(esp + 4u, 40u)) return;
    uint8_t *arg = mem + esp + 4u;
    float x = ui_aspect_ld(arg), w = ui_aspect_ld(arg + 8), offset = 0.0f;
    if (ui_aspect_ld(arg + 32) != 0.0f) {
        weapon = mem32(GAME_CG_WEAPON);
        if (weapon > UINT32_MAX - GAME_RETICLE_SIDE - 4u || !ui_aspect_guest_span(weapon + GAME_RETICLE_SIDE, 4u)) return;
        offset = w * (0.5f - ui_aspect_ld(mem + weapon + GAME_RETICLE_SIDE));
        if (ui_aspect_ld(arg + 20) != 0.0f) offset = -offset;
    }
    ui_aspect_crosshair_bar(&a, &x, &w, offset);
    ui_aspect_st(arg, x);
    ui_aspect_st(arg + 8, w);
}

// 0x004cd540 / 0x004cd740 / 0x004cda10 read their command through EDI.
static void ui_aspect_command(uint8_t *regs, uint8_t *mem, uint32_t id, uint32_t size) {
    ui_aspect a;
    if (!ui_aspect_current(&a)) return;
    uint32_t edi;
    memcpy(&edi, regs + REG_EDI, sizeof edi);
    if (!ui_aspect_guest_span(edi, size) || mem32(edi) != id) return;
    ui_aspect_rewrite_command(&a, mem + edi);
}
void codsp_ui_aspect_gradient_pic(uint8_t *regs, uint8_t *mem) {
    ui_aspect_command(regs, mem, UI_CMD_GRADIENT_PIC, 0x30u);
}
void codsp_ui_aspect_rotated_pic(uint8_t *regs, uint8_t *mem) {
    ui_aspect_command(regs, mem, UI_CMD_ROTATED_PIC, 0x2cu);
}
void codsp_ui_aspect_quad(uint8_t *regs, uint8_t *mem) {
    ui_aspect_command(regs, mem, UI_CMD_QUAD, 0x48u);
}

// Touch/menu pointer: horizontal position 0..65535 across the buffer ->
// virtual 640 units, inverting the compression while it is active.
int guest_ui_aspect_virtual_x(int x) {
    ui_aspect a;
    if (!ui_aspect_current(&a)) return x * 640 / 65535;
    return ui_aspect_virtual_x(&a, x);
}

static inline int thunk_pc(uint32_t pc) { return pc >= THUNK_BASE && pc < THUNK_BASE + 16 * THUNK_MAX; }

// One host thunk call (PC in the thunk range): EAX = fn(ESP), the return
// address and `pop` argument bytes (stdcall; 0 for cdecl) popped, PC = the
// return address. The only path that runs a thunk: guest_run and
// guest_thunk_call both use it.
static int cxx_landed;            // the thunk threw: PC and the registers already are those of the catch
static uint32_t cxx_floor;        // ESP of the innermost guest_call: a throw cannot leave it
static inline void thunk_invoke(void) {
    thunk_slot *t = &thunks[(PC - THUNK_BASE) / 16];
    uint32_t esp = reg32(REG_ESP), ret = mem32(esp);
    uint64_t sample = profile_begin();
    set_reg32(REG_EAX, t->fn(esp));
    profile_end(4096 + (unsigned)(t - thunks), sample);
    if (__builtin_expect(cxx_landed, 0)) { cxx_landed = 0; return; }
    set_reg32(REG_ESP, esp + 4 + t->pop);
    PC = ret;
}

// C++ `throw` of the original code (MSVC 7.1: RaiseException(0xE06D7363) with
// {magic, object, ThrowInfo}). The engine uses it for script errors: the
// interpreter catches them, reports them if asked to and goes on with the
// script. Walks the registrations at fs:[0], finds the try block that covers
// the frame's state and lands after its catch, as __CxxFrameHandler would.
// Translated callers return while PC is not their return address, so setting
// PC unwinds the host stack too. Returns 0, with nothing changed, for
// anything else: a frame to clean up on the way, a catch with code of its own
// or one outside the innermost guest_call.
int guest_cxx_throw(uint32_t args) {
    enum { MAGIC = 0x19930520 };
    if (mem32(args) != MAGIC || !mem32(args + 8)) return 0;
    uint32_t types = mem32(mem32(args + 8) + 12);  // ThrowInfo.pCatchableTypeArray
    for (uint32_t reg = mem32(TIB); reg != 0xFFFFFFFFu && (!cxx_floor || reg < cxx_floor); reg = mem32(reg)) {
        uint32_t stub = mem32(reg + 4);            // mov eax, FuncInfo; jmp __CxxFrameHandler
        if (*G(stub) != 0xB8 || *G(stub + 5) != 0xE9) return 0;
        uint32_t info = mem32(stub + 1);
        if (mem32(info) != MAGIC) return 0;
        int32_t state = (int32_t)mem32(reg + 8);
        for (uint32_t i = 0, t = mem32(info + 16); i < mem32(info + 12); i++, t += 20) {  // TryBlockMapEntry
            if (state < (int32_t)mem32(t) || state > (int32_t)mem32(t + 4)) continue;
            for (uint32_t j = 0, h = mem32(t + 16); j < mem32(t + 12); j++, h += 16) {    // HandlerType
                uint32_t type = mem32(h + 4), k = 0, n = types ? mem32(types) : 0;
                while (type && k < n && mem32(mem32(types + 4 + 4 * k) + 4) != type) k++;
                if (type && k == n) continue;
                uint32_t code = mem32(h + 12);     // mov eax, continuation; ret
                if (mem32(h + 8) || *G(code) != 0xB8 || *G(code + 5) != 0xC3) return 0;
                uint32_t pc = mem32(code + 1), ebp = reg + 12;
                set_reg32(REG_EBP, ebp);
                set_reg32(REG_ESP, mem32(reg - 4));
                // The continuation starts reloading registers (mov r32, [ebp+disp8]).
                // Only the catch leads there, so the translation lacks those.
                for (; *G(pc) == 0x8B && (*G(pc + 1) & 0xC7) == 0x45; pc += 3)
                    set_reg32(4 * ((*G(pc + 1) >> 3) & 7), mem32(ebp + (uint32_t)(int32_t)(int8_t)*G(pc + 2)));
                wr(G(TIB), 4, reg);
                PC = pc;
                return cxx_landed = 1;
            }
        }
        if (state != -1) return 0;                 // destructors to run
    }
    return 0;
}

// fnlevel units (--thunk-calls): run the thunk at PC as guest_run would and
// return 1, so the unit can continue at the return address without the round
// trip through the dispatcher; 0 (nothing done) for any other PC and while
// CODRECOMP_TRACE_FAULT records the dispatch history (the unit then leaves
// through guest_run, which records it). A thunk that runs guest code
// (guest_call) may leave recomp_miss set by that nested guest_run; guest_run
// clears it before its next chunk, and units run with it 0, so it is cleared.
// noinline: the thunk writes R/MEM through the globals, which a unit also
// reaches through its restrict parameters; it must stay an opaque call after
// the unit's FNL_ESCAPE even if this file is ever compiled with LTO.
__attribute__((noinline)) int guest_thunk_call(void) {
    if (!thunk_pc(PC) || trace_fault) return 0;
    thunk_invoke();
    recomp_miss = 0;
    return 1;
}

// fnlevel units (--chunk-calls): a CALLIND/BRANCHIND/jump to a PC that starts
// no unit of the unit's own module (an import or export of another module,
// library code) runs the chunk guest_run would run for PC, nested, and
// returns 1; the unit then continues if PC is its return site, else it
// leaves with that PC, exactly as after a direct chunk call (fnl_call). Only
// the page shortcut of guest_run: pages holding the exit PC, thunks or
// hooked entries are never FULL/SPLIT (code_index_rebuild), so those PCs,
// unknown ones and the depth bound (FNL_CALL_DEPTH) return 0 with nothing
// done and the unit leaves through guest_run as before. A chunk that missed
// inside its own range is left to guest_run, which runs it again and reports
// it (recomp_miss is cleared as fnl_call clears it). noinline: like
// guest_thunk_call, it reaches R/MEM through the globals.
__attribute__((noinline)) int guest_chunk_call(void) {
    if (trace_fault || recomp_depth >= 200)
        return 0;
    const recomp_chunk *chunk = dispatch_index_fast_chunk(&code_index, all_chunks, PC);
    if (!chunk)
        return 0;
    recomp_depth++;
    recomp_miss = 0;
    chunk->fn();
    recomp_depth--;
    recomp_miss = 0;
    return 1;
}

void guest_run(void) {
#if defined(CODRECOMP_DISPATCH_ENTRY_CACHE)
    dispatch_entry_recent entry_recent = { .owner = &code_index, .last_chunk = -1 };
#elif defined(CODRECOMP_DISPATCH_LAST_CACHE)
    /* Local to this invocation: nested guest_run calls never share hints. */
    dispatch_recent recent = { .generation = 0, .last_chunk = -1 };
#endif
    // trace_fault changes only in guest_init, never while guest code runs.
    const int tracing = trace_fault;
    while (PC != GUEST_EXIT_PC) {
        // Common path: PC in a page covered by one chunk or split between two
        // consecutive ones (98 % of the code pages of the four modules). Same
        // chunk as dispatch_index_find below, and that page is never the exit
        // PC, a thunk or a hooked entry (code_index_rebuild): it skips nothing.
        if (!tracing) {
            const recomp_chunk *chunk = dispatch_index_fast_chunk(&code_index, all_chunks, PC);
            if (chunk) {
                recomp_miss = 0;
                uint64_t sample = profile_begin();
                chunk->fn();
                profile_end((unsigned)(chunk - all_chunks), sample);
                if (recomp_miss && PC >= chunk->start && PC < chunk->end)
                    guest_fatal("no recompiled code at this address");
                continue;
            }
        }
        if (tracing) {
            uint32_t seh = mem32(TIB);
            uint32_t slot = fault_history_count++ & 63;
            fault_history[slot].pc = PC; fault_history[slot].esp = reg32(REG_ESP);
            fault_history[slot].seh = seh;
        }
        if (thunk_pc(PC)) {
            thunk_invoke();
            continue;
        }
#ifdef CODRECOMP_CFG14_GEOM_REGION
        // Phase14C: this sole CFG LEADER has passed the independent original
        // CoDSP 1.5 x86 oracle. Interior PCs, unrecognized modules and any
        // rejected entry fall through to the UNCHANGED chunk dispatcher.
        // The helper flushes R then sets PC=0x00523CD9; do not inline, bypass
        // or rewrite the original shared cookie-check epilogue.
        // OFF in every normal Android build; guarded by verified CMake hashes.
        if (PC == UINT32_C(0x0041c017) &&
            module_loaded_at(UINT32_C(0x00400000)) &&
            codsp_cfg14_geom_41c017())
            continue;
#endif
#ifdef CODRECOMP_NATIVE_X87_REGION
        /* Selectors have no mapped fields in this runtime; retain its zero
         * selector model. This route does not claim resumable guest SEH. */
        if(native_x87_enabled && PC==0x005061b0u && module_loaded_at(0x00400000u) &&
           codsp_native_x87_region_try(R,MEM,&PC,0,0)) continue;
#endif
#ifdef CODRECOMP_HOT_X87_FASTPATH
        // Verified only for the exact CoDSP 1.5 guest function entry.
        // Any unsafe address or nonfinite value falls back to generated p-code.
        if (PC == 0x005061b0u && module_loaded_at(0x00400000u) &&
            codsp_hot_transform_5061b0(R, MEM, &PC))
            continue;
#endif
#if defined(CODRECOMP_DISPATCH_ENTRY_CACHE)
        int found = dispatch_index_find_entry(&code_index, all_chunks,
                                              all_chunk_count, PC, &entry_recent);
#elif defined(CODRECOMP_DISPATCH_LAST_CACHE)
        int found = dispatch_index_find_recent(&code_index, all_chunks,
                                               all_chunk_count, PC, &recent);
#else
        int found = dispatch_index_find(&code_index, all_chunks, all_chunk_count, PC);
#endif
        recomp_miss = 0;
        if (found >= 0) {
            uint64_t sample = profile_begin();
#if defined(CODRECOMP_DISPATCH_ENTRY_CACHE)
            entry_recent.entry.fn();
#else
            all_chunks[found].fn();
#endif
            profile_end((unsigned)found, sample);
        }
        if (found < 0 || (recomp_miss && PC >= all_chunks[found].start && PC < all_chunks[found].end))
            guest_fatal("no recompiled code at this address");
    }
}

uint32_t guest_call(uint32_t fn, int n, const uint32_t *args) {
    uint32_t saved_esp = reg32(REG_ESP), saved_pc = PC, esp = saved_esp, outer_floor = cxx_floor;
    for (int i = n - 1; i >= 0; i--) { esp -= 4; wr(G(esp), 4, args[i]); }
    esp -= 4;
    wr(G(esp), 4, GUEST_EXIT_PC);
    set_reg32(REG_ESP, esp);
    PC = fn;
    cxx_floor = saved_esp;
    guest_run();
    cxx_floor = outer_floor;
    set_reg32(REG_ESP, saved_esp);
    PC = saved_pc;
    return reg32(REG_EAX);
}
