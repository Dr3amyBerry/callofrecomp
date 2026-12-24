// Streaming ring allocator for the native GLES3 draw path (native_gl.c).
// Pure C: GPU fences are abstracted as opaque ids polled through a callback,
// so the allocation/retirement logic is unit-tested on the host
// (tests/native_gl_ring_smoke.c).
//
// Every frame's allocations are closed by ngl_ring_frame_end() with a fence.
// An allocation never overlaps bytes of a frame whose fence has not been
// seen signaled; when it would, older frames are polled and, only if needed,
// waited for. If the current frame alone fills the ring the allocation fails
// and the caller leaves that draw to GL4ES.
#pragma once
#include <stdint.h>

#define NGL_RING_FRAMES 8

typedef struct {
    uint64_t fence;
    uint32_t start, end;
} ngl_ring_frame;

typedef struct {
    uint32_t size, head;
    uint32_t cur_start;
    int cur_used;
    ngl_ring_frame q[NGL_RING_FRAMES];
    int qh, qn;
    // Returns 1 when the fence is signaled. wait=1 may block (bounded).
    int (*poll)(void *ctx, uint64_t fence, int wait);
    void (*release)(void *ctx, uint64_t fence);
    void *ctx;
    uint64_t waits, wraps, fails, bytes;
} ngl_ring;

static inline void ngl_ring_init(ngl_ring *r, uint32_t size,
                                 int (*poll)(void *, uint64_t, int),
                                 void (*release)(void *, uint64_t), void *ctx) {
    *r = (ngl_ring){0};
    r->size = size;
    r->poll = poll;
    r->release = release;
    r->ctx = ctx;
}

static inline void ngl_ring_retire_oldest(ngl_ring *r) {
    if (r->release) r->release(r->ctx, r->q[r->qh].fence);
    r->qh = (r->qh + 1) % NGL_RING_FRAMES;
    r->qn--;
}

// Start of the bytes the GPU may still read (oldest unretired frame).
static inline int ngl_ring_used_start(const ngl_ring *r, uint32_t *start) {
    if (r->qn) { *start = r->q[r->qh].start; return 1; }
    if (r->cur_used) { *start = r->cur_start; return 1; }
    return 0;
}

// Candidate offset for n bytes, or UINT32_MAX if it would overlap used bytes.
static inline uint32_t ngl_ring_try(const ngl_ring *r, uint32_t n, uint32_t align) {
    uint32_t us;
    uint32_t off = (r->head + align - 1) & ~(align - 1);
    if (!ngl_ring_used_start(r, &us)) {
        if (off + n <= r->size) return off;
        return n <= r->size ? 0 : UINT32_MAX;
    }
    if (r->head >= us) {             // used = [us, head)
        if (off + n <= r->size) return off;
        if (n < us) return 0;          // wrap; strict so head never meets us
        return UINT32_MAX;
    }
    if (off + n < us) return off;      // used = [us, size) + [0, head)
    return UINT32_MAX;
}

static inline uint32_t ngl_ring_alloc(ngl_ring *r, uint32_t n, uint32_t align) {
    if (!n || n > r->size / 2) { r->fails++; return UINT32_MAX; }
    for (;;) {
        uint32_t off = ngl_ring_try(r, n, align);
        if (off != UINT32_MAX) {
            if (off < r->head) r->wraps++;
            if (!r->cur_used) { r->cur_start = off; r->cur_used = 1; }
            r->head = off + n;
            r->bytes += n;
            return off;
        }
        if (!r->qn) { r->fails++; return UINT32_MAX; }  // current frame fills the ring
        if (r->poll(r->ctx, r->q[r->qh].fence, 0)) { ngl_ring_retire_oldest(r); continue; }
        r->waits++;
        if (!r->poll(r->ctx, r->q[r->qh].fence, 1)) { r->fails++; return UINT32_MAX; }
        ngl_ring_retire_oldest(r);
    }
}

// Close the current frame with a fence covering its allocations. Returns 0
// if the frame had no allocations (the fence is then not kept).
static inline int ngl_ring_frame_end(ngl_ring *r, uint64_t fence) {
    // Opportunistically retire finished frames.
    while (r->qn && r->poll(r->ctx, r->q[r->qh].fence, 0)) ngl_ring_retire_oldest(r);
    if (!r->cur_used) return 0;
    if (r->qn == NGL_RING_FRAMES) {
        r->waits++;
        r->poll(r->ctx, r->q[r->qh].fence, 1);
        ngl_ring_retire_oldest(r);
    }
    const int tail = (r->qh + r->qn) % NGL_RING_FRAMES;
    r->q[tail] = (ngl_ring_frame){fence, r->cur_start, r->head};
    r->qn++;
    r->cur_used = 0;
    r->cur_start = r->head;
    return 1;
}
