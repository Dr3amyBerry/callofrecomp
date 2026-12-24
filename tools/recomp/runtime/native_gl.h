// Opt-in native GLES3 draw path (build flag CODRECOMP_NATIVE_GL, runtime
// switch profile/native_gl or CODRECOMP_NATIVE_GL=1). Design and rules:
// docs/guides/NATIVE_GLES3_RENDERER.md.
//
// GL4ES remains the renderer of record and the fallback: it receives every
// OpenGL call as before; native_gl only takes over guest draws whose state it
// reproduces, and gives GL4ES back its program/VAO/buffer bindings before
// any other call reaches it (native_gl_sync, called from the generated
// thunks through NGL_SYNC).
#pragma once
#include <stdint.h>

typedef struct {
    const char *name;
    void **slot;     // address of the generated p_<name> pointer
} native_gl_slot;

#if defined(CODRECOMP_NATIVE_GL) || defined(NGL_HOST_TEST)
extern int native_gl_dirty;
void native_gl_sync(void);
// Called by gl_load after GL4ES resolved every entry point. Decides once
// whether the native path is usable on this device and, if so, wraps the
// draw/lock entry points. Logs one line with the outcome.
void native_gl_install(const native_gl_slot *slots, int count);
// Once per frame before the swap (and before host code draws through GL4ES
// directly, e.g. the 2D side bars).
void native_gl_frame(uint64_t now_ms);
#endif
#ifdef CODRECOMP_NATIVE_GL
#define NGL_SYNC() do { if (native_gl_dirty) native_gl_sync(); } while (0)
#else
#define NGL_SYNC() ((void)0)
#ifndef NGL_HOST_TEST
#define native_gl_frame(ms) ((void)0)
#endif
#endif
