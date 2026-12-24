// Fixed-function state -> GLSL ES 1.00 program, for the native GLES3 draw
// path. Pure C (no GL calls): unit-tested on the host by
// tests/native_gl_shader_smoke.c.
//
// The generated shaders mirror the ones GL4ES builds for the same canonical
// state (fpe_shader.c + shaderconv.c of the pinned GL4ES revision): same
// formulas, same precision qualifiers, same texture2DProj fetch, same
// floor(a*255) alpha test and per-pixel fog. Anything outside the mirrored
// subset is reported as a reason and the draw stays on GL4ES.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "native_gl_bridge.h"

// Native-side reasons (continue the bridge's NGL_R_* numbering).
enum {
    NGL_R_PRIMITIVE = 32,     // not GL_TRIANGLES / _STRIP / _FAN
    NGL_R_INDEX_TYPE,         // indices not GL_UNSIGNED_SHORT
    NGL_R_LIGHTING,           // lighting variant not mirrored (two-sided, color material, separate specular)
    NGL_R_SECONDARY,          // GL_COLOR_SUM / secondary color source
    NGL_R_CLIP_PLANE,
    NGL_R_POINT,
    NGL_R_SHADER_BLEND,       // GL4ES blend emulation in the fragment shader
    NGL_R_TEXGEN,
    NGL_R_TEXENV,             // GL_BLEND texenv or unknown mode/source
    NGL_R_FOG,                // fog coordinate source or unknown mode
    NGL_R_ARRAY,              // array type/size the native path does not upload
    NGL_R_SHADER,             // compile/link failed for this state
    NGL_R_RING,               // streaming buffer full this frame
    NGL_R_EMPTY,              // count <= 0 (GL4ES handles the no-op/error)
    NGL_R_DISABLED,           // path switched off at runtime after an error
    NGL_R_COUNT
};

// Program key: everything that changes the generated GLSL. Plain bytes,
// zero-initialized, compared with memcmp.
typedef struct {
    uint8_t tex[2];            // unit enabled (FPE_TEX_2D)
    uint8_t format[2];         // FPE_TEX_RGBA..
    uint8_t env[2];            // FPE_MODULATE..
    uint8_t texmat[2];         // texture matrix applied
    uint8_t combine[2];        // RGB fn | alpha fn << 4 (COMBINE/COMBINE4 only)
    uint8_t src_rgb[2][4], src_alpha[2][4], op_rgb[2][4], op_alpha[2][4];
    uint8_t rgb_scale[2], alpha_scale[2];
    uint8_t color_array;       // per-vertex color (else uniform current color)
    uint8_t alpha_func;        // FPE_* when alpha test on, else 0 (ALWAYS)
    uint8_t alpha_test;
    uint8_t fog, fog_mode, fog_dist;
    uint8_t highp;
    // fixed-function lighting (GL4ES fpe_state subset)
    uint8_t lighting, light_mask, light_direction, light_cutoff180;
    uint8_t light_localviewer, light_nullexp, normalize;
    // Native-only layout choice (does not change any arithmetic): light,
    // material and product uniforms packed into one highp vec4 array so a
    // light change is one glUniform4fv instead of ~17 calls.
    uint8_t pack_lights;
    uint8_t pad[1];
} ngl_key;

// Translate the bridge state into a key. Returns NGL_OK or a reason.
int ngl_key_build(const gl4es_cr_native_state *s, ngl_key *key);

// Uniforms/attributes a key uses (for setup and upload).
enum {
    NGL_U_MVP = 1u << 0, NGL_U_MV = 1u << 1, NGL_U_TM0 = 1u << 2, NGL_U_TM1 = 1u << 3,
    NGL_U_COLOR = 1u << 4, NGL_U_ALPHAREF = 1u << 5, NGL_U_FOG = 1u << 6,
    NGL_U_ENV0 = 1u << 7, NGL_U_ENV1 = 1u << 8, NGL_U_RGBSCALE0 = 1u << 9,
    NGL_U_RGBSCALE1 = 1u << 10, NGL_U_ALPHASCALE0 = 1u << 11, NGL_U_ALPHASCALE1 = 1u << 12,
    NGL_U_SAMPLER0 = 1u << 13, NGL_U_SAMPLER1 = 1u << 14, NGL_U_LIGHTS = 1u << 15,
};
unsigned ngl_key_uniforms(const ngl_key *key);

// Attribute locations bound before linking.
enum { NGL_A_VERTEX = 0, NGL_A_COLOR = 1, NGL_A_TC0 = 2, NGL_A_TC1 = 3, NGL_A_NORMAL = 4 };

// Writes both shaders. Returns 0 on success, -1 if a buffer is too small or
// the key is outside the supported subset.
int ngl_shader_source(const ngl_key *key, char *vs, size_t vs_cap, char *fs, size_t fs_cap);

uint32_t ngl_key_hash(const ngl_key *key);
// Number of vec4 in the packed light array (1 + 6 per enabled light).
int ngl_packed_light_vec4s(const ngl_key *key);
const char *ngl_reason_name(int reason);
