// See native_gl_shader.h. The GLSL text follows GL4ES fpe_shader.c (pinned
// revision ec16bed) for the subset accepted by ngl_key_build.
#include "native_gl_shader.h"
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

int ngl_key_build(const gl4es_cr_native_state *s, ngl_key *k) {
    memset(k, 0, sizeof *k);
    if (s->lighting) {
        if (s->twosided || s->color_material || s->light_separate) return NGL_R_LIGHTING;
        k->lighting = 1;
        k->light_mask = (uint8_t)s->light_mask;
        k->light_direction = (uint8_t)(s->light_direction & s->light_mask);
        k->light_cutoff180 = (uint8_t)(s->light_cutoff180 & s->light_mask);
        k->light_localviewer = s->light_localviewer ? 1 : 0;
        k->light_nullexp = s->light_nullexp ? 1 : 0;
        k->normalize = s->normalize ? 1 : 0;
    }
    if (s->colorsum) return NGL_R_SECONDARY;
    if (s->planes) return NGL_R_CLIP_PLANE;
    if (s->point) return NGL_R_POINT;
    if (s->shader_blend) return NGL_R_SHADER_BLEND;
    for (int i = 0; i < 2; i++) {
        if (!s->tex_type[i]) continue;
        if (s->tex_type[i] != NGL_FPE_TEX_2D) return NGL_R_TEXTURE_UNIT;
        if (s->tex_gen[i]) return NGL_R_TEXGEN;
        if (s->tex_format[i] > NGL_FPE_TEX_DEPTH) return NGL_R_TEXENV;
        const int env = s->tex_env[i];
        if (env != NGL_FPE_MODULATE && env != NGL_FPE_ADD && env != NGL_FPE_DECAL &&
            env != NGL_FPE_REPLACE && env != NGL_FPE_COMBINE && env != NGL_FPE_COMBINE4)
            return NGL_R_TEXENV;  // GL_BLEND: GL4ES appends its last line twice; keep it there
        k->tex[i] = 1;
        k->format[i] = (uint8_t)s->tex_format[i];
        k->env[i] = (uint8_t)env;
        k->texmat[i] = s->tex_mat[i] ? 1 : 0;
        if (env >= NGL_FPE_COMBINE) {
            const int rgb = s->tex_combine[i] & 0xf, alpha = (s->tex_combine[i] >> 4) & 0xf;
            if (rgb > NGL_FPE_CR_MOD_SUB || alpha > NGL_FPE_CR_MOD_SUB) return NGL_R_TEXENV;
            k->combine[i] = (uint8_t)s->tex_combine[i];
            for (int j = 0; j < 4; j++) {
                const int sr = s->tex_src_rgb[i][j], sa = s->tex_src_alpha[i][j];
                if (sr == NGL_FPE_SRC_SECONDARY_COLOR || sa == NGL_FPE_SRC_SECONDARY_COLOR)
                    return NGL_R_SECONDARY;
                if (sr > NGL_FPE_SRC_SECONDARY_COLOR || sa > NGL_FPE_SRC_SECONDARY_COLOR)
                    return NGL_R_TEXENV;
                k->src_rgb[i][j] = (uint8_t)sr;
                k->src_alpha[i][j] = (uint8_t)sa;
                k->op_rgb[i][j] = (uint8_t)s->tex_op_rgb[i][j];
                k->op_alpha[i][j] = (uint8_t)s->tex_op_alpha[i][j];
            }
            k->rgb_scale[i] = s->tex_rgb_scale[i] ? 1 : 0;
            k->alpha_scale[i] = s->tex_alpha_scale[i] ? 1 : 0;
        }
    }
    // TEXTUREn sources must name an enabled unit (GL4ES would not compile otherwise).
    for (int i = 0; i < 2; i++) {
        if (!k->tex[i] || k->env[i] < NGL_FPE_COMBINE) continue;
        for (int j = 0; j < 4; j++) {
            const int srcs[2] = {k->src_rgb[i][j], k->src_alpha[i][j]};
            for (int n = 0; n < 2; n++)
                if (srcs[n] >= NGL_FPE_SRC_TEXTURE0 && srcs[n] < NGL_FPE_SRC_CONSTANT) {
                    const int unit = srcs[n] - NGL_FPE_SRC_TEXTURE0;
                    if (unit > 1 || !k->tex[unit]) return NGL_R_TEXENV;
                }
        }
    }
    // With lighting (no color material) GL4ES never reads gl_Color.
    k->color_array = (s->color_array.enabled && !k->lighting) ? 1 : 0;
    if (s->alpha_test) {
        if (s->alpha_func > 7) return NGL_R_TEXENV;
        k->alpha_test = 1;
        k->alpha_func = (uint8_t)s->alpha_func;
    }
    if (s->fog) {
        if (s->fog_source != NGL_FPE_FOG_SRC_DEPTH || s->fog_mode > NGL_FPE_FOG_LINEAR ||
            s->fog_dist > NGL_FPE_FOG_DIST_RADIAL)
            return NGL_R_FOG;
        k->fog = 1;
        k->fog_mode = (uint8_t)s->fog_mode;
        k->fog_dist = (uint8_t)s->fog_dist;
    }
    k->highp = s->highp ? 1 : 0;
    return NGL_OK;
}

// GL4ES needs the eye-space vertex for fog, positional lights and a local viewer.
static int need_vertex(const ngl_key *k) {
    return k->fog || (k->lighting && (k->light_direction || (k->light_localviewer && k->light_mask)));
}

unsigned ngl_key_uniforms(const ngl_key *k) {
    unsigned u = NGL_U_MVP;
    if (need_vertex(k)) u |= NGL_U_MV;
    if (k->fog) u |= NGL_U_FOG;
    if (k->lighting) u |= NGL_U_LIGHTS;
    else if (!k->color_array) u |= NGL_U_COLOR;
    if (k->alpha_test && k->alpha_func > NGL_FPE_NEVER) u |= NGL_U_ALPHAREF;
    for (int i = 0; i < 2; i++) {
        if (!k->tex[i]) continue;
        u |= i ? NGL_U_SAMPLER1 : NGL_U_SAMPLER0;
        if (k->texmat[i]) u |= i ? NGL_U_TM1 : NGL_U_TM0;
        if (k->env[i] >= NGL_FPE_COMBINE) {
            for (int j = 0; j < 4; j++)
                if (k->src_rgb[i][j] == NGL_FPE_SRC_CONSTANT || k->src_alpha[i][j] == NGL_FPE_SRC_CONSTANT)
                    u |= i ? NGL_U_ENV1 : NGL_U_ENV0;
            if (k->rgb_scale[i]) u |= i ? NGL_U_RGBSCALE1 : NGL_U_RGBSCALE0;
            if (k->alpha_scale[i]) u |= i ? NGL_U_ALPHASCALE1 : NGL_U_ALPHASCALE0;
        }
    }
    return u;
}

typedef struct { char *p; size_t cap, len; int overflow; } sbuf;
static void sb_add(sbuf *b, const char *fmt, ...) {
    if (b->overflow) return;
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(b->p + b->len, b->cap - b->len, fmt, ap);
    va_end(ap);
    if (n < 0 || (size_t)n >= b->cap - b->len) { b->overflow = 1; return; }
    b->len += (size_t)n;
}

// GL4ES fpe_texenvSrc (twosided = 0).
static void texenv_src(char *out, size_t cap, int src, int tmu) {
    if (src == NGL_FPE_SRC_TEXTURE) snprintf(out, cap, "texColor%d", tmu);
    else if (src >= NGL_FPE_SRC_TEXTURE0 && src < NGL_FPE_SRC_CONSTANT)
        snprintf(out, cap, "texColor%d", src - NGL_FPE_SRC_TEXTURE0);
    else if (src == NGL_FPE_SRC_CONSTANT) snprintf(out, cap, "_gl4es_TextureEnvColor_%d", tmu);
    else if (src == NGL_FPE_SRC_PRIMARY_COLOR) snprintf(out, cap, "Color");
    else if (src == NGL_FPE_SRC_PREVIOUS) snprintf(out, cap, "fColor");
    else if (src == NGL_FPE_SRC_ONE) snprintf(out, cap, "vec4(1.0)");
    else snprintf(out, cap, "vec4(0.0)");
}

static void combine_code(sbuf *b, const ngl_key *k, int i) {
    const int texenv = k->env[i];
    const int combine_rgb = k->combine[i] & 0xf, combine_alpha = (k->combine[i] >> 4) & 0xf;
    int src_r[4], op_r[4], src_a[4], op_a[4];
    for (int j = 0; j < 4; j++) {
        src_r[j] = k->src_rgb[i][j]; op_r[j] = k->op_rgb[i][j];
        src_a[j] = k->src_alpha[i][j]; op_a[j] = k->op_alpha[i][j];
    }
    if (texenv != NGL_FPE_COMBINE4) { src_r[3] = src_a[3] = 0; op_r[3] = op_a[3] = 0; }
    if (combine_rgb == NGL_FPE_CR_DOT3_RGBA) {
        src_a[0] = src_a[1] = src_a[2] = -1;
        op_a[0] = op_a[1] = op_a[2] = -1;
        src_r[2] = op_r[2] = -1;
        src_r[3] = op_r[3] = -1;
        src_a[3] = op_a[3] = -1;
    } else {
        if (combine_alpha == NGL_FPE_CR_REPLACE) {
            src_a[1] = src_a[2] = src_a[3] = -1;
            op_a[1] = op_a[2] = op_a[3] = -1;
        } else if (combine_alpha >= NGL_FPE_CR_MOD_ADD || combine_alpha == NGL_FPE_CR_INTERPOLATE) {
            src_a[3] = -1; op_a[3] = -1;
        } else if (!(texenv == NGL_FPE_COMBINE4 &&
                     (combine_alpha == NGL_FPE_CR_ADD || combine_alpha == NGL_FPE_CR_ADD_SIGNED))) {
            src_a[2] = src_a[3] = -1;
            op_a[2] = op_a[3] = -1;
        }
        if (combine_rgb == NGL_FPE_CR_REPLACE) {
            src_r[1] = src_r[2] = src_r[3] = -1;
            op_r[1] = op_r[2] = op_r[3] = -1;
        } else if (combine_rgb >= NGL_FPE_CR_MOD_ADD || combine_rgb == NGL_FPE_CR_INTERPOLATE) {
            src_r[3] = -1; op_r[3] = -1;
        } else if (!(texenv == NGL_FPE_COMBINE4 &&
                     (combine_rgb == NGL_FPE_CR_ADD || combine_rgb == NGL_FPE_CR_ADD_SIGNED))) {
            src_r[2] = src_r[3] = -1;
            op_r[2] = op_r[3] = -1;
        }
    }
    char s[64];
    for (int j = 0; j < 4; j++) {
        if (src_r[j] == src_a[j] && op_r[j] == NGL_FPE_OP_SRCCOLOR && op_a[j] == NGL_FPE_OP_ALPHA) {
            texenv_src(s, sizeof s, src_r[j], i);
            sb_add(b, "Arg%d = %s;\n", j, s);
        } else if (src_r[j] == src_a[j] && op_r[j] == NGL_FPE_OP_MINUSCOLOR && op_a[j] == NGL_FPE_OP_MINUSALPHA) {
            texenv_src(s, sizeof s, src_r[j], i);
            sb_add(b, "Arg%d = vec4(1.) - %s;\n", j, s);
        } else {
            if (op_r[j] != -1) {
                texenv_src(s, sizeof s, src_r[j], i);
                switch (op_r[j]) {
                case NGL_FPE_OP_SRCCOLOR: sb_add(b, "Arg%d.rgb = %s.rgb;\n", j, s); break;
                case NGL_FPE_OP_MINUSCOLOR: sb_add(b, "Arg%d.rgb = vec3(1.) - %s.rgb;\n", j, s); break;
                case NGL_FPE_OP_ALPHA: sb_add(b, "Arg%d.rgb = vec3(%s.a);\n", j, s); break;
                case NGL_FPE_OP_MINUSALPHA: sb_add(b, "Arg%d.rgb = vec3(1. - %s.a);\n", j, s); break;
                }
            }
            if (op_a[j] != -1) {
                texenv_src(s, sizeof s, src_a[j], i);
                switch (op_a[j]) {
                case NGL_FPE_OP_ALPHA: sb_add(b, "Arg%d.a = %s.a;\n", j, s); break;
                case NGL_FPE_OP_MINUSALPHA: sb_add(b, "Arg%d.a = 1. - %s.a;\n", j, s); break;
                }
            }
        }
    }
    const int c4 = texenv == NGL_FPE_COMBINE4;
    if (combine_rgb != NGL_FPE_CR_DOT3_RGBA && combine_rgb != NGL_FPE_CR_DOT3_RGB && combine_rgb == combine_alpha) {
        switch (combine_alpha) {
        case NGL_FPE_CR_REPLACE: sb_add(b, "fColor = Arg0;\n"); break;
        case NGL_FPE_CR_MODULATE: sb_add(b, "fColor = Arg0 * Arg1;\n"); break;
        case NGL_FPE_CR_ADD: sb_add(b, c4 ? "fColor = Arg0*Arg1 + Arg2*Arg3;\n" : "fColor = Arg0 + Arg1;\n"); break;
        case NGL_FPE_CR_ADD_SIGNED:
            sb_add(b, c4 ? "fColor = Arg0*Arg1 + Arg2*Arg3 - vec4(0.5);\n" : "fColor = Arg0 + Arg1 - vec4(0.5);\n"); break;
        case NGL_FPE_CR_INTERPOLATE: sb_add(b, "fColor = Arg0*Arg2 + Arg1*(vec4(1.)-Arg2);\n"); break;
        case NGL_FPE_CR_SUBTRACT: sb_add(b, "fColor = Arg0 - Arg1;\n"); break;
        case NGL_FPE_CR_MOD_ADD: sb_add(b, "fColor = Arg0*Arg2 + Arg1;\n"); break;
        case NGL_FPE_CR_MOD_ADD_SIGNED: sb_add(b, "fColor = Arg0*Arg2 + Arg1 - vec4(0.5);\n"); break;
        case NGL_FPE_CR_MOD_SUB: sb_add(b, "fColor = Arg0*Arg2 - Arg1;\n"); break;
        }
    } else {
        switch (combine_rgb) {
        case NGL_FPE_CR_REPLACE: sb_add(b, "fColor.rgb = Arg0.rgb;\n"); break;
        case NGL_FPE_CR_MODULATE: sb_add(b, "fColor.rgb = Arg0.rgb * Arg1.rgb;\n"); break;
        case NGL_FPE_CR_ADD:
            sb_add(b, c4 ? "fColor.rgb = Arg0.rgb*Arg1.rgb + Arg2.rgb*Arg3.rgb;\n" : "fColor.rgb = Arg0.rgb + Arg1.rgb;\n"); break;
        case NGL_FPE_CR_ADD_SIGNED:
            sb_add(b, c4 ? "fColor.rgb = Arg0.rgb*Arg1.rgb + Arg2.rgb*Arg3.rgb - vec3(0.5);\n"
                         : "fColor.rgb = Arg0.rgb + Arg1.rgb - vec3(0.5);\n"); break;
        case NGL_FPE_CR_INTERPOLATE: sb_add(b, "fColor.rgb = Arg0.rgb*Arg2.rgb + Arg1.rgb*(vec3(1.)-Arg2.rgb);\n"); break;
        case NGL_FPE_CR_SUBTRACT: sb_add(b, "fColor.rgb = Arg0.rgb - Arg1.rgb;\n"); break;
        case NGL_FPE_CR_DOT3_RGB:
            sb_add(b, "fColor.rgb = vec3(4.*((Arg0.r-0.5)*(Arg1.r-0.5)+(Arg0.g-0.5)*(Arg1.g-0.5)+(Arg0.b-0.5)*(Arg1.b-0.5)));\n"); break;
        case NGL_FPE_CR_DOT3_RGBA:
            sb_add(b, "fColor = vec4(4.*((Arg0.r-0.5)*(Arg1.r-0.5)+(Arg0.g-0.5)*(Arg1.g-0.5)+(Arg0.b-0.5)*(Arg1.b-0.5)));\n"); break;
        case NGL_FPE_CR_MOD_ADD: sb_add(b, "fColor.rgb = Arg0.rgb*Arg2.rgb + Arg1.rgb;\n"); break;
        case NGL_FPE_CR_MOD_ADD_SIGNED: sb_add(b, "fColor.rgb = Arg0.rgb*Arg2.rgb + Arg1.rgb - vec3(0.5);\n"); break;
        case NGL_FPE_CR_MOD_SUB: sb_add(b, "fColor.rgb = Arg0.rgb*Arg2.rgb - Arg1.rgb;\n"); break;
        }
        if (combine_rgb != NGL_FPE_CR_DOT3_RGBA) switch (combine_alpha) {
        case NGL_FPE_CR_REPLACE: sb_add(b, "fColor.a = Arg0.a;\n"); break;
        case NGL_FPE_CR_MODULATE: sb_add(b, "fColor.a = Arg0.a * Arg1.a;\n"); break;
        case NGL_FPE_CR_ADD: sb_add(b, c4 ? "fColor.a = Arg0.a*Arg1.a + Arg2.a*Arg3.a;\n" : "fColor.a = Arg0.a + Arg1.a;\n"); break;
        case NGL_FPE_CR_ADD_SIGNED:
            sb_add(b, c4 ? "fColor.a = Arg0.a*Arg1.a + Arg2.a*Arg3.a - 0.5;\n" : "fColor.a = Arg0.a + Arg1.a - 0.5;\n"); break;
        case NGL_FPE_CR_INTERPOLATE: sb_add(b, "fColor.a = Arg0.a*Arg2.a + Arg1.a*(1.-Arg2.a);\n"); break;
        case NGL_FPE_CR_SUBTRACT: sb_add(b, "fColor.a = Arg0.a - Arg1.a;\n"); break;
        case NGL_FPE_CR_MOD_ADD: sb_add(b, "fColor.a = Arg0.a*Arg2.a + Arg1.a;\n"); break;
        case NGL_FPE_CR_MOD_ADD_SIGNED: sb_add(b, "fColor.a = Arg0.a*Arg2.a + Arg1.a - 0.5;\n"); break;
        case NGL_FPE_CR_MOD_SUB: sb_add(b, "fColor.a = Arg0.a*Arg2.a - Arg1.a;\n"); break;
        }
    }
    if (k->rgb_scale[i] && k->alpha_scale[i]) sb_add(b, "fColor *= _gl4es_TexEnvRGBScale_%d;\n", i);
    else {
        if (k->rgb_scale[i]) sb_add(b, "fColor.rgb *= _gl4es_TexEnvRGBScale_%d;\n", i);
        if (k->alpha_scale[i]) sb_add(b, "fColor.a *= _gl4es_TexEnvAlphaScale_%d;\n", i);
    }
}

int ngl_packed_light_vec4s(const ngl_key *k) {
    int n = 0;
    for (int i = 0; i < 8; i++) n += (k->light_mask >> i) & 1;
    return 1 + 6 * n;
}

// Replace every occurrence of `from` in the buffer (in place, bounded).
static void sb_replace(sbuf *b, const char *from, const char *to) {
    const size_t fl = strlen(from), tl = strlen(to);
    char *p = b->p;
    while ((p = strstr(p, from))) {
        if (b->len - fl + tl >= b->cap) { b->overflow = 1; return; }
        memmove(p + tl, p + fl, b->len - (size_t)(p - b->p) - fl + 1);
        memcpy(p, to, tl);
        b->len = b->len - fl + tl;
        p += tl;
    }
}

// Packed layout (same values, same highp precision as GL4ES' struct members):
// _ngl_L[0] = (shininess, alpha, 0, 0); light slot j (enabled lights in order)
// at b = 1 + 6j: position | spotDirection.xyz, spotExponent |
// spotCosCutoff, constant, linear, quadratic attenuation | ambient | diffuse |
// specular products.
static void pack_light_names(sbuf *v, const ngl_key *k) {
    char from[96], to[48];
    sb_replace(v, "_gl4es_FrontMaterial_shininess", "_ngl_L[0].x");
    sb_replace(v, "_gl4es_FrontMaterial_alpha", "_ngl_L[0].y");
    int j = 0;
    for (int i = 0; i < 8; i++) {
        if (!((k->light_mask >> i) & 1)) continue;
        const int b = 1 + 6 * j++;
        static const char *member[] = {"position", "spotDirection", "spotExponent", "spotCosCutoff",
                                       "constantAttenuation", "linearAttenuation", "quadraticAttenuation"};
        static const char *slot[] = {"%d]", "%d].xyz", "%d].w", "%d].x", "%d].y", "%d].z", "%d].w"};
        static const int off[] = {0, 1, 1, 2, 2, 2, 2};
        for (int m = 0; m < 7; m++) {
            snprintf(from, sizeof from, "_gl4es_LightSource_%d.%s", i, member[m]);
            char fmt[16];
            snprintf(fmt, sizeof fmt, "_ngl_L[%s", slot[m]);
            snprintf(to, sizeof to, fmt, b + off[m]);
            sb_replace(v, from, to);
        }
        static const char *prod[] = {"ambient", "diffuse", "specular"};
        for (int m = 0; m < 3; m++) {
            snprintf(from, sizeof from, "_gl4es_FrontLightProduct_%d.%s", i, prod[m]);
            snprintf(to, sizeof to, "_ngl_L[%d]", b + 3 + m);
            sb_replace(v, from, to);
        }
    }
}

int ngl_shader_source(const ngl_key *k, char *vs, size_t vs_cap, char *fs, size_t fs_cap) {
    sbuf v = {vs, vs_cap, 0, 0}, f = {fs, fs_cap, 0, 0};
    if (!vs_cap || !fs_cap) return -1;
    vs[0] = fs[0] = 0;
    const unsigned u = ngl_key_uniforms(k);
    const char *fogp = k->highp ? "highp" : "mediump";
    // GL4ES: FPE shaders get "#version 100" and mediump defaults in both stages.
    static const char *header = "#version 100\nprecision mediump float;\nprecision mediump int;\n";
    // ---- vertex shader ----
    sb_add(&v, "%s", header);
    sb_add(&v, "attribute highp vec4 _gl4es_Vertex;\n");
    if (k->lighting) sb_add(&v, "attribute highp vec3 _gl4es_Normal;\n");
    else if (k->color_array) sb_add(&v, "attribute lowp vec4 _gl4es_Color;\n");
    else sb_add(&v, "uniform lowp vec4 _gl4es_Color;\n");  // GL4ES: current value of the same attribute
    for (int i = 0; i < 2; i++)
        if (k->tex[i]) sb_add(&v, "attribute highp vec4 _gl4es_MultiTexCoord%d;\n", i);
    sb_add(&v, "uniform highp mat4 _gl4es_ModelViewProjectionMatrix;\n");
    if (u & NGL_U_MV) sb_add(&v, "uniform highp mat4 _gl4es_ModelViewMatrix;\n");
    if (k->lighting) {
        // GL4ES declarations (fpe_shader.c + shaderconv.c), same precisions.
        sb_add(&v, "uniform highp mat3 _gl4es_NormalMatrix;\n");
        sb_add(&v, "struct _gl4es_LightModelProducts {\n   vec4 sceneColor;\n};\n"
                   "uniform _gl4es_LightModelProducts _gl4es_FrontLightModelProduct;\n");
        sb_add(&v, "struct _gl4es_FPELightSourceParameters1\n{\n   highp vec4 specular;\n   highp vec4 position;\n"
                   "   highp vec3 spotDirection;\n   highp float spotExponent;\n   highp float spotCosCutoff;\n"
                   "   highp float constantAttenuation;\n   highp float linearAttenuation;\n"
                   "   highp float quadraticAttenuation;\n};\n");
        sb_add(&v, "struct _gl4es_FPELightSourceParameters0\n{\n   highp vec4 specular;\n   highp vec4 position;\n"
                   "   highp vec3 spotDirection;\n   highp float spotExponent;\n   highp float spotCosCutoff;\n};\n");
        sb_add(&v, "struct _gl4es_LightProducts\n{\n   highp vec4 ambient;\n   highp vec4 diffuse;\n"
                   "   highp vec4 specular;\n};\n");
        if (k->pack_lights)
            sb_add(&v, "uniform highp vec4 _ngl_L[%d];\n", ngl_packed_light_vec4s(k));
        else
            sb_add(&v, "uniform highp float _gl4es_FrontMaterial_shininess;\nuniform highp float _gl4es_FrontMaterial_alpha;\n");
        for (int i = 0; i < 8 && !k->pack_lights; i++) {
            if (!(k->light_mask >> i & 1)) continue;
            sb_add(&v, "uniform _gl4es_FPELightSourceParameters%d _gl4es_LightSource_%d;\n", (k->light_direction >> i) & 1, i);
            sb_add(&v, "uniform _gl4es_LightProducts _gl4es_FrontLightProduct_%d;\n", i);
        }
    }
    sb_add(&v, "varying vec4 Color;\n");
    if (k->fog) sb_add(&v, "varying %s %s FogSrc;\n", fogp, k->fog_dist == NGL_FPE_FOG_DIST_RADIAL ? "vec3" : "float");
    for (int i = 0; i < 2; i++) {
        if (!k->tex[i]) continue;
        sb_add(&v, "varying highp vec4 _gl4es_TexCoord_%d;\n", i);
        if (k->texmat[i]) sb_add(&v, "uniform highp mat4 _gl4es_TextureMatrix_%d;\n", i);
    }
    sb_add(&v, "\nvoid main() {\n");
    if (need_vertex(k)) sb_add(&v, "vec4 vertex = _gl4es_ModelViewMatrix * _gl4es_Vertex;\n");
    if (k->lighting)
        sb_add(&v, k->normalize ? "vec3 normal = normalize(_gl4es_NormalMatrix * _gl4es_Normal);\n"
                                : "vec3 normal = _gl4es_NormalMatrix * _gl4es_Normal;\n");
    sb_add(&v, "gl_Position = _gl4es_ModelViewProjectionMatrix * _gl4es_Vertex;\n");
    if (!k->lighting) sb_add(&v, "Color = _gl4es_Color;\n");
    else {  // GL4ES fpe_VertexShader, lighting without color material / two-sided / separate specular
        sb_add(&v, "Color = _gl4es_FrontLightModelProduct.sceneColor;\n");
        sb_add(&v, "highp float att;\nhighp float spot;\nhighp vec3 VP;\nhighp float lVP;\nhighp float nVP;\n"
                   "highp vec3 aa,dd,ss;\nhighp vec3 hi;\n");
        for (int i = 0; i < 8; i++) {
            if (!(k->light_mask >> i & 1)) continue;
            if (!((k->light_direction >> i) & 1)) {
                sb_add(&v, "att = 1.0;\n");
                sb_add(&v, "VP = normalize(_gl4es_LightSource_%d.position.xyz);\n", i);
            } else {
                sb_add(&v, "VP = _gl4es_LightSource_%d.position.xyz - vertex.xyz;\n", i);
                sb_add(&v, "lVP = length(VP);\n");
                sb_add(&v, "att = 1.0/(_gl4es_LightSource_%d.constantAttenuation + lVP*(_gl4es_LightSource_%d.linearAttenuation + _gl4es_LightSource_%d.quadraticAttenuation * lVP));\n", i, i, i);
                sb_add(&v, "VP = normalize(VP);\n");
            }
            if ((k->light_cutoff180 >> i) & 1) {
                sb_add(&v, "spot = max(dot(-VP, _gl4es_LightSource_%d.spotDirection), 0.);\n", i);
                sb_add(&v, "if(spot<_gl4es_LightSource_%d.spotCosCutoff) spot=0.0; else spot=pow(spot, _gl4es_LightSource_%d.spotExponent);\n", i, i);
                sb_add(&v, "att *= spot;\n");
            }
            sb_add(&v, "aa = _gl4es_FrontLightProduct_%d.ambient.xyz;\n", i);
            sb_add(&v, "nVP = dot(normal, VP);\n");
            sb_add(&v, "dd = (nVP>0.)?(nVP * _gl4es_FrontLightProduct_%d.diffuse.xyz):vec3(0.);\n", i);
            sb_add(&v, k->light_localviewer ? "hi = normalize(VP + normalize(-vertex.xyz));\n"
                                            : "hi = normalize(VP + vec3(0., 0., 1.));\n");
            sb_add(&v, "lVP = dot(normal, hi);\n");
            if (k->light_nullexp)
                sb_add(&v, "ss = (nVP>0. && lVP>0.)?(pow(lVP, _gl4es_FrontMaterial_shininess)*_gl4es_FrontLightProduct_%d.specular.xyz):vec3(0.);\n", i);
            else
                sb_add(&v, "ss = (nVP>0. && lVP>0.)?(_gl4es_FrontLightProduct_%d.specular.xyz):vec3(0.);\n", i);
            sb_add(&v, "Color.rgb += att*(aa+dd+ss);\n");
        }
        sb_add(&v, "Color.a = _gl4es_FrontMaterial_alpha;\n");
        sb_add(&v, "Color.rgb = clamp(Color.rgb, 0., 1.);\n");
    }
    if (k->texmat[0] || k->texmat[1]) sb_add(&v, "vec4 tmp_tex;\n");
    for (int i = 0; i < 2; i++) {
        if (!k->tex[i]) continue;
        if (k->texmat[i]) {
            sb_add(&v, "tmp_tex = (_gl4es_TextureMatrix_%d * _gl4es_MultiTexCoord%d);\n", i, i);
            sb_add(&v, "_gl4es_TexCoord_%d = tmp_tex.stpq;\n", i);
        } else sb_add(&v, "_gl4es_TexCoord_%d = _gl4es_MultiTexCoord%d.stpq;\n", i, i);
    }
    if (k->fog) sb_add(&v, k->fog_dist == NGL_FPE_FOG_DIST_RADIAL ? "FogSrc = vertex.xyz;\n" : "FogSrc = vertex.z;\n");
    sb_add(&v, "}\n");
    if (k->pack_lights && k->lighting && !v.overflow) pack_light_names(&v, k);
    // ---- fragment shader ----
    sb_add(&f, "%s", header);
    sb_add(&f, "varying vec4 Color;\n");
    if (k->fog) {
        sb_add(&f, "varying %s %s FogSrc;\n", fogp, k->fog_dist == NGL_FPE_FOG_DIST_RADIAL ? "vec3" : "float");
        // GL4ES gl_FogParameters members, same precisions.
        sb_add(&f, "uniform lowp vec4 _gl4es_Fog_color;\nuniform mediump float _gl4es_Fog_density;\n");
        sb_add(&f, "uniform %s float _gl4es_Fog_start;\nuniform %s float _gl4es_Fog_end;\nuniform %s float _gl4es_Fog_scale;\n",
               k->highp ? "highp" : "mediump", k->highp ? "highp" : "mediump", k->highp ? "highp" : "mediump");
    }
    int combine = 0;
    for (int i = 0; i < 2; i++) {
        if (!k->tex[i]) continue;
        sb_add(&f, "varying highp vec4 _gl4es_TexCoord_%d;\nuniform sampler2D _gl4es_TexSampler_%d;\n", i, i);
        if (k->env[i] >= NGL_FPE_COMBINE) {
            const int n = 1 + k->env[i] - NGL_FPE_COMBINE;
            if (n > combine) combine = n;
            if (k->rgb_scale[i]) sb_add(&f, "uniform float _gl4es_TexEnvRGBScale_%d;\n", i);
            if (k->alpha_scale[i]) sb_add(&f, "uniform float _gl4es_TexEnvAlphaScale_%d;\n", i);
        }
        if (u & (i ? NGL_U_ENV1 : NGL_U_ENV0)) sb_add(&f, "uniform lowp vec4 _gl4es_TextureEnvColor_%d;\n", i);
    }
    if (k->alpha_test && k->alpha_func > NGL_FPE_NEVER) sb_add(&f, "uniform float _gl4es_AlphaRef;\n");
    sb_add(&f, "void main() {\n");
    sb_add(&f, "vec4 fColor = Color;\n");
    if (k->tex[0] || k->tex[1]) {
        for (int i = 0; i < 2; i++)
            if (k->tex[i])
                sb_add(&f, "vec4 texColor%d = texture2DProj(_gl4es_TexSampler_%d, _gl4es_TexCoord_%d);\n", i, i, i);
        if (combine == 2) sb_add(&f, "vec4 Arg0, Arg1, Arg2, Arg3;\n");
        else if (combine) sb_add(&f, "vec4 Arg0, Arg1, Arg2;\n");
        for (int i = 0; i < 2; i++) {
            if (!k->tex[i]) continue;
            const int fmt = k->format[i];
            int needclamp = 1;
            switch (k->env[i]) {
            case NGL_FPE_MODULATE:
                if (fmt == NGL_FPE_TEX_RGB || fmt == NGL_FPE_TEX_LUM) sb_add(&f, "fColor.rgb *= texColor%d.rgb;\n", i);
                else if (fmt == NGL_FPE_TEX_ALPHA) sb_add(&f, "fColor.a *= texColor%d.a;\n", i);
                else sb_add(&f, "fColor *= texColor%d;\n", i);
                needclamp = 0;
                break;
            case NGL_FPE_ADD:
                if (fmt != NGL_FPE_TEX_ALPHA) sb_add(&f, "fColor.rgb += texColor%d.rgb;\n", i);
                if (fmt == NGL_FPE_TEX_INTENSITY || fmt == NGL_FPE_TEX_DEPTH) sb_add(&f, "fColor.a += texColor%d.a;\n", i);
                else sb_add(&f, "fColor.a *= texColor%d.a;\n", i);
                break;
            case NGL_FPE_DECAL:
                sb_add(&f, "fColor.rgb = mix(fColor.rgb, texColor%d.rgb, texColor%d.a);\n", i, i);
                needclamp = 0;
                break;
            case NGL_FPE_REPLACE:
                if (fmt == NGL_FPE_TEX_RGB || fmt == NGL_FPE_TEX_LUM) sb_add(&f, "fColor.rgb = texColor%d.rgb;\n", i);
                else if (fmt == NGL_FPE_TEX_ALPHA) sb_add(&f, "fColor.a = texColor%d.a;\n", i);
                else sb_add(&f, "fColor = texColor%d;\n", i);
                needclamp = 0;
                break;
            case NGL_FPE_COMBINE:
            case NGL_FPE_COMBINE4:
                combine_code(&f, k, i);
                break;
            default:
                return -1;
            }
            if (needclamp) sb_add(&f, "fColor = clamp(fColor, 0., 1.);\n");
        }
    }
    if (k->alpha_test) {
        static const char *op[] = {">=", "!=", ">", "<=", "==", "<"};
        if (k->alpha_func == NGL_FPE_NEVER) sb_add(&f, "discard;\n");
        else if (k->alpha_func >= NGL_FPE_LESS)
            sb_add(&f, "if (floor(fColor.a*255.) %s _gl4es_AlphaRef) discard;\n", op[k->alpha_func - NGL_FPE_LESS]);
    }
    if (k->fog) {
        const char *src = k->fog_dist == NGL_FPE_FOG_DIST_RADIAL ? "length(FogSrc)"
                        : k->fog_dist == NGL_FPE_FOG_DIST_PLANE ? "FogSrc" : "abs(FogSrc)";
        sb_add(&f, "%s float fog_c = %s;\n", fogp, src);
        switch (k->fog_mode) {
        case NGL_FPE_FOG_EXP:
            sb_add(&f, "%s float FogF = clamp(exp(-_gl4es_Fog_density * fog_c), 0., 1.);\n", fogp); break;
        case NGL_FPE_FOG_EXP2:
            sb_add(&f, "%s float FogF = clamp(exp(-(_gl4es_Fog_density * fog_c)*(_gl4es_Fog_density * fog_c)), 0., 1.);\n", fogp); break;
        default:
            sb_add(&f, "%s float FogF = clamp((_gl4es_Fog_end - fog_c) %s, 0., 1.);\n", fogp,
                   k->highp ? "* _gl4es_Fog_scale" : "/ (_gl4es_Fog_end - _gl4es_Fog_start)");
        }
        sb_add(&f, "fColor.rgb = mix(_gl4es_Fog_color.rgb, fColor.rgb, FogF);\n");
    }
    sb_add(&f, "gl_FragColor = fColor;\n}\n");
    return (v.overflow || f.overflow) ? -1 : 0;
}

uint32_t ngl_key_hash(const ngl_key *k) {
    const uint8_t *p = (const uint8_t *)k;
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < sizeof *k; i++) h = (h ^ p[i]) * 16777619u;
    return h;
}

const char *ngl_reason_name(int r) {
    switch (r) {
    case NGL_OK: return "ok";
    case NGL_R_BRIDGE_VERSION: return "bridge_version";
    case NGL_R_GL4ES_ES1: return "es1";
    case NGL_R_LIST: return "list";
    case NGL_R_RENDER_MODE: return "render_mode";
    case NGL_R_GLSL_PROGRAM: return "program";
    case NGL_R_POLYGON_MODE: return "polygon_mode";
    case NGL_R_INTERCEPT: return "intercept";
    case NGL_R_BUFFER_OBJECT: return "vbo";
    case NGL_R_TEXTURE_UNIT: return "tex_unit";
    case NGL_R_FBO: return "fbo";
    case NGL_R_TEX_TARGET: return "tex_target";
    case NGL_R_TEX_ADJUST: return "tex_adjust";
    case NGL_R_PRIMITIVE: return "primitive";
    case NGL_R_INDEX_TYPE: return "index_type";
    case NGL_R_LIGHTING: return "lighting";
    case NGL_R_SECONDARY: return "secondary";
    case NGL_R_CLIP_PLANE: return "clip_plane";
    case NGL_R_POINT: return "point";
    case NGL_R_SHADER_BLEND: return "shader_blend";
    case NGL_R_TEXGEN: return "texgen";
    case NGL_R_TEXENV: return "texenv";
    case NGL_R_FOG: return "fog";
    case NGL_R_ARRAY: return "array";
    case NGL_R_SHADER: return "shader";
    case NGL_R_RING: return "ring";
    case NGL_R_EMPTY: return "empty";
    case NGL_R_DISABLED: return "disabled";
    default: return "other";
    }
}
