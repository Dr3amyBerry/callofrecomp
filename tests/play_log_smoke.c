#include "play_log.h"
#define CHECK(c) do { if (!(c)) { printf("line %d: %s", __LINE__, line); return 1; } } while (0)
int main(void) {
    static play_log p;
    char line[200] = "";
    CHECK(play_log_screen(&p, 1000, 1, "", line, sizeof line) && strstr(line, "screen: engine"));
    CHECK(!play_log_screen(&p, 1100, 1, "", line, sizeof line));
    CHECK(play_log_screen(&p, 2000, 5, "sand1", line, sizeof line) && strstr(line, "mission sand1"));
    CHECK(play_log_screen(&p, 9000, 0, "sand1", line, sizeof line) && strstr(line, "hidden after 8.0 s"));
    // 30 s of play at 50 FPS with one slow frame: one line.
    uint64_t now = 9000;
    int lines = 0;
    for (int i = 0; i <= 1500; i++) lines += play_log_frame(&p, now += i == 700 ? 120 : 20, 0, "sand1", line, sizeof line);
    CHECK(lines == 1 && strstr(line, "sand1: 50.") == NULL && strstr(line, "sand1: 49.8 FPS, slowest frame 120 ms, 1 over"));
    // Back from the background: a new period, not a slow frame.
    CHECK(!play_log_frame(&p, now += 60000, 0, "sand1", line, sizeof line) && !p.worst);
    // The game stops drawing: 10 s, then 20 s.
    lines = 0;
    for (int i = 0; i < 100; i++) lines += play_log_watch(&p, now += 250, 0, "sand1", -1, line, sizeof line);
    CHECK(lines == 2 && strstr(line, "no new frame for 20 s"));
    // It draws, but the loading screen never goes away.
    lines = 0;
    char none[200];
    for (int i = 0; i < 300; i++) {
        play_log_frame(&p, now += 250, 1, "sand1", none, sizeof none);
        lines += play_log_watch(&p, now, 5, "sand1", 7, line, sizeof line);
    }
    CHECK(lines == 1 && strstr(line, "loading screen up for 60 s (mission, map sand1, 7 KB read)"));
    // The app was in the background: nothing to say.
    CHECK(!play_log_watch(&p, now += 100000, 5, "sand1", 7, line, sizeof line));
    puts("play log passed");
    return 0;
}
