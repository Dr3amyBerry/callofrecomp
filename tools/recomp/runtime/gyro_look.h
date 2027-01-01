/* Turns of the phone on their way to the view (Android's GyroInput -> window.c).
 * The sensor and the game run at their own pace (200 readings and 60 frames a
 * second): taking whatever has arrived would give 3 readings to one frame and 4
 * to the next, and an even turn would look uneven. Each frame asks instead for
 * the angle turned up to an exact moment, a little behind the newest reading. */
#ifndef CODRECOMP_GYRO_LOOK_H
#define CODRECOMP_GYRO_LOOK_H
#include <stdatomic.h>
#include <stdint.h>
enum { GYRO_LOOK_SAMPLES = 64 };
#define GYRO_LOOK_LAG_NS 9000000      /* one reading (5 ms) and the unevenness of its delivery */
#define GYRO_LOOK_STEP_NS 20000000    /* a reading never covers more than this */
typedef struct {
    atomic_flag lock;
    int64_t at[GYRO_LOOK_SAMPLES];                /* arrival clock */
    double x[GYRO_LOOK_SAMPLES], y[GYRO_LOOK_SAMPLES]; /* degrees turned in all */
    unsigned count;
    int64_t shift;                                /* sensor clock -> arrival clock */
    double taken_x, taken_y;
} gyro_look;

static void gyro_look_lock(gyro_look *g) { while (atomic_flag_test_and_set_explicit(&g->lock, memory_order_acquire)) { } }
static void gyro_look_unlock(gyro_look *g) { atomic_flag_clear_explicit(&g->lock, memory_order_release); }

/* A reading taken at `time` (sensor clock) that arrives now and turned x, y degrees since the last one. */
static void gyro_look_add(gyro_look *g, int64_t time, int64_t now, double x, double y) {
    gyro_look_lock(g);
    /* The fastest delivery sets the clock; the creep follows a drift between both. */
    if (!g->count || now - time < g->shift || now - time > g->shift + 1000000000) g->shift = now - time;
    else g->shift += 1000;
    unsigned last = (g->count - 1) % GYRO_LOOK_SAMPLES, i = g->count % GYRO_LOOK_SAMPLES;
    g->at[i] = time + g->shift;
    g->x[i] = (g->count ? g->x[last] : 0) + x;
    g->y[i] = (g->count ? g->y[last] : 0) + y;
    g->count++;
    gyro_look_unlock(g);
}

/* Degrees turned since the previous call. */
static void gyro_look_take(gyro_look *g, int64_t now, double *x, double *y) {
    *x = *y = 0;
    gyro_look_lock(g);
    if (g->count) {
        int64_t when = now - GYRO_LOOK_LAG_NS;
        unsigned held = g->count < GYRO_LOOK_SAMPLES ? g->count : GYRO_LOOK_SAMPLES, i = g->count - 1;
        while (i > g->count - held && g->at[(i - 1) % GYRO_LOOK_SAMPLES] >= when) i--;
        unsigned b = i % GYRO_LOOK_SAMPLES;
        double wx = g->x[b], wy = g->y[b];
        if (when < g->at[b] && i > g->count - held) {  /* between the readings i - 1 and i */
            unsigned a = (i - 1) % GYRO_LOOK_SAMPLES;
            int64_t from = g->at[a] > g->at[b] - GYRO_LOOK_STEP_NS ? g->at[a] : g->at[b] - GYRO_LOOK_STEP_NS;
            double part = when <= from ? 0 : (double)(when - from) / (double)(g->at[b] - from);
            wx = g->x[a] + (wx - g->x[a]) * part; wy = g->y[a] + (wy - g->y[a]) * part;
        }
        *x = wx - g->taken_x; *y = wy - g->taken_y;
        g->taken_x = wx; g->taken_y = wy;
    }
    gyro_look_unlock(g);
}
#endif
