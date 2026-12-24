// Text-level mirror check: the native GLES3 path's shaders (native_gl_shader.c)
// against the shaders GL4ES itself generates (fpe_shader.c of the pinned
// checkout) for the same canonical fixed-function states.
//
// Built by tests/test_native_gl.py only when the GL4ES checkout is present:
//   fpe_shader.c + string_utils.c (GL4ES) + this file + native_gl_shader.c.
// Both outputs are normalized (comments/blank lines dropped, GL4ES builtin
// names mapped to the names GL4ES' shaderconv gives them) and the bodies of
// main() must be identical statement by statement.
#include "fpe.h"
#include "fpe_shader.h"
#include "init.h"
#include "../glx/hardext.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "native_gl_shader.h"

hardext_t hardext;
globals4es_t globals4es;

static void replace_all(char *s, size_t cap, const char *from, const char *to) {
    char tmp[16384];
    size_t fl = strlen(from), tl = strlen(to), o = 0;
    for (const char *p = s; *p;) {
        if (!strncmp(p, from, fl)) {
            if (o + tl >= sizeof tmp) break;
            memcpy(tmp + o, to, tl); o += tl; p += fl;
        } else {
            if (o + 1 >= sizeof tmp) break;
            tmp[o++] = *p++;
        }
    }
    tmp[o] = 0;
    snprintf(s, cap, "%s", tmp);
}

// Statements of main(), one per line, comments and blank lines dropped.
static void main_body(const char *src, char *out, size_t cap) {
    const char *m = strstr(src, "void main()");
    out[0] = 0;
    if (!m) return;
    m = strchr(m, '{') + 1;
    size_t o = 0;
    while (*m) {
        const char *e = strchr(m, '\n');
        size_t n = e ? (size_t)(e - m) : strlen(m);
        char line[1024];
        if (n >= sizeof line) n = sizeof line - 1;
        memcpy(line, m, n); line[n] = 0;
        char *t = line;
        while (*t == ' ' || *t == '\t') t++;
        size_t tl = strlen(t);
        while (tl && (t[tl - 1] == ' ' || t[tl - 1] == '\r')) t[--tl] = 0;
        if (*t && strncmp(t, "//", 2) && o + tl + 2 < cap) {
            memcpy(out + o, t, tl); o += tl; out[o++] = '\n'; out[o] = 0;
        }
        if (!e) break;
        m = e + 1;
    }
}

static void gl4es_names(char *s, size_t cap) {
    replace_all(s, cap, "gl_ModelViewProjectionMatrix", "_gl4es_ModelViewProjectionMatrix");
    replace_all(s, cap, "gl_ModelViewMatrix", "_gl4es_ModelViewMatrix");
    replace_all(s, cap, "gl_Vertex", "_gl4es_Vertex");
    replace_all(s, cap, "gl_Color", "_gl4es_Color");
    replace_all(s, cap, "gl_MultiTexCoord0", "_gl4es_MultiTexCoord0");
    replace_all(s, cap, "gl_MultiTexCoord1", "_gl4es_MultiTexCoord1");
    replace_all(s, cap, "gl_Fog.", "_gl4es_Fog_");
    replace_all(s, cap, "gl_FrontLightModelProduct", "_gl4es_FrontLightModelProduct");
    replace_all(s, cap, "gl_NormalMatrix", "_gl4es_NormalMatrix");
    replace_all(s, cap, "gl_Normal", "_gl4es_Normal");
}

static fpe_state_t to_fpe(const gl4es_cr_native_state *b) {
    fpe_state_t st;
    memset(&st, 0, sizeof st);
    for (int i = 0; i < 2; i++) {
        st.texture[i].textype = b->tex_type[i];
        st.texture[i].texformat = b->tex_format[i];
        st.texture[i].texmat = b->tex_mat[i];
        st.texenv[i].texenv = b->tex_env[i];
        st.texcombine[i] = (uint8_t)b->tex_combine[i];
        st.texenv[i].texsrcrgb0 = b->tex_src_rgb[i][0]; st.texenv[i].texsrcrgb1 = b->tex_src_rgb[i][1];
        st.texenv[i].texsrcrgb2 = b->tex_src_rgb[i][2]; st.texenv[i].texsrcrgb3 = b->tex_src_rgb[i][3];
        st.texenv[i].texsrcalpha0 = b->tex_src_alpha[i][0]; st.texenv[i].texsrcalpha1 = b->tex_src_alpha[i][1];
        st.texenv[i].texsrcalpha2 = b->tex_src_alpha[i][2]; st.texenv[i].texsrcalpha3 = b->tex_src_alpha[i][3];
        st.texenv[i].texoprgb0 = b->tex_op_rgb[i][0]; st.texenv[i].texoprgb1 = b->tex_op_rgb[i][1];
        st.texenv[i].texoprgb2 = b->tex_op_rgb[i][2]; st.texenv[i].texoprgb3 = b->tex_op_rgb[i][3];
        st.texenv[i].texopalpha0 = b->tex_op_alpha[i][0]; st.texenv[i].texopalpha1 = b->tex_op_alpha[i][1];
        st.texenv[i].texopalpha2 = b->tex_op_alpha[i][2]; st.texenv[i].texopalpha3 = b->tex_op_alpha[i][3];
        st.texenv[i].texrgbscale = b->tex_rgb_scale[i];
        st.texenv[i].texalphascale = b->tex_alpha_scale[i];
    }
    st.alphatest = b->alpha_test;
    st.alphafunc = b->alpha_func;
    st.fog = b->fog;
    st.fogmode = b->fog_mode;
    st.fogdist = b->fog_dist;
    st.lighting = b->lighting;
    st.light = (uint8_t)b->light_mask;
    st.light_direction = (uint8_t)b->light_direction;
    st.light_cutoff180 = (uint8_t)b->light_cutoff180;
    st.light_localviewer = b->light_localviewer;
    st.cm_front_nullexp = b->light_nullexp;
    st.normalize = b->normalize;
    return st;
}

static unsigned rng = 12345;
static int rnd(int n) { rng = rng * 1103515245u + 12345u; return (int)((rng >> 16) % (unsigned)n); }

static void random_state(gl4es_cr_native_state *b) {
    memset(b, 0, sizeof *b);
    b->highp = 1;
    static const int envs[] = {NGL_FPE_MODULATE, NGL_FPE_ADD, NGL_FPE_DECAL, NGL_FPE_REPLACE,
                               NGL_FPE_COMBINE, NGL_FPE_COMBINE4};
    for (int i = 0; i < 2; i++) {
        if (i == 1 && !b->tex_type[0] && rnd(2)) continue;
        if (!rnd(4)) continue;
        b->tex_type[i] = NGL_FPE_TEX_2D;
        b->tex_format[i] = rnd(7);
        b->tex_mat[i] = rnd(4) == 0;
        b->tex_env[i] = envs[rnd(6)];
        b->texcoord[i].enabled = 1;
        if (b->tex_env[i] >= NGL_FPE_COMBINE) {
            b->tex_combine[i] = rnd(11) | (rnd(11) << 4);
            if ((b->tex_combine[i] & 0xf) >= NGL_FPE_CR_DOT3_RGB && (b->tex_combine[i] & 0xf) <= NGL_FPE_CR_DOT3_RGBA
                && rnd(2)) b->tex_combine[i] = (b->tex_combine[i] & 0xf) | (NGL_FPE_CR_MODULATE << 4);
            static const int srcs[] = {NGL_FPE_SRC_TEXTURE, NGL_FPE_SRC_CONSTANT, NGL_FPE_SRC_PRIMARY_COLOR,
                                       NGL_FPE_SRC_PREVIOUS, NGL_FPE_SRC_ZERO, NGL_FPE_SRC_ONE,
                                       NGL_FPE_SRC_TEXTURE0};
            for (int j = 0; j < 4; j++) {
                b->tex_src_rgb[i][j] = srcs[rnd(7)];
                b->tex_src_alpha[i][j] = rnd(2) ? b->tex_src_rgb[i][j] : srcs[rnd(7)];
                b->tex_op_rgb[i][j] = rnd(4);
                b->tex_op_alpha[i][j] = rnd(2);
            }
            b->tex_rgb_scale[i] = rnd(2);
            b->tex_alpha_scale[i] = rnd(3) == 0;
        }
    }
    b->color_array.enabled = rnd(2);
    if (rnd(2)) { b->alpha_test = 1; b->alpha_func = rnd(8); }
    if (rnd(2)) { b->fog = 1; b->fog_mode = rnd(3); b->fog_dist = rnd(3); }
    if (rnd(2)) {
        b->lighting = 1;
        b->light_mask = rnd(4) ? (1 << rnd(8)) | (rnd(2) ? rnd(256) : 0) : 0;
        b->light_direction = rnd(256) & b->light_mask;
        b->light_cutoff180 = (rnd(3) ? 0 : rnd(256)) & b->light_mask;
        b->light_localviewer = rnd(3) == 0;
        b->light_nullexp = rnd(2);
        b->normalize = rnd(2);
    }
}

// GL4ES drops the combine fields it does not use (fpe_ReleventState); do the
// same so the native key (which keeps them) is compared on equal inputs.
static void canonical(gl4es_cr_native_state *b) {
    for (int i = 0; i < 2; i++) {
        if (!b->tex_type[i] || b->tex_env[i] < NGL_FPE_COMBINE) {
            b->tex_combine[i] = 0;
            for (int j = 0; j < 4; j++)
                b->tex_src_rgb[i][j] = b->tex_src_alpha[i][j] = b->tex_op_rgb[i][j] = b->tex_op_alpha[i][j] = 0;
        } else if (b->tex_env[i] != NGL_FPE_COMBINE4) {
            b->tex_src_rgb[i][3] = b->tex_src_alpha[i][3] = b->tex_op_rgb[i][3] = b->tex_op_alpha[i][3] = 0;
        }
        if (!b->tex_type[i]) { b->tex_format[i] = 0; b->tex_mat[i] = 0; b->tex_rgb_scale[i] = b->tex_alpha_scale[i] = 0; }
    }
    if (!b->alpha_test) b->alpha_func = 0;
    if (!b->fog) b->fog_mode = b->fog_dist = 0;
}

int main(int argc, char **argv) {
    int trials = argc > 1 ? atoi(argv[1]) : 2000;
    hardext.esversion = 2;
    hardext.maxtex = 2;
    hardext.maxlights = 8;
    hardext.maxplanes = 6;
    hardext.highp = 1;
    globals4es.comments = 0;
    int compared = 0, skipped = 0, failures = 0;
    static char vs[16384], fs[16384], a[16384], b[16384], g[16384];
    for (int t = 0; t < trials; t++) {
        gl4es_cr_native_state st;
        random_state(&st);
        canonical(&st);
        ngl_key key;
        if (ngl_key_build(&st, &key) != NGL_OK) { skipped++; continue; }
        if (ngl_shader_source(&key, vs, sizeof vs, fs, sizeof fs)) { printf("FAIL generate %d\n", t); failures++; continue; }
        fpe_state_t fpe = to_fpe(&st);
        for (int stage = 0; stage < 2; stage++) {
            const char *const *gsrc = stage ? fpe_FragmentShader(NULL, &fpe) : fpe_VertexShader(NULL, &fpe);
            snprintf(g, sizeof g, "%s", *gsrc);
            gl4es_names(g, sizeof g);
            main_body(g, a, sizeof a);
            main_body(stage ? fs : vs, b, sizeof b);
            if (getenv("MIRROR_DUMP") && t == atoi(getenv("MIRROR_DUMP")))
                printf("--- trial %d %s (gl4es normalized) ---\n%s--- native ---\n%s", t,
                       stage ? "fragment" : "vertex", a, b);
            if (strcmp(a, b)) {
                if (failures < 5)
                    printf("FAIL trial %d %s shader\n--- gl4es ---\n%s--- native ---\n%s", t,
                           stage ? "fragment" : "vertex", a, b);
                failures++;
            }
        }
        compared++;
    }
    printf("mirror: compared=%d skipped=%d failures=%d\n", compared, skipped, failures);
    return failures ? 1 : 0;
}
