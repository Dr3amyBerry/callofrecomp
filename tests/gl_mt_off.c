/* The OpenGL thread switched off, for the runtime tests: no SDL, no OpenGL. */
#include "recomp_rt.h"
#include "gl_mt.h"
int gl_mt_wanted(void) { return 0; }
uint32_t gl_mt_call(uint32_t esp) { (void)esp; guest_fatal("OpenGL thread in a test without one"); return 0; }
void gl_mt_bind(int slot, const char *name, thunk_fn fn, int pop) { (void)slot; (void)name; (void)fn; (void)pop; }
