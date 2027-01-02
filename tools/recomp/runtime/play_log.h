#pragma once
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
/* What a player's log needs to explain a report (#20 said nothing): when the
 * loading screen shows and hides, how the game runs, and when it stops drawing.
 * Each function returns 1 when it wrote a line to print. Frames and the loading
 * screen belong to the game thread; play_log_watch to the app's UI thread. */
enum { PLAY_LOG_PERIOD = 30000, PLAY_LOG_PAUSE = 5000, PLAY_LOG_STALL = 10000, PLAY_LOG_COVER = 60000, PLAY_LOG_SLOW = 50 };
typedef struct {
    int shown;                      /* loading phase of the last line, +1 (0: none yet) */
    uint64_t screen_ms;             /* when the loading screen appeared */
    uint64_t start_ms, last_ms;     /* current period of play */
    unsigned period_frames, slow, worst;
    atomic_uint frames;             /* drawn since the start */
    unsigned watched;               /* UI thread: frames at the last change */
    uint64_t still_ms, seen_ms, next_ms;
    uint64_t cover_ms, cover_next;  /* UI thread: loading screen up since */
} play_log;

static inline const char *play_log_phase(int phase) {
    static const char *const names[] = {"hidden", "engine", "game files", "graphics", "menu", "mission", "first frame"};
    return phase >= 0 && phase < 7 ? names[phase] : "?";
}
static inline int play_log_screen(play_log *p, uint64_t now, int phase, const char *map, char *out, size_t cap) {
    if (p->shown == phase + 1) return 0;
    if (p->shown <= 1 && phase) p->screen_ms = now;
    if (phase) snprintf(out, cap, "log: %.1f s: loading screen: %s%s%s\n", (double)now / 1000, play_log_phase(phase),
        phase == 5 && *map ? " " : "", phase == 5 ? map : "");
    else snprintf(out, cap, "log: %.1f s: loading screen: hidden after %.1f s\n", (double)now / 1000,
        (double)(now - p->screen_ms) / 1000);
    p->shown = phase + 1;
    return 1;
}
/* One line every 30 s of play. A gap longer than 5 s is the app in the background, not a slow frame. */
static inline int play_log_frame(play_log *p, uint64_t now, int loading, const char *map, char *out, size_t cap) {
    atomic_fetch_add_explicit(&p->frames, 1, memory_order_relaxed);
    uint64_t gap = now - p->last_ms;
    p->last_ms = now;
    if (loading || !p->start_ms || gap > PLAY_LOG_PAUSE) {
        p->start_ms = loading ? 0 : now;
        p->period_frames = p->slow = p->worst = 0;
        return 0;
    }
    p->period_frames++;
    if (gap > p->worst) p->worst = (unsigned)gap;
    if (gap > PLAY_LOG_SLOW) p->slow++;
    if (now - p->start_ms < PLAY_LOG_PERIOD) return 0;
    snprintf(out, cap, "log: %.1f s: %s: %.1f FPS, slowest frame %u ms, %u over %d ms\n", (double)now / 1000,
        *map ? map : "menu", p->period_frames * 1000.0 / (double)(now - p->start_ms), p->worst, p->slow, PLAY_LOG_SLOW);
    p->start_ms = now;
    p->period_frames = p->slow = p->worst = 0;
    return 1;
}
/* No new frame for 10 s, then 20, 40..., or the loading screen up for 60 s, then 120... although the
 * game may be drawing behind it. A call after a long gap means the app was in the background. */
static inline int play_log_watch(play_log *p, uint64_t now, int phase, const char *map, int kb, char *out, size_t cap) {
    unsigned frames = atomic_load_explicit(&p->frames, memory_order_relaxed);
    int back = !p->seen_ms || now - p->seen_ms > 2000;
    if (back || !phase) { p->cover_ms = now; p->cover_next = PLAY_LOG_COVER; }
    if (back || frames != p->watched) {
        p->watched = frames;
        p->still_ms = now;
        p->next_ms = PLAY_LOG_STALL;
    }
    p->seen_ms = now;
    if (now - p->cover_ms >= p->cover_next) {
        p->cover_next *= 2;
        snprintf(out, cap, "log: %.1f s: loading screen up for %.0f s (%s, map %s, %d KB read); %u frames drawn so far\n",
            (double)now / 1000, (double)(now - p->cover_ms) / 1000, play_log_phase(phase), *map ? map : "-", kb, frames);
        return 1;
    }
    if (now - p->still_ms < p->next_ms) return 0;
    p->next_ms *= 2;
    snprintf(out, cap, "log: %.1f s: no new frame for %.0f s; loading screen: %s; map %s; %d KB read\n", (double)now / 1000,
        (double)(now - p->still_ms) / 1000, play_log_phase(phase), *map ? map : "-", kb);
    return 1;
}
