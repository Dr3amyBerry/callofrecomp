// Interface between the native GLES3 draw path (native_gl.c) and the patched
// GL4ES (tools/recomp/patches/gl4es-native-bridge.patch, opt-in).
//
// GL4ES stays the owner of every OpenGL 1.x state call, texture and matrix.
// For each guest draw, gl4es_cr_native_prepare() hands back the fixed-function
// state exactly as GL4ES would use it for that draw (after its own
// fpe_ReleventState canonicalization and realize_textures), or a reason why
// the draw must stay on GL4ES. The patch carries an identical copy of these
// definitions; version and struct_size are checked on every call.
#pragma once
#include <stdint.h>

#define GL4ES_CR_BRIDGE_VERSION 2

// Canonical values copied from GL4ES fpe.h (stable upstream enums).
enum {
    NGL_FPE_TEX_OFF = 0, NGL_FPE_TEX_2D = 1,
    NGL_FPE_TEX_RGBA = 0, NGL_FPE_TEX_RGB = 1, NGL_FPE_TEX_INTENSITY = 2,
    NGL_FPE_TEX_LUM_ALPHA = 3, NGL_FPE_TEX_LUM = 4, NGL_FPE_TEX_ALPHA = 5, NGL_FPE_TEX_DEPTH = 6,
    NGL_FPE_MODULATE = 0, NGL_FPE_ADD = 1, NGL_FPE_DECAL = 2, NGL_FPE_BLEND = 3,
    NGL_FPE_REPLACE = 4, NGL_FPE_COMBINE = 5, NGL_FPE_COMBINE4 = 6,
    NGL_FPE_ALWAYS = 0, NGL_FPE_NEVER = 1, NGL_FPE_LESS = 2,
    NGL_FPE_FOG_EXP = 0, NGL_FPE_FOG_EXP2 = 1, NGL_FPE_FOG_LINEAR = 2,
    NGL_FPE_FOG_SRC_DEPTH = 0, NGL_FPE_FOG_SRC_COORD = 1,
    NGL_FPE_FOG_DIST_PLANE_ABS = 0, NGL_FPE_FOG_DIST_PLANE = 1, NGL_FPE_FOG_DIST_RADIAL = 2,
    // texenv combine functions / sources / operands (fpe.h FPE_CR_*, FPE_SRC_*, FPE_OP_*)
    NGL_FPE_CR_REPLACE = 0, NGL_FPE_CR_MODULATE = 1, NGL_FPE_CR_ADD = 2, NGL_FPE_CR_ADD_SIGNED = 3,
    NGL_FPE_CR_INTERPOLATE = 4, NGL_FPE_CR_SUBTRACT = 5, NGL_FPE_CR_DOT3_RGB = 6,
    NGL_FPE_CR_DOT3_RGBA = 7, NGL_FPE_CR_MOD_ADD = 8, NGL_FPE_CR_MOD_ADD_SIGNED = 9,
    NGL_FPE_CR_MOD_SUB = 10,
    NGL_FPE_SRC_TEXTURE = 0, NGL_FPE_SRC_TEXTURE0 = 1, NGL_FPE_SRC_CONSTANT = 17,
    NGL_FPE_SRC_PRIMARY_COLOR = 18, NGL_FPE_SRC_PREVIOUS = 19, NGL_FPE_SRC_ZERO = 20,
    NGL_FPE_SRC_ONE = 21, NGL_FPE_SRC_SECONDARY_COLOR = 22,
    NGL_FPE_OP_ALPHA = 0, NGL_FPE_OP_MINUSALPHA = 1, NGL_FPE_OP_SRCCOLOR = 2, NGL_FPE_OP_MINUSCOLOR = 3,
};

// Why a draw stays on GL4ES. 0 = native may draw. Bridge codes < 32,
// native-side codes >= 32 (native_gl_shader.h / native_gl.c).
enum {
    NGL_OK = 0,
    NGL_R_BRIDGE_VERSION = 1,   // struct mismatch between libmain and libGL
    NGL_R_GL4ES_ES1 = 2,        // GL4ES runs on GLES 1.1
    NGL_R_LIST = 3,             // display list compiling or batch pending
    NGL_R_RENDER_MODE = 4,      // GL_SELECT / GL_FEEDBACK
    NGL_R_GLSL_PROGRAM = 5,     // guest GLSL/ARB program bound
    NGL_R_POLYGON_MODE = 6,     // GL_LINE / GL_POINT polygon mode
    NGL_R_INTERCEPT = 7,        // GL4ES would emulate the draw (renderlist path)
    NGL_R_BUFFER_OBJECT = 8,    // guest VBO bound for an array or the indices
    NGL_R_TEXTURE_UNIT = 9,     // texture enabled on unit >= 2
    NGL_R_FBO = 10,             // GL4ES FBO emulation active
    NGL_R_TEX_TARGET = 11,      // 1D/3D/rect/cube/stream texture (not plain 2D)
    NGL_R_TEX_ADJUST = 12,      // GL4ES NPOT texture-coordinate adjustment
    NGL_R_COUNT_BRIDGE = 16,
};

typedef struct {
    int enabled, size, type, stride;  // stride as given by the guest (0 = packed)
    const void *pointer;              // host pointer (guest memory)
} gl4es_cr_array;

typedef struct {
    int version, struct_size;
    // Canonical fixed-function state (GL4ES fpe_ReleventState, units 0..1).
    int tex_type[2], tex_format[2], tex_env[2], tex_mat[2], tex_gen[2];
    int tex_combine[2];          // RGB function low 4 bits, alpha function high 4 bits
    int tex_src_rgb[2][4], tex_src_alpha[2][4], tex_op_rgb[2][4], tex_op_alpha[2][4];
    int tex_rgb_scale[2], tex_alpha_scale[2];  // flags: scale != 1
    int alpha_test, alpha_func;
    int fog, fog_mode, fog_source, fog_dist;
    int lighting, colorsum, planes, point, shader_blend;
    int highp;                   // GL4ES hardext.highp (fragment highp available)
    // Uniform values exactly as GL4ES would upload them.
    float alpha_ref;             // floorf(ref * 255)
    float fog_color[4], fog_density, fog_start, fog_end, fog_scale;
    float env_color[2][4], rgb_scale[2], alpha_scale[2];
    float color[4];              // current color (used when the color array is off)
    const float *mvp, *mv, *tex_matrix[2];
    // Client arrays (GL4ES vao). normal is filled for completeness.
    gl4es_cr_array vertex, color_array, normal, texcoord[2];
    int locked, lock_first, lock_count;
    // GLES objects GL4ES believes are current; native_gl restores them.
    unsigned program, array_buffer;
    // Fixed-function lighting (filled only when lighting is on): canonical
    // flags from fpe_ReleventState and the values GL4ES uploads (products
    // material.front x light, scene color, normal matrix).
    int light_mask, light_direction, light_cutoff180, light_localviewer, light_nullexp;
    int twosided, color_material, light_separate, normalize;
    float light_position[8][4], light_spot_direction[8][3], light_spot_exponent[8], light_spot_cutoff[8];
    float light_attenuation[8][3], light_product[8][3][4];
    float scene_color[4], shininess, material_alpha;
    const float *normal_matrix;
} gl4es_cr_native_state;

// mode: guest primitive. Returns NGL_OK or an NGL_R_* reason.
typedef int (*gl4es_cr_native_prepare_fn)(gl4es_cr_native_state *state, int mode);
