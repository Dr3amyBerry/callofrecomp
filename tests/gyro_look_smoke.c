#include "gyro_look.h"
#include <math.h>
#include <stdio.h>
/* An even turn of 30 degrees/s, 200 readings a second delivered 0.5-4 ms late
 * and seen by frames of 16.7 ms: every frame must turn the same. */
int main(void) {
    static gyro_look g = {.lock = ATOMIC_FLAG_INIT};
    double x, y, all = 0, least = 1e9, most = -1e9;
    gyro_look_take(&g, 5, &x, &y);
    if (x || y) return 1;
    int64_t sensor = 77000000000, start = 1000000000, frame = start + 100000000;
    unsigned seed = 1;
    for (int i = 0; i < 400; i++) {
        int64_t taken = start + i * 5000000LL;
        seed = seed * 1103515245u + 12345u;
        int64_t arrives = taken + 500000 + (seed >> 16) % 3500 * 1000LL;
        for (; frame < arrives; frame += 16666667) {
            gyro_look_take(&g, frame, &x, &y);
            if (frame > start + 300000000) { if (x < least) least = x; if (x > most) most = x; }
            all += x;
            if (fabs(y + 2 * x) > 1e-9) return 2;
        }
        gyro_look_add(&g, sensor + i * 5000000LL, arrives, .15, -.3);
    }
    if (least < .49 || most > .51) { printf("uneven: %f..%f\n", least, most); return 3; }
    /* Nothing is lost or repeated once the sensor stops, nor after a long pause. */
    gyro_look_take(&g, frame + 100000000, &x, &y); all += x;
    if (fabs(all - 60) > 1e-6) return 4;
    gyro_look_take(&g, frame + 200000000, &x, &y);
    if (x || y) return 5;
    gyro_look_add(&g, sensor + 9000000000, frame + 7000000000, .15, 0);
    gyro_look_take(&g, frame + 8000000000, &x, &y);
    if (fabs(x - .15) > 1e-9) return 6;
    puts("gyro look: even frames, nothing lost");
    return 0;
}
