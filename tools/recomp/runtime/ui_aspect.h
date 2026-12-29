// 2D aspect correction for CoD 1.5 on screens wider than 4:3.
//
// Menus, text and HUD are authored on a virtual 640x480 canvas that the game
// stretches over the whole render buffer. The renderer back end receives
// every 2D quad in buffer pixels; this header compresses X towards the screen
// centre so the canvas occupies a centred 4:3 area:
//     s = (4/3) / (W/H),  x' = cx + (x - cx) * s,  cx = W/2.
// Y, texture coordinates, colours and every 3D command are never touched.
//
// Quads that span the whole width (fades, full-screen backgrounds, the
// screen-capture blend) stay as they are. An edge that lies on the left or
// right border of the screen (within one pixel) also stays there, so
// overlays built from border-anchored pieces (scope side bars, letterbox)
// still close the gap between the 4:3 area and the border.
//
// Command layouts of the CoDSP 1.5 render command list (RB_ExecuteRenderCommands
// at 0x004cea70), byte offsets from the command start, floats unless noted:
//   2 stretch pic     [id, shader, x, y, w, h, s1, t1, s2, t2]   -> 0x004cd300 (x,y,w,h pushed)
//   3 gradient pic    [.., x@8, y@0xc, w@0x10, h@0x14, s/t@0x18..0x24, rgba@0x28], 0x30 bytes -> 0x004cd540 (EDI)
//   4 rotated pic     [.., x@8, y@0xc, w@0x10, h@0x14, s/t, angle@0x28], 0x2c bytes  -> 0x004cd740 (EDI)
//   5 explicit quad   [.., 4 x,y pairs @8..0x24, 4 s,t pairs @0x28..0x44], 0x48 bytes -> 0x004cda10 (EDI)
//   6 text            [.., x, y, font, scale, rgba, ...] virtual 640x480 units; each glyph
//                     goes through 0x004cdc10 (to pixels) and then 0x004cd300.
//  10 capture blend   full-screen quad drawn through 0x004cd300.
#ifndef CODRECOMP_UI_ASPECT_H
#define CODRECOMP_UI_ASPECT_H
#include <math.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    float width, height, centre, scale;  // scale 0: no correction
    int hud;  // gameplay (no menu/console): outer-third elements anchor to the borders
    float cy; // centre Y of the element being rewritten (< 0: unknown)
} ui_aspect;

// Horizontal anchor of one 2D element: border-relative in the HUD, centred otherwise.
enum { UI_ZONE_AUTO = 2, UI_ZONE_LEFT = -1, UI_ZONE_CENTRE = 0, UI_ZONE_RIGHT = 1 };

static inline ui_aspect ui_aspect_for(int width, int height) {
    ui_aspect a = {(float)width, (float)height, 0.5f * (float)width, 0.0f, 0, -1.0f};
    if (width <= 0 || height <= 0 || width > 16384 || height > 16384) return a;
    double s = (4.0 / 3.0) * (double)height / (double)width;
    if (s > 0.2 && s < 0.9999) a.scale = (float)s;
    return a;
}

static inline int ui_aspect_active(const ui_aspect *a) { return a->scale > 0.0f; }

static inline float ui_aspect_map(const ui_aspect *a, float x) {
    return a->centre + (x - a->centre) * a->scale;
}

// Horizontal field of view (degrees) of the centred 4:3 area for a vertical one.
static inline float ui_aspect_fov_x(float fov_y) {
    const double half = (double)fov_y * (3.14159265358979323846 / 360.0);
    return (float)(atan(tan(half) * (4.0 / 3.0)) * (360.0 / 3.14159265358979323846));
}

// Crosshair bar (square, centre x + w/2). Its distance to the middle is a part
// in 640-unit coordinates, which has to be compressed, plus raw pixels (the bar
// itself: offset, + right / - left), which do not. Undo the compression that
// the back end will apply to the bar and to those pixels.
static inline void ui_aspect_crosshair_bar(const ui_aspect *a, float *x, float *w, float offset) {
    if (!ui_aspect_active(a) || !isfinite(*x) || !isfinite(*w) || !isfinite(offset)) return;
    const float c = *x + 0.5f * *w + offset * (1.0f / a->scale - 1.0f);
    *w /= a->scale;
    *x = c - 0.5f * *w;
}

static inline int ui_aspect_full_width(const ui_aspect *a, float lo, float hi) {
    return lo <= 1.0f && hi >= a->width - 1.0f;
}

// Zone of an element from its centre: in the HUD the outer thirds keep their
// distance to the nearest border (compass, health, ammo); menus stay centred
// so they line up with their full-screen backgrounds.
static inline int ui_aspect_zone(const ui_aspect *a, float centre) {
    if (!a->hud) return UI_ZONE_CENTRE;
    // The compass (ui/menudef.h of both games: x -25, y 345, 160x160 on the
    // 640x480 canvas) starts above the bottom band: friends and objectives
    // drawn over its upper part belong to it.
    if (a->cy >= a->height * (345.0f / 480.0f) && centre <= a->width * (135.0f / 640.0f)) return UI_ZONE_LEFT;
    // Only the bottom HUD band (compass, stance, health, ammo) anchors to the
    // borders; weapon slots, scoreboards and the like stay centred together.
    if (a->cy >= 0.0f && a->cy < a->height * 0.8f) return UI_ZONE_CENTRE;
    if (centre < a->width / 3.0f) return UI_ZONE_LEFT;
    if (centre > a->width * (2.0f / 3.0f)) return UI_ZONE_RIGHT;
    return UI_ZONE_CENTRE;
}

static inline float ui_aspect_zone_map(const ui_aspect *a, int zone, float x) {
    if (zone == UI_ZONE_LEFT) return x * a->scale;
    if (zone == UI_ZONE_RIGHT) return a->width - (a->width - x) * a->scale;
    return ui_aspect_map(a, x);
}

// One X coordinate: border-anchored edges stay, the rest follows the zone.
static inline float ui_aspect_edge_z(const ui_aspect *a, int zone, float x) {
    if (fabsf(x) <= 1.0f || fabsf(x - a->width) <= 1.0f) return x;
    return ui_aspect_zone_map(a, zone, x);
}
static inline float ui_aspect_edge(const ui_aspect *a, float x) {
    return ui_aspect_edge_z(a, UI_ZONE_CENTRE, x);
}

// Axis-aligned quad from x to x + w (w may be negative for mirrored pics).
static inline int ui_aspect_span_z(const ui_aspect *a, float *x, float *w, int zone) {
    if (!ui_aspect_active(a) || !isfinite(*x) || !isfinite(*w)) return 0;
    const float x0 = *x, x1 = *x + *w;
    if (ui_aspect_full_width(a, fminf(x0, x1), fmaxf(x0, x1))) return 0;
    if (zone == UI_ZONE_AUTO) zone = ui_aspect_zone(a, 0.5f * (x0 + x1));
    const float n0 = ui_aspect_edge_z(a, zone, x0), n1 = ui_aspect_edge_z(a, zone, x1);
    *x = n0;
    *w = n1 - n0;
    return 1;
}
static inline int ui_aspect_span(const ui_aspect *a, float *x, float *w) {
    return ui_aspect_span_z(a, x, w, UI_ZONE_AUTO);
}

// Rotated pic: the back end rotates the w x h box about its centre in pixel
// space, so narrowing w (not the rotated corners) keeps the picture round.
static inline int ui_aspect_rotated(const ui_aspect *a, float *x, float *w) {
    if (!ui_aspect_active(a) || !isfinite(*x) || !isfinite(*w)) return 0;
    const float x0 = *x, x1 = *x + *w;
    if (ui_aspect_full_width(a, fminf(x0, x1), fmaxf(x0, x1))) return 0;
    const float c = x0 + 0.5f * *w;
    const float nc = ui_aspect_zone_map(a, ui_aspect_zone(a, c), c);
    *w = *w * a->scale;
    *x = nc - 0.5f * *w;
    return 1;
}

static inline float ui_aspect_ld(const uint8_t *p) { float v; memcpy(&v, p, sizeof v); return v; }
static inline void ui_aspect_st(uint8_t *p, float v) { memcpy(p, &v, sizeof v); }

// x at p, w at p + width_offset (stack arguments of 0x004cd300, commands 3/4).
static inline int ui_aspect_rewrite_span(const ui_aspect *a0, uint8_t *p,
                                         unsigned width_offset, int rotated) {
    ui_aspect el = *a0, *a = &el;  // y at p + 4, h at p + 12 in every layout
    el.cy = ui_aspect_ld(p + 4) + 0.5f * ui_aspect_ld(p + 12);
    if (!isfinite(el.cy)) el.cy = -1.0f;
    float x = ui_aspect_ld(p), w = ui_aspect_ld(p + width_offset);
    if (!(rotated ? ui_aspect_rotated(a, &x, &w) : ui_aspect_span(a, &x, &w))) return 0;
    ui_aspect_st(p, x);
    ui_aspect_st(p + width_offset, w);
    return 1;
}

// Command 5: four vertices with explicit coordinates.
static inline int ui_aspect_rewrite_quad(const ui_aspect *a0, uint8_t *cmd) {
    if (!ui_aspect_active(a0)) return 0;
    ui_aspect el = *a0, *a = &el;
    float x[4], lo = INFINITY, hi = -INFINITY, ysum = 0.0f;
    for (int k = 0; k < 4; k++) ysum += ui_aspect_ld(cmd + 12 + 8 * k);
    el.cy = isfinite(ysum) ? 0.25f * ysum : -1.0f;
    for (int k = 0; k < 4; k++) {
        x[k] = ui_aspect_ld(cmd + 8 + 8 * k);
        if (!isfinite(x[k])) return 0;
        lo = fminf(lo, x[k]);
        hi = fmaxf(hi, x[k]);
    }
    if (ui_aspect_full_width(a, lo, hi)) return 0;
    const int zone = ui_aspect_zone(a, 0.5f * (lo + hi));
    for (int k = 0; k < 4; k++) ui_aspect_st(cmd + 8 + 8 * k, ui_aspect_edge_z(a, zone, x[k]));
    return 1;
}

enum { UI_CMD_STRETCH_PIC = 2, UI_CMD_GRADIENT_PIC = 3, UI_CMD_ROTATED_PIC = 4, UI_CMD_QUAD = 5 };

// Rewrite one render command in place (ids 3, 4, 5). Returns 1 when changed.
static inline int ui_aspect_rewrite_command(const ui_aspect *a, uint8_t *cmd) {
    uint32_t id;
    memcpy(&id, cmd, sizeof id);
    switch (id) {
    case UI_CMD_GRADIENT_PIC: return ui_aspect_rewrite_span(a, cmd + 8, 8, 0);
    case UI_CMD_ROTATED_PIC: return ui_aspect_rewrite_span(a, cmd + 8, 8, 1);
    case UI_CMD_QUAD: return ui_aspect_rewrite_quad(a, cmd);
    default: return 0;
    }
}

// Touch position 0..65535 across the buffer -> virtual 640-unit X of the
// compressed canvas (the inverse of ui_aspect_map), clamped to 0..640.
static inline int ui_aspect_virtual_x(const ui_aspect *a, int x) {
    if (!ui_aspect_active(a)) return x * 640 / 65535;
    double u = 0.5 + ((double)x / 65535.0 - 0.5) / a->scale;
    double v = floor(u * 640.0);
    return v < 0.0 ? 0 : v > 640.0 ? 640 : (int)v;
}

// Stretch pic emitter 0x004cd300(x, y, w, h, ...): args = ESP + 4.
static inline int ui_aspect_rewrite_stretch_args(const ui_aspect *a, uint8_t *args) {
    return ui_aspect_rewrite_span(a, args, 8, 0);
}
// Same, with an explicit zone (text glyphs share the zone of their string).
static inline int ui_aspect_rewrite_stretch_args_z(const ui_aspect *a0, uint8_t *args, int zone) {
    ui_aspect el = *a0, *a = &el;
    el.cy = ui_aspect_ld(args + 4) + 0.5f * ui_aspect_ld(args + 12);
    if (!isfinite(el.cy)) el.cy = -1.0f;
    float x = ui_aspect_ld(args), w = ui_aspect_ld(args + 8);
    if (!ui_aspect_span_z(a, &x, &w, zone)) return 0;
    ui_aspect_st(args, x);
    ui_aspect_st(args + 8, w);
    return 1;
}

// Zone of a whole text string from its start X (0x004cdcc0 has no width yet).
// The text emitter receives X in virtual 640 units (UI audit 2026-12-23): ammo
// "15 | 285" starts at 573/640. Right third of the bottom HUD band (as for the
// pictures) -> right anchored; above it, the numbers of the weapon slots stay
// centred with their icons. Hugging the left border -> left in the bottom band (< 10 %)
// and for the game messages, which start at 5; the objectives list (text from 20,
// its boxes from 6) stays centred with its boxes and lines. Anything else
// (subtitles start at ~22 %, centred messages) -> centred.
static inline int ui_aspect_text_zone(const ui_aspect *a, float x640, float y640) {
    if (!a->hud || !isfinite(x640)) return UI_ZONE_CENTRE;
    const float u = x640 / 640.0f;
    const int band = y640 >= 480.0f * 0.8f;
    if (u > 2.0f / 3.0f && band) return UI_ZONE_RIGHT;
    if (u < 0.10f && (band || x640 < 12.0f)) return UI_ZONE_LEFT;
    return UI_ZONE_CENTRE;
}

// Menus: a full-width backdrop (menu art, loading picture) is drawn inside the
// centred 4:3 area too, so its painted logo/bars line up with the menu items.
// Returns 1 when rewritten; the caller fills the side bars with a blurred,
// mirrored copy of the artwork next to them (guest.c, before the swap).
static inline int ui_aspect_menu_backdrop(const ui_aspect *a, float *x, float *w) {
    if (!ui_aspect_active(a) || a->hud || !isfinite(*x) || !isfinite(*w)) return 0;
    const float x0 = *x, x1 = *x + *w;
    if (!ui_aspect_full_width(a, fminf(x0, x1), fmaxf(x0, x1))) return 0;
    const float n0 = ui_aspect_map(a, x0), n1 = ui_aspect_map(a, x1);
    *x = n0;
    *w = n1 - n0;
    return 1;
}
#endif
