// Host test of the native GLES3 path's state -> program mapping
// (runtime/native_gl_shader.c): which states it takes, which it leaves to
// GL4ES (and why), the uniforms each program needs and the GLSL details that
// must match GL4ES (precision, projective fetch, alpha test, fog formula).
#include "native_gl_shader.h"
#include <stdio.h>
#include <string.h>

static int failures;
#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static gl4es_cr_native_state base(void) {
    gl4es_cr_native_state s;
    memset(&s, 0, sizeof s);
    s.highp = 1;
    s.tex_type[0] = NGL_FPE_TEX_2D;
    s.tex_format[0] = NGL_FPE_TEX_RGBA;
    s.tex_env[0] = NGL_FPE_MODULATE;
    s.color_array.enabled = 1;
    return s;
}

static char vs[8192], fs[8192];
static int gen(const gl4es_cr_native_state *s, ngl_key *k) {
    int r = ngl_key_build(s, k);
    if (r) return r;
    return ngl_shader_source(k, vs, sizeof vs, fs, sizeof fs) ? -1 : 0;
}

int main(void) {
    ngl_key k;
    gl4es_cr_native_state s = base();
    CHECK(gen(&s, &k) == 0, "basic state");
    CHECK(strstr(vs, "#version 100\nprecision mediump float;") != NULL, "GL4ES FPE header");
    CHECK(strstr(vs, "attribute highp vec4 _gl4es_Vertex;") && strstr(vs, "attribute lowp vec4 _gl4es_Color;"),
          "attribute precisions");
    CHECK(strstr(fs, "texture2DProj(_gl4es_TexSampler_0, _gl4es_TexCoord_0)") != NULL, "projective fetch");
    CHECK(strstr(fs, "fColor *= texColor0;") != NULL, "modulate rgba");
    CHECK(ngl_key_uniforms(&k) == (NGL_U_MVP | NGL_U_SAMPLER0), "uniforms basic %x", ngl_key_uniforms(&k));

    // Current color instead of a color array -> uniform with the attribute's name.
    s.color_array.enabled = 0;
    CHECK(gen(&s, &k) == 0 && strstr(vs, "uniform lowp vec4 _gl4es_Color;") && (ngl_key_uniforms(&k) & NGL_U_COLOR),
          "constant color uniform");
    s.color_array.enabled = 1;

    // Alpha test GE 0.5 as GL4ES writes it (reference in 0..255 units).
    s.alpha_test = 1; s.alpha_func = 7;  // FPE_GEQUAL
    CHECK(gen(&s, &k) == 0 && strstr(fs, "if (floor(fColor.a*255.) < _gl4es_AlphaRef) discard;"), "alpha GE");
    CHECK(ngl_key_uniforms(&k) & NGL_U_ALPHAREF, "alpharef uniform");
    s.alpha_func = 1;  // NEVER
    CHECK(gen(&s, &k) == 0 && strstr(fs, "discard;\n") && !(ngl_key_uniforms(&k) & NGL_U_ALPHAREF), "alpha NEVER");
    s.alpha_test = 0; s.alpha_func = 0;

    // Fog: linear with highp uses the precomputed scale, without highp the division.
    s.fog = 1; s.fog_mode = NGL_FPE_FOG_LINEAR;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "highp float FogF = clamp((_gl4es_Fog_end - fog_c) * _gl4es_Fog_scale, 0., 1.);")
          && strstr(fs, "abs(FogSrc)") && strstr(vs, "vec4 vertex = _gl4es_ModelViewMatrix * _gl4es_Vertex;"),
          "fog linear highp");
    s.highp = 0;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "/ (_gl4es_Fog_end - _gl4es_Fog_start)") && strstr(fs, "mediump float fog_c"),
          "fog linear mediump");
    s.highp = 1; s.fog_mode = NGL_FPE_FOG_EXP2;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "exp(-(_gl4es_Fog_density * fog_c)*(_gl4es_Fog_density * fog_c))"), "fog exp2");
    s.fog_source = NGL_FPE_FOG_SRC_COORD;
    CHECK(ngl_key_build(&s, &k) == NGL_R_FOG, "fog coordinate stays on GL4ES");
    s.fog = 0; s.fog_mode = 0; s.fog_source = 0;

    // Formats change the texenv statement exactly like GL4ES.
    s.tex_format[0] = NGL_FPE_TEX_ALPHA;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "fColor.a *= texColor0.a;"), "modulate alpha texture");
    s.tex_env[0] = NGL_FPE_REPLACE; s.tex_format[0] = NGL_FPE_TEX_RGB;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "fColor.rgb = texColor0.rgb;"), "replace rgb");
    s.tex_env[0] = NGL_FPE_ADD; s.tex_format[0] = NGL_FPE_TEX_LUM;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "fColor.rgb += texColor0.rgb;") && strstr(fs, "fColor = clamp(fColor, 0., 1.);"),
          "add luminance with clamp");
    s.tex_env[0] = NGL_FPE_BLEND;
    CHECK(ngl_key_build(&s, &k) == NGL_R_TEXENV, "GL_BLEND texenv stays on GL4ES");

    // COMBINE, RGB_SCALE 2: MODULATE(TEXTURE, PRIMARY) rgb, REPLACE(TEXTURE) alpha.
    s = base();
    s.tex_env[0] = NGL_FPE_COMBINE;
    s.tex_combine[0] = NGL_FPE_CR_MODULATE | (NGL_FPE_CR_REPLACE << 4);
    s.tex_src_rgb[0][0] = NGL_FPE_SRC_TEXTURE; s.tex_src_rgb[0][1] = NGL_FPE_SRC_PRIMARY_COLOR;
    s.tex_op_rgb[0][0] = s.tex_op_rgb[0][1] = NGL_FPE_OP_SRCCOLOR;
    s.tex_src_alpha[0][0] = NGL_FPE_SRC_TEXTURE; s.tex_op_alpha[0][0] = NGL_FPE_OP_ALPHA;
    s.tex_rgb_scale[0] = 1;
    CHECK(gen(&s, &k) == 0 && strstr(fs, "Arg0 = texColor0;") && strstr(fs, "Arg1.rgb = Color.rgb;") &&
          strstr(fs, "fColor.rgb = Arg0.rgb * Arg1.rgb;") && strstr(fs, "fColor.a = Arg0.a;") &&
          strstr(fs, "fColor.rgb *= _gl4es_TexEnvRGBScale_0;"), "combine modulate x2");
    CHECK(ngl_key_uniforms(&k) & NGL_U_RGBSCALE0, "rgb scale uniform");
    s.tex_src_rgb[0][1] = NGL_FPE_SRC_TEXTURE0 + 1;  // TEXTURE1 while unit 1 is off
    CHECK(ngl_key_build(&s, &k) == NGL_R_TEXENV, "combine source on a disabled unit");
    s.tex_src_rgb[0][1] = NGL_FPE_SRC_SECONDARY_COLOR;
    CHECK(ngl_key_build(&s, &k) == NGL_R_SECONDARY, "secondary color source");

    // Texture matrix and second unit.
    s = base();
    s.tex_mat[0] = 1;
    s.tex_type[1] = NGL_FPE_TEX_2D; s.tex_format[1] = NGL_FPE_TEX_RGB; s.tex_env[1] = NGL_FPE_MODULATE;
    CHECK(gen(&s, &k) == 0 && strstr(vs, "tmp_tex = (_gl4es_TextureMatrix_0 * _gl4es_MultiTexCoord0);") &&
          strstr(fs, "fColor.rgb *= texColor1.rgb;"), "texmat + unit 1");
    CHECK((ngl_key_uniforms(&k) & (NGL_U_TM0 | NGL_U_SAMPLER1)) == (NGL_U_TM0 | NGL_U_SAMPLER1), "uniforms texmat");

    // Everything the prototype leaves to GL4ES.
    // Lighting as CoD uses it (no color material, one-sided, no separate specular).
    s = base(); s.lighting = 1; s.light_mask = 0x3; s.light_direction = 0x2; s.light_nullexp = 0;
    CHECK(gen(&s, &k) == 0 && k.lighting && !k.color_array && strstr(vs, "attribute highp vec3 _gl4es_Normal;") &&
          strstr(vs, "Color = _gl4es_FrontLightModelProduct.sceneColor;") &&
          strstr(vs, "VP = normalize(_gl4es_LightSource_0.position.xyz);") &&
          strstr(vs, "VP = _gl4es_LightSource_1.position.xyz - vertex.xyz;") &&
          strstr(vs, "ss = (nVP>0. && lVP>0.)?(_gl4es_FrontLightProduct_1.specular.xyz):vec3(0.);") &&
          (ngl_key_uniforms(&k) & (NGL_U_LIGHTS | NGL_U_MV)) == (NGL_U_LIGHTS | NGL_U_MV), "lighting covered");
    // Packed light uniforms: same expressions, members replaced by vec4 slots.
    k.pack_lights = 1;
    CHECK(ngl_shader_source(&k, vs, sizeof vs, fs, sizeof fs) == 0 && !strstr(vs, "_gl4es_LightSource_") &&
          !strstr(vs, "_gl4es_FrontLightProduct_") && !strstr(vs, "_gl4es_FrontMaterial_") &&
          strstr(vs, "uniform highp vec4 _ngl_L[13];") &&
          strstr(vs, "VP = normalize(_ngl_L[1].xyz);") &&
          strstr(vs, "att = 1.0/(_ngl_L[9].y + lVP*(_ngl_L[9].z + _ngl_L[9].w * lVP));") &&
          strstr(vs, "dd = (nVP>0.)?(nVP * _ngl_L[11].xyz):vec3(0.);") &&
          strstr(vs, "Color.a = _ngl_L[0].y;"), "packed lights\n%s", vs);
    CHECK(ngl_packed_light_vec4s(&k) == 13, "packed size");
    s.twosided = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_LIGHTING, "two-sided lighting");
    s.twosided = 0; s.color_material = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_LIGHTING, "color material");
    s.color_material = 0; s.light_separate = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_LIGHTING, "separate specular");
    s = base(); s.colorsum = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_SECONDARY, "color sum");
    s = base(); s.planes = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_CLIP_PLANE, "clip plane");
    s = base(); s.point = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_POINT, "points");
    s = base(); s.shader_blend = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_SHADER_BLEND, "shader blend");
    s = base(); s.tex_gen[0] = 1; CHECK(ngl_key_build(&s, &k) == NGL_R_TEXGEN, "texgen");
    s = base(); s.tex_type[0] = 4; CHECK(ngl_key_build(&s, &k) == NGL_R_TEXTURE_UNIT, "cube map");

    // Keys: equal states -> equal keys/hashes; any program-relevant change differs.
    ngl_key a, b;
    s = base();
    ngl_key_build(&s, &a);
    s.alpha_ref = 99.f; s.fog_color[0] = 0.5f;  // uniforms only
    ngl_key_build(&s, &b);
    CHECK(!memcmp(&a, &b, sizeof a) && ngl_key_hash(&a) == ngl_key_hash(&b), "uniform values do not change the key");
    s.tex_format[0] = NGL_FPE_TEX_RGB;
    ngl_key_build(&s, &b);
    CHECK(memcmp(&a, &b, sizeof a) != 0, "format changes the key");

    // Small buffers fail cleanly.
    s = base();
    ngl_key_build(&s, &k);
    char tiny[16];
    CHECK(ngl_shader_source(&k, tiny, sizeof tiny, fs, sizeof fs) == -1, "overflow detected");
    CHECK(!strcmp(ngl_reason_name(NGL_R_LIGHTING), "lighting"), "reason names");

    printf("shader smoke: failures=%d\n", failures);
    return failures ? 1 : 0;
}
