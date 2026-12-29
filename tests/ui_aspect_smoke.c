// 2D aspect correction: coordinate transform and in-place command rewrites
// (synthetic CoDSP 1.5 render commands, see tools/recomp/runtime/ui_aspect.h).
#include "ui_aspect.h"
#include <stdio.h>
#include <stdlib.h>

static int failures;
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)

static int near(float a, float b) { return fabsf(a - b) < 0.001f; }
static float ld(const uint8_t *p) { return ui_aspect_ld(p); }
static void st(uint8_t *p, float v) { ui_aspect_st(p, v); }
static void put32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }

// Fill a command with recognizable values; every dword is a distinct float.
static void fill(uint8_t *cmd, unsigned size, uint32_t id) {
    for (unsigned k = 0; k < size; k += 4) st(cmd + k, 1000.0f + (float)k);
    put32(cmd, id);
}

// Only the listed float offsets may differ between a and b.
static int only_changed(const uint8_t *a, const uint8_t *b, unsigned size,
                        const unsigned *allowed, int n) {
    for (unsigned k = 0; k < size; k++) {
        if (a[k] == b[k]) continue;
        int ok = 0;
        for (int i = 0; i < n; i++)
            if (k >= allowed[i] && k < allowed[i] + 4) ok = 1;
        if (!ok) return 0;
    }
    return 1;
}

static void transform(void) {
    CHECK(!ui_aspect_active(&(ui_aspect){0}));
    ui_aspect four3 = ui_aspect_for(640, 480);
    CHECK(!ui_aspect_active(&four3));
    ui_aspect portrait = ui_aspect_for(480, 640);
    CHECK(!ui_aspect_active(&portrait));
    CHECK(near(ui_aspect_fov_x(64.3664f), 80.0f));  // the original 80-degree 4:3 camera
    ui_aspect zero = ui_aspect_for(0, 576);
    CHECK(!ui_aspect_active(&zero));
    float x = 100, w = 200;
    CHECK(!ui_aspect_span(&four3, &x, &w) && x == 100 && w == 200);

    ui_aspect a = ui_aspect_for(1280, 576);        // 20:9, s = 0.6

    // Crosshair: right and left bars of 16 px, 30 virtual units from the middle
    // (x2 stretched, x1.2 vertical) end as far from it as the up/down ones.
    for (int dir = -1; dir <= 1; dir += 2) {
        float bx = 640.0f + dir * 60.0f + (dir > 0 ? 0.0f : -16.0f), bw = 16.0f;
        ui_aspect_crosshair_bar(&a, &bx, &bw, dir * 8.0f);
        CHECK(ui_aspect_rotated(&a, &bx, &bw) && near(bw, 16.0f));
        CHECK(near(bx + 8.0f, 640.0f + dir * (36.0f + 8.0f)));
    }
    float same = 100, sw = 16;
    ui_aspect_crosshair_bar(&four3, &same, &sw, 8.0f);
    CHECK(same == 100 && sw == 16);
    CHECK(ui_aspect_active(&a) && near(a.scale, 0.6f) && near(a.centre, 640));
    ui_aspect hd = ui_aspect_for(1920, 1080);      // 16:9, s = 0.75
    CHECK(near(hd.scale, 0.75f));
    CHECK(near(ui_aspect_map(&a, 640), 640));
    // The 640x480 canvas stretched to 1280 px lands in the centred 4:3 area.
    CHECK(near(ui_aspect_map(&a, 2.0f), 640 - 638 * 0.6f));
    CHECK(near(ui_aspect_map(&a, 1278.0f), 640 + 638 * 0.6f));

    x = 100; w = 200;
    CHECK(ui_aspect_span(&a, &x, &w) && near(x, 316) && near(w, 120));
    // Full width: fades, full-screen backgrounds, the capture blend.
    x = 0; w = 1280;
    CHECK(!ui_aspect_span(&a, &x, &w) && x == 0 && w == 1280);
    x = -5; w = 1290;
    CHECK(!ui_aspect_span(&a, &x, &w) && x == -5 && w == 1290);
    x = 0.5f; w = 1279;
    CHECK(!ui_aspect_span(&a, &x, &w));
    // Border-anchored pieces keep their border edge (scope side bars).
    x = 0; w = 128;
    CHECK(ui_aspect_span(&a, &x, &w) && x == 0 && near(w, 640 - 512 * 0.6f));
    x = 1152; w = 128;
    CHECK(ui_aspect_span(&a, &x, &w) && near(x, 640 + 512 * 0.6f) && near(x + w, 1280));
    // Off-screen start (the compass at virtual x = -25) is compressed, not pinned.
    x = -50; w = 320;
    CHECK(ui_aspect_span(&a, &x, &w) && near(x, 640 - 690 * 0.6f) && near(w, 192));
    // Mirrored pic.
    x = 300; w = -100;
    CHECK(ui_aspect_span(&a, &x, &w) && near(x, 436) && near(w, -60));
    // Non-finite input is left alone.
    x = NAN; w = 10;
    CHECK(!ui_aspect_span(&a, &x, &w) && w == 10);
    x = 10; w = INFINITY;
    CHECK(!ui_aspect_span(&a, &x, &w) && x == 10);
    // Text: glyph quads 10 px apart, 8 px wide -> 6 px apart, 4.8 px wide.
    float prev = 0;
    for (int i = 0; i < 5; i++) {
        float gx = 100 + 10.0f * i, gw = 8;
        CHECK(ui_aspect_span(&a, &gx, &gw) && near(gw, 4.8f));
        if (i) CHECK(near(gx - prev, 6));
        prev = gx;
    }
    // Rotated: centre compressed, width scaled, never pinned.
    x = 0; w = 100;
    CHECK(ui_aspect_rotated(&a, &x, &w) && near(x, 256) && near(w, 60));
    x = 0; w = 1280;
    CHECK(!ui_aspect_rotated(&a, &x, &w) && x == 0 && w == 1280);

    // Touch -> virtual 640 X.
    CHECK(ui_aspect_virtual_x(&four3, 65535) == 640 && ui_aspect_virtual_x(&four3, 32767) == 319);
    CHECK(ui_aspect_virtual_x(&a, 0) == 0 && ui_aspect_virtual_x(&a, 65535) == 640);
    CHECK(abs(ui_aspect_virtual_x(&a, 32768) - 320) <= 1);
    // Buffer pixel 256 of 1280 is the left border of the 4:3 area.
    CHECK(ui_aspect_virtual_x(&a, (int)(65535 * 0.2)) <= 1);
    CHECK(ui_aspect_virtual_x(&a, (int)(65535 * 0.1)) == 0);
    // Round trip: virtual 160 drawn at map(320 px) -> touch there -> 160.
    float px = ui_aspect_map(&a, 320.0f);
    CHECK(abs(ui_aspect_virtual_x(&a, (int)(px / 1280.0f * 65535.0f + 0.5f)) - 160) <= 1);
}

static void commands(void) {
    ui_aspect a = ui_aspect_for(1280, 576);
    uint8_t cmd[0x48], before[0x48];

    // 3: gradient pic, x@8 w@0x10.
    fill(cmd, 0x30, UI_CMD_GRADIENT_PIC);
    st(cmd + 8, 100); st(cmd + 0x10, 200);
    memcpy(before, cmd, sizeof cmd);
    CHECK(ui_aspect_rewrite_command(&a, cmd));
    CHECK(near(ld(cmd + 8), 316) && near(ld(cmd + 0x10), 120));
    CHECK(only_changed(before, cmd, 0x30, (unsigned[]){8, 0x10}, 2));

    // 4: rotated pic, x@8 w@0x10, angle@0x28 untouched.
    fill(cmd, 0x2c, UI_CMD_ROTATED_PIC);
    st(cmd + 8, 0); st(cmd + 0x10, 100); st(cmd + 0x28, 45);
    memcpy(before, cmd, sizeof cmd);
    CHECK(ui_aspect_rewrite_command(&a, cmd));
    CHECK(near(ld(cmd + 8), 256) && near(ld(cmd + 0x10), 60) && ld(cmd + 0x28) == 45);
    CHECK(only_changed(before, cmd, 0x2c, (unsigned[]){8, 0x10}, 2));

    // 5: explicit quad, x of each vertex at 8, 0x10, 0x18, 0x20.
    fill(cmd, 0x48, UI_CMD_QUAD);
    const float xs[4] = {100, 300, 300, 100};
    for (int k = 0; k < 4; k++) st(cmd + 8 + 8 * k, xs[k]);
    memcpy(before, cmd, sizeof cmd);
    CHECK(ui_aspect_rewrite_command(&a, cmd));
    for (int k = 0; k < 4; k++) CHECK(near(ld(cmd + 8 + 8 * k), ui_aspect_map(&a, xs[k])));
    CHECK(only_changed(before, cmd, 0x48, (unsigned[]){8, 0x10, 0x18, 0x20}, 4));
    // Full-width quad stays.
    const float full[4] = {0, 1280, 1280, 0};
    for (int k = 0; k < 4; k++) st(cmd + 8 + 8 * k, full[k]);
    memcpy(before, cmd, sizeof cmd);
    CHECK(!ui_aspect_rewrite_command(&a, cmd) && !memcmp(before, cmd, sizeof cmd));
    // Border vertex pinned, the others compressed.
    const float edge[4] = {0, 200, 200, 0};
    for (int k = 0; k < 4; k++) st(cmd + 8 + 8 * k, edge[k]);
    CHECK(ui_aspect_rewrite_command(&a, cmd));
    CHECK(ld(cmd + 8) == 0 && near(ld(cmd + 0x10), ui_aspect_map(&a, 200)) && ld(cmd + 0x20) == 0);

    // Other ids (2 goes through the stack hook, 6 text, 7 3D view, ...) untouched.
    const uint32_t others[] = {0, 1, 2, 6, 7, 8, 9, 10, 11, 12};
    for (unsigned i = 0; i < sizeof others / sizeof *others; i++) {
        fill(cmd, 0x48, others[i]);
        st(cmd + 8, 100); st(cmd + 0x10, 200);
        memcpy(before, cmd, sizeof cmd);
        CHECK(!ui_aspect_rewrite_command(&a, cmd) && !memcmp(before, cmd, sizeof cmd));
    }
    // 4:3 buffer: nothing changes.
    ui_aspect four3 = ui_aspect_for(640, 480);
    fill(cmd, 0x30, UI_CMD_GRADIENT_PIC);
    st(cmd + 8, 100); st(cmd + 0x10, 200);
    memcpy(before, cmd, sizeof cmd);
    CHECK(!ui_aspect_rewrite_command(&four3, cmd) && !memcmp(before, cmd, sizeof cmd));

    // 0x004cd300 stack arguments: x, y, w, h, s1, t1, s2, t2, color*.
    uint8_t args[36], args0[36];
    for (unsigned k = 0; k < sizeof args; k += 4) st(args + k, 2000.0f + (float)k);
    st(args, 100); st(args + 4, 50); st(args + 8, 200); st(args + 12, 40);
    memcpy(args0, args, sizeof args);
    CHECK(ui_aspect_rewrite_stretch_args(&a, args));
    CHECK(near(ld(args), 316) && near(ld(args + 8), 120) && ld(args + 4) == 50 && ld(args + 12) == 40);
    CHECK(only_changed(args0, args, sizeof args, (unsigned[]){0, 8}, 2));
    // Command 10's full-screen capture blend: (0, 0, vidWidth, vidHeight).
    st(args, 0); st(args + 8, 1280);
    memcpy(args0, args, sizeof args);
    CHECK(!ui_aspect_rewrite_stretch_args(&a, args) && !memcmp(args0, args, sizeof args));
}

// HUD anchoring: outer-third elements keep their border distance (scaled),
// the middle third and every menu element stay centred; strings share a zone.
static void hud_zones(void) {
    ui_aspect a = ui_aspect_for(2400, 1080);  // 20:9, scale 0.6
    a.hud = 1;
    float x = 100, w = 200;  // compass-like, left third
    CHECK(ui_aspect_span(&a, &x, &w) && fabsf(x - 60.0f) < 0.01f && fabsf(w - 120.0f) < 0.01f);
    x = 2100; w = 200;       // health-like, right third: right edge 2300 -> 2400 - 100*0.6
    CHECK(ui_aspect_span(&a, &x, &w) && fabsf(x + w - 2340.0f) < 0.01f && fabsf(w - 120.0f) < 0.01f);
    x = 1100; w = 200;       // crosshair-like, centre third
    CHECK(ui_aspect_span(&a, &x, &w) && fabsf(x + 0.5f * w - 1200.0f) < 0.01f);
    float cx = 100, cw = 200;  // rotated compass needle keeps its size and anchors left
    CHECK(ui_aspect_rotated(&a, &cx, &cw) && fabsf(cw - 120.0f) < 0.01f && fabsf(cx + 0.5f * cw - 120.0f) < 0.01f);
    a.cy = a.height * 380 / 480;  // compass icon straight ahead: above the bottom band, inside the compass box
    CHECK(ui_aspect_zone(&a, a.width * 90 / 640) == UI_ZONE_LEFT);
    CHECK(ui_aspect_zone(&a, a.width * 180 / 640) == UI_ZONE_CENTRE);
    a.cy = a.height * 300 / 480;
    CHECK(ui_aspect_zone(&a, a.width * 90 / 640) == UI_ZONE_CENTRE);
    a.cy = -1.0f;
    a.hud = 0;               // menus: centred mapping
    x = 100; w = 200;
    CHECK(ui_aspect_span(&a, &x, &w) && fabsf(x - (1200.0f + (100.0f - 1200.0f) * a.scale)) < 0.01f);
    a.hud = 1;               // strings (virtual 640 units): right third -> right; < 10 % -> left; else centre
    CHECK(ui_aspect_text_zone(&a, 573, 20) == UI_ZONE_CENTRE);  // weapon slot numbers, at the top
    CHECK(ui_aspect_text_zone(&a, 573, 445) == UI_ZONE_RIGHT);   // ammo "15 | 285"
    CHECK(ui_aspect_text_zone(&a, 20, 140) == UI_ZONE_CENTRE);   // objectives list, with its boxes
    CHECK(ui_aspect_text_zone(&a, 5, 350) == UI_ZONE_LEFT);      // game messages
    CHECK(ui_aspect_text_zone(&a, 140, 400) == UI_ZONE_CENTRE);  // subtitles
    a.hud = 0;
    CHECK(ui_aspect_text_zone(&a, 573, 445) == UI_ZONE_CENTRE);
    a.hud = 1;               // only the bottom band anchors: a right-third element at mid height stays centred
    uint8_t args[36] = {0};
    st(args, 2100); st(args + 4, 500); st(args + 8, 200); st(args + 12, 40);
    CHECK(ui_aspect_rewrite_stretch_args_z(&a, args, UI_ZONE_AUTO));
    CHECK(fabsf(ld(args) + 0.5f * ld(args + 8) - (1200.0f + (2200.0f - 1200.0f) * a.scale)) < 0.01f);
    st(args, 2100); st(args + 4, 1000); st(args + 8, 200); st(args + 12, 40);  // bottom band -> right anchored
    CHECK(ui_aspect_rewrite_stretch_args_z(&a, args, UI_ZONE_AUTO) && fabsf(ld(args) + ld(args + 8) - 2340.0f) < 0.01f);
    a.hud = 0;               // menus: a full-width backdrop goes into the centred 4:3 area
    float bx = 0, bw = 2400;
    CHECK(ui_aspect_menu_backdrop(&a, &bx, &bw) && fabsf(bx - 480.0f) < 0.01f && fabsf(bw - 1440.0f) < 0.01f);
    a.hud = 1;               // gameplay: full-width fades stay full width
    bx = 0; bw = 2400;
    CHECK(!ui_aspect_menu_backdrop(&a, &bx, &bw));
}

int main(void) {
    transform();
    commands();
    hud_zones();
    if (failures) { fprintf(stderr, "%d failures\n", failures); return 1; }
    puts("ui_aspect_smoke: ok");
    return 0;
}
