// Host test of the native GLES3 path's streaming ring (runtime/native_gl_ring.h)
// with a simulated GPU: fences signal after a configurable delay in frames.
// Invariant checked on every allocation: the new range never overlaps a byte
// that an unsignaled frame may still read.
#include "native_gl_ring.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SIZE 4096u
static uint64_t gpu_done;        // fences <= gpu_done are signaled
static uint64_t next_fence = 1;
static int waits_block;          // poll(wait=1) completes the fence
static uint64_t owner[SIZE];     // frame that last wrote each byte (0 = none)
static uint64_t frame_of_fence[1024];

static int poll_cb(void *ctx, uint64_t fence, int wait) {
    (void)ctx;
    if (fence <= gpu_done) return 1;
    if (wait && waits_block) { gpu_done = fence; return 1; }
    return 0;
}
static int released;
static void release_cb(void *ctx, uint64_t fence) { (void)ctx; (void)fence; released++; }

static int failures;
#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

int main(void) {
    ngl_ring r;
    // 1. empty ring: sequential allocations, alignment, wrap.
    ngl_ring_init(&r, SIZE, poll_cb, release_cb, NULL);
    uint32_t a = ngl_ring_alloc(&r, 100, 64), b = ngl_ring_alloc(&r, 100, 64);
    CHECK(a == 0 && b == 128, "aligned sequential offsets %u %u", a, b);
    CHECK(ngl_ring_alloc(&r, SIZE, 64) == UINT32_MAX, "oversized allocation must fail");
    CHECK(ngl_ring_alloc(&r, 0, 64) == UINT32_MAX, "zero allocation must fail");
    // 2. current frame alone cannot wrap onto itself.
    ngl_ring_init(&r, SIZE, poll_cb, release_cb, NULL);
    uint32_t used = 0, off;
    while ((off = ngl_ring_alloc(&r, 1000, 16)) != UINT32_MAX) used += 1000;
    CHECK(used < SIZE && r.fails == 1, "one frame fills the ring: used %u fails %llu", used,
          (unsigned long long)r.fails);
    // 3. randomized simulation with GPU latency.
    for (int latency = 0; latency <= 4; latency++) {
        for (int blocking = 0; blocking <= 1; blocking++) {
            ngl_ring_init(&r, SIZE, poll_cb, release_cb, NULL);
            memset(owner, 0, sizeof owner);
            gpu_done = 0; next_fence = 1; waits_block = blocking;
            uint64_t frame = 1;
            unsigned seed = 7u + (unsigned)latency * 31u;
            int allocs = 0, fails = 0;
            for (int step = 0; step < 20000; step++) {
                seed = seed * 1103515245u + 12345u;
                if ((seed >> 16) % 7 == 0) {  // end of frame
                    uint64_t f = next_fence++;
                    frame_of_fence[f % 1024] = frame;
                    ngl_ring_frame_end(&r, f);
                    frame++;
                    // GPU finishes frames `latency` behind
                    if (next_fence > (uint64_t)latency + 1 && next_fence - 1 - (uint64_t)latency > gpu_done)
                        gpu_done = next_fence - 1 - (uint64_t)latency;  // a GPU never un-signals a fence
                    continue;
                }
                uint32_t n = 1 + (seed >> 8) % 900;
                uint32_t o = ngl_ring_alloc(&r, n, 16);
                if (o == UINT32_MAX) { fails++; continue; }
                allocs++;
                CHECK(o % 16 == 0 && o + n <= SIZE, "range %u+%u", o, n);
                for (uint32_t i = o; i < o + n; i++) {
                    // byte must not belong to a frame the GPU has not finished
                    const uint64_t prev = owner[i];
                    if (prev) {
                        // completed frames: those whose fence <= gpu_done
                        const uint64_t done_frames = gpu_done ? frame_of_fence[gpu_done % 1024] : 0;
                        CHECK(prev != frame && prev <= done_frames,
                              "lat %d blk %d: byte %u of frame %llu reused in frame %llu (gpu done to frame %llu)",
                              latency, blocking, i, (unsigned long long)prev, (unsigned long long)frame,
                              (unsigned long long)done_frames);
                        if (failures > 10) return 1;
                    }
                    owner[i] = frame;
                }
            }
            CHECK(allocs > 1000, "latency %d blocking %d: allocations %d", latency, blocking, allocs);
            if (blocking) CHECK(fails == 0 || r.fails == (uint64_t)fails, "blocking mode fails %d", fails);
        }
    }
    printf("ring: failures=%d released=%d\n", failures, released);
    return failures ? 1 : 0;
}
