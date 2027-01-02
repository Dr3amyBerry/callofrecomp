#include <SDL.h>
#include <jni.h>
#include <unistd.h>
#include <fcntl.h>
#include <dlfcn.h>
#include <sys/stat.h>
#include "../tools/recomp/runtime/guest_addresses.h"
#include "../tools/recomp/runtime/widescreen.h"
#include "../tools/recomp/runtime/frame_pacing.h"
#include "../tools/recomp/runtime/launch_profile.h"
#include "../tools/recomp/runtime/package_info.h"
#define main engine_main
#include "../tools/recomp/hosts/engine_host.c"
#undef main

JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeInput(
    JNIEnv *env, jclass cls, jint kind, jint control, jint x, jint y) {
    (void)env; (void)cls;
    return window_push_input(kind, control, x, y);
}

/* nativeKeyboard: Android's keyboard for the console; bottom is the lower edge of its
 * input line in view pixels, 0 hides the keyboard. */
/* Settings: allow the game's own cheat commands (guest.c applies it). */
extern void guest_allow_cheats(int allowed);
JNIEXPORT void JNICALL Java_org_callofrecomp_GameActivity_nativeCheats(JNIEnv *env, jclass cls, jboolean allowed) {
    (void)env; (void)cls;
    guest_allow_cheats(allowed);
}
JNIEXPORT void JNICALL Java_org_callofrecomp_GameActivity_nativeKeyboard(JNIEnv *env, jclass cls, jint bottom) {
    (void)env; (void)cls;
    window_push_input(5, bottom > 0, bottom, 0);
}

extern int window_fps(void);
extern uint8_t *MEM;
/* cls.keyCatchers (Key_GetCatcher returns it; bit 1 console,
 * 2 UI menu, 4 message, 8 cgame). Java reads it only after loading ends. */
JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeKeyCatchers(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    if (!MEM) return 0;
    uint32_t value;
    memcpy(&value, MEM + GAME_KEY_CATCHERS, sizeof value);
#ifdef GAME_CLIENT_STATE
    uint32_t state;
    memcpy(&state, MEM + GAME_CLIENT_STATE, sizeof state);
    if (state == 3) value |= 2;  // full-screen video: no touch controls over it, a tap skips it
#endif
    return (jint)value;
}
/* AIM is "toggle cl_run": its cvar (integer at 0x20) is 0 while aiming down the sights. */
JNIEXPORT jboolean JNICALL Java_org_callofrecomp_GameActivity_nativeAiming(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    uint32_t cvar = 0, run = 1;
    if (MEM) memcpy(&cvar, MEM + GAME_CVAR_RUN, sizeof cvar);
    if (cvar) memcpy(&run, MEM + cvar + 0x20, sizeof run);
    return !run;
}
/* The phone turned this many degrees since its previous reading (time of this one, in ns). */
extern void window_turn(int64_t time, double right, double down);
JNIEXPORT void JNICALL Java_org_callofrecomp_GameActivity_nativeTurn(JNIEnv *env, jclass cls, jlong time, jfloat right, jfloat down) {
    (void)env; (void)cls;
    window_turn(time, right, down);
}
JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeFps(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    return window_fps();  /* frames per second x10, updated twice a second */
}

extern int window_load_state(void);
extern void window_watch(void);
JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeLoadState(
    JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    window_watch();  /* the app asks every 250 ms: also notices a game that stopped drawing */
    return window_load_state();
}
/* Loading bar: KB read by the current map load (-1 when no map is loading)
 * and the map's name, both from runtime/window.c. */
extern int window_load_kb(void);
extern int window_shader_permille(void);
JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeShaderPermille(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    return window_shader_permille();
}
extern int shader_prep_wants_help(void);
JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeShaderHelp(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    return shader_prep_wants_help();
}
extern const char *window_load_map(void);
JNIEXPORT jint JNICALL Java_org_callofrecomp_GameActivity_nativeLoadKb(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    return window_load_kb();
}
JNIEXPORT jstring JNICALL Java_org_callofrecomp_GameActivity_nativeLoadMap(JNIEnv *env, jclass cls) {
    (void)cls;
    char name[64];
    snprintf(name, sizeof name, "%s", window_load_map());  // copy: the game thread may rewrite it
    for (char *c = name; *c; c++) if ((unsigned char)*c < 0x20 || (unsigned char)*c > 0x7e) *c = '_';
    return (*env)->NewStringUTF(env, name);
}

/* Before the engine starts: tells the player when this APK is not the published one. The game runs either way. */
static void package_notice(void) {
    Dl_info self;
    char path[4096];
    int state = PACKAGE_UNKNOWN;
    if (dladdr((void *)package_notice, &self) && self.dli_fname && package_path(self.dli_fname, path, sizeof path))
        state = package_check(path);
    printf("codrecomp: package %d\n", state);
    if (state != PACKAGE_OTHER) return;
    int spanish = 0, pressed = 0;
    SDL_Locale *locales = SDL_GetPreferredLocales();
    if (locales) { spanish = locales->language && !strcmp(locales->language, "es"); SDL_free(locales); }
    const SDL_MessageBoxButtonData buttons[] = {
        {SDL_MESSAGEBOX_BUTTON_ESCAPEKEY_DEFAULT, 0, spanish ? "Continuar" : "Continue"},
        {SDL_MESSAGEBOX_BUTTON_RETURNKEY_DEFAULT, 1, spanish ? "Ver GitHub" : "Open GitHub"}};
    const SDL_MessageBoxData box = {SDL_MESSAGEBOX_WARNING, NULL,
        spanish ? "Esta copia fue alterada" : "This copy was altered",
        spanish ? "No lleva la firma original de CallofRecomp. La app es gratis; descarga la original en:\ngithub.com/Dr3amyBerry/callofrecomp"
                : "It does not carry the original CallofRecomp signature. The app is free; get the original at:\ngithub.com/Dr3amyBerry/callofrecomp",
        2, buttons, NULL};
    if (!SDL_ShowMessageBox(&box, &pressed) && pressed == 1) SDL_OpenURL("https://github.com/Dr3amyBerry/callofrecomp/releases/latest");
}

__attribute__((visibility("default"))) int SDL_main(int argc, char **argv) {
    if (argc < 3) return 1;
    mkdir(argv[2], 0700);
    char log[4096];
    snprintf(log, sizeof log, "%s/codrecomp.log", argv[2]);
    /* Opening the game again must not lose the log of the session that failed. */
    char previous_log[4096];
    snprintf(previous_log, sizeof previous_log, "%s/codrecomp.prev.log", argv[2]);
    rename(log, previous_log);
    int fd = open(log, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd >= 0) { dup2(fd, STDOUT_FILENO); dup2(fd, STDERR_FILENO); close(fd); }
    setvbuf(stdout, NULL, _IOLBF, 0);
#ifdef CODRECOMP_NATIVE_X87_REGION
    char native_path[4096];
    unsetenv("CODRECOMP_NATIVE_X87_REGION");
    int native_enabled=LAUNCH_DEFAULT_NATIVE_X87;
    int native_length=snprintf(native_path,sizeof native_path,"%s/native_x87",argv[2]);
    FILE *native_file=native_length>0 && (size_t)native_length<sizeof native_path ? fopen(native_path,"rb"):NULL;
    if(native_file) {
        char setting[2];size_t length=fread(setting,1,sizeof setting,native_file);
        if(!ferror(native_file)) native_enabled=launch_native_x87_setting(native_enabled,setting,length);
        fclose(native_file);
    }
    if(native_enabled) setenv("CODRECOMP_NATIVE_X87_REGION","1",1);
#endif
    /* One bounded private setting owns BOTH guest and host limits. Read once;
     * no saved cvars, simulation clocks or commercial resources are edited. */
    char limit_path[4096], limit_text[32];
    int selected_limit = LAUNCH_DEFAULT_FRAME_LIMIT, limit_override = LAUNCH_DEFAULT_FRAME_LIMIT != 60;
    unsetenv("CODRECOMP_FRAME_LIMIT");
    if(limit_override) setenv("CODRECOMP_FRAME_LIMIT","120",1);
    int limit_path_size = snprintf(limit_path, sizeof limit_path, "%s/frame_limit", argv[2]);
    FILE *limit_file = limit_path_size > 0 && (size_t)limit_path_size < sizeof limit_path
        ? fopen(limit_path, "rb") : NULL;
    if (limit_file) {
        limit_override = 1;
        size_t length = fread(limit_text, 1, sizeof limit_text, limit_file);
        selected_limit = ferror(limit_file) ? 60 : frame_limit_parse(limit_text, length);
        fclose(limit_file);
        setenv("CODRECOMP_FRAME_LIMIT", selected_limit == 120 ? "120"
            : selected_limit == 0 ? "0" : "60", 1);
    }
    char limit_value[4];
    snprintf(limit_value, sizeof limit_value, "%d", selected_limit);
    printf("codrecomp: frame limit guest=%s host=%s (restart to change; clocks unchanged)\n",
        limit_override ? limit_value : "launcher default",
        getenv("CODRECOMP_FRAME_LIMIT") ? getenv("CODRECOMP_FRAME_LIMIT") : "build default");
    /* Opt-in local diagnostics; absent in normal play to avoid log I/O. */
    char frame_stats[4096];
    snprintf(frame_stats, sizeof frame_stats, "%s/frame_stats", argv[2]);
    if (access(frame_stats, F_OK) == 0) setenv("CODRECOMP_FRAME_STATS", "1", 1);
    else unsetenv("CODRECOMP_FRAME_STATS");
    {   /* Test aid: profile/force_cheats lets cheat commands (give) work. */
        char force[4096];
        snprintf(force, sizeof force, "%s/force_cheats", argv[2]);
        if (access(force, F_OK) == 0) setenv("CODRECOMP_FORCE_CHEATS", "1", 1);
        else unsetenv("CODRECOMP_FORCE_CHEATS");
    }
    snprintf(frame_stats, sizeof frame_stats, "%s/bot", argv[2]);  /* runtime/play_bot.h */
    if (access(frame_stats, F_OK) == 0) setenv("CODRECOMP_BOT", frame_stats, 1);
    else unsetenv("CODRECOMP_BOT");
    snprintf(frame_stats, sizeof frame_stats, "%s/cpu_stats", argv[2]);
    if (access(frame_stats, F_OK) == 0) setenv("CODRECOMP_CPU_STATS", "1", 1);
    else unsetenv("CODRECOMP_CPU_STATS");
    snprintf(frame_stats, sizeof frame_stats, "%s/gl_stats", argv[2]);
    if (access(frame_stats, F_OK) == 0) setenv("CODRECOMP_GL_STATS", "1", 1);
    else unsetenv("CODRECOMP_GL_STATS");
    snprintf(frame_stats, sizeof frame_stats, "%s/audio_lock_stats", argv[2]);
    if (access(frame_stats, F_OK) == 0) setenv("CODRECOMP_AUDIO_LOCK_STATS", "1", 1);
    else unsetenv("CODRECOMP_AUDIO_LOCK_STATS");
    snprintf(frame_stats, sizeof frame_stats, "%s/gl_time", argv[2]);
    if (access(frame_stats, F_OK) == 0) setenv("CODRECOMP_GL_TIME", "1", 1);
    else unsetenv("CODRECOMP_GL_TIME");
    /* Experiments only: optional profile/gl_env with KEY=VALUE lines for gl4es
     * (e.g. LIBGL_BATCH=1). Absent in normal play; only LIBGL_* keys apply. */
    snprintf(frame_stats, sizeof frame_stats, "%s/gl_env", argv[2]);
    FILE *gl_env = fopen(frame_stats, "r");
    if (gl_env) {
        char line[256];
        while (fgets(line, sizeof line, gl_env)) {
            line[strcspn(line, "\r\n")] = 0;
            char *eq = strchr(line, '=');
            if (!eq || strncmp(line, "LIBGL_", 6)) continue;
            *eq = 0;
            setenv(line, eq + 1, 1);
            printf("codrecomp: gl_env %s=%s\n", line, eq + 1);
        }
        fclose(gl_env);
    }
    setenv("LIBGL_ES", "2", 1);
    setenv("LIBGL_GL", "21", 1);
    setenv("LIBGL_NOBANNER", "1", 1);
    /* Compiled-shader archive (profile/.gl4es.psa): GL4ES reuses the driver
     * binaries of fixed-function states seen before instead of compiling
     * GLSL mid-game. A gl_env LIBGL_NOPSA=1 turns it off for comparisons. */
    setenv("LIBGL_PSA_FOLDER", argv[2], 0);
    if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_EVENTS)) { fprintf(stderr, "SDL: %s\n", SDL_GetError()); return 2; }
    package_notice();
    SDL_DisplayMode dm = {0};
    SDL_GetCurrentDisplayMode(0, &dm);
    /* The activity is landscape; a device can initially report portrait mode. */
    int display_width = dm.w, display_height = dm.h;
    /* Java supplies the actual fixed-size EGL buffer, not the physical display.
     * Merely lowering engine cvars would otherwise render into a corner. */
    for (int i = 1; i + 2 < argc; i++) {
        if (strcmp(argv[i], "+set")) continue;
        int value = atoi(argv[i + 2]);
        if (value <= 0 || value > 16384) continue;
        if (!strcmp(argv[i + 1], "r_customwidth")) display_width = value;
        if (!strcmp(argv[i + 1], "r_customheight")) display_height = value;
    }
    if (display_width > 0 && display_height > display_width) {
        int swap = display_width; display_width = display_height; display_height = swap;
    }
    widescreen_config display = widescreen_for_display(display_width, display_height);
    /* 2D aspect correction (runtime/ui_aspect.h): menus, text and HUD in a
     * centred 4:3 area. ON by default; a profile/ui_aspect file starting
     * with '0' (launcher setting "Estirado") stretches menus and loading
     * screens; the gameplay HUD stays corrected either way. */
    char ui_aspect_path[4096], ui_aspect_text[2] = {0};
    int ui_aspect_on = 1;
    snprintf(ui_aspect_path, sizeof ui_aspect_path, "%s/ui_aspect", argv[2]);
    FILE *ui_aspect_file = fopen(ui_aspect_path, "rb");
    if (ui_aspect_file) {
        if (fread(ui_aspect_text, 1, 1, ui_aspect_file) == 1 && ui_aspect_text[0] == '0')
            ui_aspect_on = 2;
        fclose(ui_aspect_file);
    }
    guest_configure_ui_aspect(ui_aspect_on);
    printf("codrecomp: 2D aspect correction %s (%dx%d)\n",
        ui_aspect_on == 1 ? "on" : "HUD only, stretched menus (profile/ui_aspect)", display.width, display.height);
    char width[16], height[16], aspect[32], fov[32];
    snprintf(width, sizeof width, "%d", display.width);
    snprintf(height, sizeof height, "%d", display.height);
    snprintf(aspect, sizeof aspect, "%.8f", display.aspect);
    snprintf(fov, sizeof fov, "%.6f", display.fov);
    char *extra[] = {"+set", "r_mode", "-1", "+set", "r_customwidth", width,
                    "+set", "r_customheight", height, "+set", "r_customaspect", aspect,
                    "+set", "cg_fov", fov, "+set", "r_fullscreen", "0",
                    "+set", "com_maxfps", limit_value};
    const int extra_count = (int)(sizeof extra / sizeof *extra) - (limit_override ? 0 : 3);
    char **args = calloc((size_t)argc + extra_count + 1, sizeof *args);
    if (!args) return 3;
    memcpy(args, argv, (size_t)argc * sizeof *args);
    memcpy(args + argc, extra, (size_t)extra_count * sizeof *extra);
    fprintf(stdout, "codrecomp: widescreen %dx%d aspect=%s horizontal FOV=%s\n",
        display.width, display.height, aspect, fov);
    int result = engine_main(argc + extra_count, args);
    free(args);
    return result;
}
