// Opt-in memcpy/memmove accounting (build_android.py --memcpy-stats).
// The normal build compiles the hook to nothing.
#pragma once
#include <stdint.h>

#ifdef CODRECOMP_MEMCPY_STATS
void memcpy_stats_frame(uint64_t now_ms);
#else
#define memcpy_stats_frame(now_ms) ((void)0)  /* argument not evaluated */
#endif
