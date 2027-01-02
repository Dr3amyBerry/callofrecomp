/* Measuring aid: plays by itself when profile/bot exists (absent in normal
 * play), so that two builds can be compared along the same route. One order per
 * line, each starts when the previous one ends; a file that changes while the
 * game runs starts again from its first line:
 *   tap SCANCODE        press a key (SDL scancode; 64 = F7, "god")
 *   key SCANCODE 0|1    hold or release a key
 *   shoot 0|1           pull the trigger twice a second (goes on during the next orders)
 *   go X Y              walk to that point of the map; gives up after 3 s without advancing
 *   face YAW            look that way (degrees)
 *   turn DEGREES MS     turn evenly, right is negative
 *   wait MS
 *   read ADDRESS WORDS  log guest memory (hexadecimal address)
 *   loop                back to the line after "mark" (or the first one)
 * Included by window.c only. */
#ifndef CODRECOMP_PLAY_BOT_H
#define CODRECOMP_PLAY_BOT_H
#include <math.h>
#include <sys/stat.h>

enum { BOT_ORDERS = 256 };
static struct {
    struct { char name[8]; double a, b; } order[BOT_ORDERS];
    int count, at, mark, started, shooting, pressed, walking;
    time_t version;
    Uint64 check, begin, tick, shot, moved, told;
    float from[2];
    unsigned player_time;
} bot;

static float bot_float(uint32_t addr) { float v; memcpy(&v, MEM + addr, sizeof v); return v; }
/* View angle (0 = pitch, 1 = yaw) in the map: the client's plus the 16-bit one the game adds. */
static double bot_view(int i) { return bot_float(GAME_VIEW_ANGLES + i * 4) + (int32_t)mem32(GAME_PLAYER_DELTA_ANGLES + i * 4) * (360 / 65536.0); }
static double bot_angle(double a) { return a - 360 * floor((a + 180) / 360); }  /* to -180..180 */
static void bot_walk(int on) { if (bot.walking != on) { bot.walking = on; window_push_input(1, SDL_SCANCODE_W, on, 0); } }

static void bot_load(const char *path) {
    struct stat st;
    if (stat(path, &st)) { bot.count = 0; return; }
    if (bot.count && st.st_mtime == bot.version) return;
    FILE *f = fopen(path, "r");
    if (!f) return;
    char line[128];
    bot.count = bot.at = bot.mark = bot.started = 0;
    bot.version = st.st_mtime;
    while (bot.count < BOT_ORDERS && fgets(line, sizeof line, f)) {
        char a[32] = "", b[32] = "";
        if (sscanf(line, "%7s %31s %31s", bot.order[bot.count].name, a, b) < 1 || line[0] == '#') continue;
        bot.order[bot.count].a = strtod(a, NULL);  /* also 0x... */
        bot.order[bot.count++].b = strtod(b, NULL);
    }
    fclose(f);
    bot_walk(0);
    printf("bot: %d orders\n", bot.count);
}

/* Turns the view towards a direction of the map at up to 180 degrees a second;
 * returns what is left. Negative pitch is up. */
static double bot_face(double yaw, double seconds) {
    double left = bot_angle(yaw - bot_view(1));
    double up = bot_angle(-bot_view(0));
    double most = 180 * seconds, step = fmin(1, 8 * seconds);
    float pitch = (float)(bot_float(GAME_VIEW_ANGLES) + up * step);
    float turned = (float)(bot_float(GAME_VIEW_ANGLES + 4) + fmax(-most, fmin(most, left * step)));
    memcpy(MEM + GAME_VIEW_ANGLES, &pitch, 4);
    memcpy(MEM + GAME_VIEW_ANGLES + 4, &turned, 4);
    return fabs(left);
}

static void bot_frame(void) {
    static const char *folder;
    static char path[4096];
    if (!folder) {
        const char *set = getenv("CODRECOMP_BOT");
        folder = set ? set : "";
        snprintf(path, sizeof path, "%s", folder);
    }
    if (!folder[0]) return;
    Uint64 now = SDL_GetTicks64();
    if (now - bot.check >= 500) { bot.check = now; bot_load(path); }
    double seconds = fmin(0.1, (double)(now - bot.tick) / 1000);
    if (!bot.count || now == bot.tick) return;
    bot.tick = now;
    /* The mission runs while the player's clock does (not in menus or loading). */
    if (mem32(GAME_PLAYER_TIME) != bot.player_time) { bot.player_time = mem32(GAME_PLAYER_TIME); bot.moved = now; }
    if (now - bot.moved > 250 || mem32(GAME_KEY_CATCHERS) || window_load_state() != 0) { bot.begin = now; return; }
    float at[2] = {bot_float(GAME_PLAYER_ORIGIN), bot_float(GAME_PLAYER_ORIGIN + 4)};
    if (now - bot.told >= 1000) {
        bot.told = now;
        printf("bot: order=%d at=%.0f,%.0f,%.0f yaw=%.0f\n", bot.at + 1, at[0], at[1], bot_float(GAME_PLAYER_ORIGIN + 8), bot_angle(bot_view(1)));
    }
    if (bot.pressed && now - bot.shot >= 120) { bot.pressed = 0; window_push_input(2, SDL_BUTTON_LEFT, 0, 0); }
    else if (bot.shooting && now - bot.shot >= 500) { bot.shot = now; bot.pressed = 1; window_push_input(2, SDL_BUTTON_LEFT, 1, 0); }
    if (bot.at >= bot.count) { bot_walk(0); return; }
    const char *name = bot.order[bot.at].name;
    double a = bot.order[bot.at].a, b = bot.order[bot.at].b;
    int first = !bot.started, done = 1;
    if (first) { bot.started = 1; bot.begin = now; bot.from[0] = at[0]; bot.from[1] = at[1]; }
    if (!strcmp(name, "tap")) {
        if (first) window_push_input(1, (int)a, 1, 0);
        done = now - bot.begin >= 100;
        if (done) window_push_input(1, (int)a, 0, 0);
    } else if (!strcmp(name, "key")) window_push_input(1, (int)a, b != 0, 0);
    else if (!strcmp(name, "shoot")) bot.shooting = a != 0;
    else if (!strcmp(name, "wait")) done = (double)(now - bot.begin) >= a;
    else if (!strcmp(name, "turn")) {
        float yaw = (float)(bot_float(GAME_VIEW_ANGLES + 4) + a * seconds * 1000 / fmax(b, 1));
        memcpy(MEM + GAME_VIEW_ANGLES + 4, &yaw, 4);
        done = (double)(now - bot.begin) >= b;
    } else if (!strcmp(name, "face")) done = bot_face(a, seconds) < 2 || now - bot.begin > 3000;
    else if (!strcmp(name, "go")) {
        double x = a - at[0], y = b - at[1];
        double off = bot_face(atan2(y, x) * 57.29577951308232, seconds);
        if (hypot(at[0] - bot.from[0], at[1] - bot.from[1]) > 40) { bot.begin = now; bot.from[0] = at[0]; bot.from[1] = at[1]; }
        done = hypot(x, y) < 40;
        if (!done && now - bot.begin > 3000) { done = 1; printf("bot: stuck at %.0f,%.0f going to %.0f,%.0f\n", at[0], at[1], a, b); }
        int next = bot.at + 1 < bot.count && !strcmp(bot.order[bot.at + 1].name, "go");
        /* Near the point only straight at it: running while it turns, it would circle around for ever. */
        bot_walk(done ? next : off < (hypot(x, y) < 250 ? 12 : 50));
    } else if (!strcmp(name, "read")) {
        for (uint32_t i = 0; i < (uint32_t)b; i++) {
            uint32_t addr = (uint32_t)a + i * 4;
            if (guest_committed(addr)) printf("bot: %08x %08x %.3f\n", addr, mem32(addr), bot_float(addr));
        }
    } else if (!strcmp(name, "mark")) bot.mark = bot.at + 1;
    else if (!strcmp(name, "loop")) bot.at = bot.mark - 1;
    if (done) { bot.at++; bot.started = 0; }
}
#endif
