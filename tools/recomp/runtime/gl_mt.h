// GL thread (LIBGL_CR_THREAD, profile/gl_env; ON by default on Android, 0 = off): the game
// thread records its OpenGL calls and another thread, owner of the context, runs
// them in the same order. No guest code runs there. docs/guides/MULTITHREADING.md
#pragma once
#include <stdint.h>
#include "recomp_rt.h"

extern int gl_mt_on;                    // 0 = every function below is a plain direct call
int gl_mt_wanted(void);                 // the switch, read once
uint32_t gl_mt_call(uint32_t esp);      // the thunk of every OpenGL function while wanted
void gl_mt_bind(int slot, const char *name, thunk_fn fn, int pop);
int gl_mt_slot_now(void);               // guest.c: thunk slot being called

void gl_mt_start(void *window, void *context);  // context current on the caller: hand it over
int gl_mt_owns_context(void);           // 1 = not current on the game thread
void gl_mt_run(void (*fn)(void *), void *arg);  // fn where the context is; returns when done
void gl_mt_post(void (*fn)(void *), void *arg); // the same, in order, without waiting
// The same with the data in the queue (gl_mt_on, bytes <= GL_MT_RECORD_MAX): fill the
// returned block, then commit; fn gets it on the GL thread.
#define GL_MT_RECORD_MAX (3u << 20)
void *gl_mt_record(void (*fn)(void *), uint32_t bytes);
void gl_mt_commit(void);
void gl_mt_swap(void (*present)(void *), void *arg);  // queue a presented frame (at most one waiting)

// Static model cache (smc_vbo.c): draws read a private copy, updated in stream order.
#define GL_MT_SMC_BYTES 0x180000u
void gl_mt_smc_set(uint32_t guest_base, void (*settle)(void));  // 0 = none
void gl_mt_smc_written(uint32_t offset, uint32_t size, void (*note)(const void *, size_t));
void *gl_mt_smc_copy(void);

// Geometry of the map: array() gives the base of the interleaved 32-byte vertices of the
// draw being recorded when they cannot change until the next gl_mt_fixed_start, else 0.
void gl_mt_fixed_start(uint32_t (*array)(void));

typedef struct { uint64_t cpu_ns; unsigned calls, syncs, draws; uint64_t bytes, wait_ns, max_queue; } gl_mt_stats;
void gl_mt_take_stats(gl_mt_stats *out);  // totals since the previous call; the counters are reset
