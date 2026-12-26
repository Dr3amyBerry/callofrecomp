// Runs the recompiled single-player engine from its original entry point:
// CoD 1.5 (CoDSP.exe) or, with CODRECOMP_GAME_UO, United Offensive 1.51
// (CoDUOSP.exe). The three module DLLs are offered to the engine's LoadLibraryA as
// recompiled modules; Win32 services come from the runtime shims.
#include <stdio.h>
#include <stdlib.h>
#include <SDL.h>

#include "gl_thunks.h"
#include "audio.h"
#include "widescreen.h"

#ifdef CODRECOMP_GAME_UO
extern const recomp_module recomp_module_coduosp, recomp_module_uo_uix86, recomp_module_uo_cgamex86, recomp_module_uo_gamex86;
#define GAME_EXE "CoDUOSP.exe"
#define GAME_ENGINE recomp_module_coduosp
#define GAME_UI recomp_module_uo_uix86
#define GAME_CGAME recomp_module_uo_cgamex86
#define GAME_GAME recomp_module_uo_gamex86
#define GAME_DLL_PREFIX "uo_"
#define GAME_UI_CURSOR 0x401E6D90u
#else
extern const recomp_module recomp_module_codsp, recomp_module_uix86, recomp_module_cgamex86, recomp_module_gamex86;
#define GAME_EXE "CoDSP.exe"
#define GAME_ENGINE recomp_module_codsp
#define GAME_UI recomp_module_uix86
#define GAME_CGAME recomp_module_cgamex86
#define GAME_GAME recomp_module_gamex86
#define GAME_DLL_PREFIX ""
#define GAME_UI_CURSOR 0x401C0470u
#endif

static int menu_pointer(int x, int y, int *dx, int *dy) {
    if (!module_loaded_at(GAME_UI.image_base)) return 0;
    // UI_MOUSE_EVENT (vmMain command 4): two cursor integers, clamped to 640x480
    // by the original 0x4000C660 (UO: 0x4000CA60).
    // Read the current UI position so warping, resize and physical mouse input
    // cannot leave a stale touch origin or apply gameplay mouse sensitivity.
    // X follows the 2D aspect correction (ui_aspect.h): menus are drawn in
    // a centred 4:3 area on wide buffers, so a touch maps into that area.
    *dx = guest_ui_aspect_virtual_x(x) - (int)mem32(GAME_UI_CURSOR);
    *dy = y * 480 / 65535 - (int)mem32(GAME_UI_CURSOR + 4);
    // Deliver through IN_MouseMove / VM_Call, which owns the syscall VM context.
    // Calling vmMain directly here would bypass that context during hover.
    return 1;
}

#ifdef CODRECOMP_GAME_UO
// Imports of the UO binaries that CoD 1.5 does not have.
#define K(name) static uint32_t k_##name(uint32_t esp)
#define A(i) ARG(esp, i)
K(InterlockedExchange) {
    const uint32_t old = mem32(A(0)), value = A(1);
    memcpy(G(A(0)), &value, 4);
    return old;
}
// The MSVC 7.1 CRT needs kernel32's handle (__mtinit); it falls back from Fls*
// to Tls* when they do not resolve.
K(GetModuleHandleA) {
    if (!A(0)) return guest_main_base;
    const recomp_module *m = module_by_name((const char *)G(A(0)));
    return m ? m->image_base : host_dll_handle((const char *)G(A(0)));
}
K(One) { (void)esp; return 1; }
// No Bink player yet: with no handle the engine skips the video.
K(BinkOpen) { printf("bink: skipped %s\n", (const char *)G(A(0))); return 0; }
K(BinkZero) { (void)esp; return 0; }
static const thunk_def uo_thunks[] = {
    {"KERNEL32.dll", "InterlockedExchange", k_InterlockedExchange, 8},
    {"KERNEL32.dll", "GetModuleHandleA", k_GetModuleHandleA, 4},
    {"USER32.dll", "EnumThreadWindows", k_One, 12},
    {"binkw32.dll", "_BinkOpen@8", k_BinkOpen, 8},
    {"binkw32.dll", "_BinkClose@4", k_BinkZero, 4},
    {"binkw32.dll", "_BinkCopyToBuffer@28", k_BinkZero, 28},
    {"binkw32.dll", "_BinkDoFrame@4", k_BinkZero, 4},
    {"binkw32.dll", "_BinkNextFrame@4", k_BinkZero, 4},
    {"binkw32.dll", "_BinkOpenMiles@4", k_BinkZero, 4},
    {"binkw32.dll", "_BinkSetSoundOnOff@8", k_BinkZero, 8},
    {"binkw32.dll", "_BinkSetSoundSystem@8", k_One, 8},
    {0, 0, 0, 0}};
#undef A
#undef K
#endif

static char *join(const char *dir, const char *file) {
    size_t n = strlen(dir) + strlen(file) + 2;
    char *p = malloc(n);
    snprintf(p, n, "%s/%s", dir, file);
    return p;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s <original install dir> [home dir] [+engine args...]\n", argv[0]);
        return 1;
    }
    files_game_dir = argv[1];
    files_home_dir = argc > 2 && argv[2][0] != '+' ? argv[2] : "codrecomp_home";
    static char cmd[4096] = GAME_EXE;
#ifndef __ANDROID__
    /* Defaults precede explicit user arguments, which may override them. */
    SDL_DisplayMode mode = {0};
    if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_EVENTS) != 0) {
        fprintf(stderr, "SDL display: %s\n", SDL_GetError()); return 2;
    }
    SDL_GetCurrentDisplayMode(0, &mode);
    widescreen_config display = widescreen_for_display(mode.w, mode.h);
    snprintf(cmd, sizeof cmd, GAME_EXE " +set r_mode -1 +set r_customwidth %d"
        " +set r_customheight %d +set r_customaspect %.8f +set cg_fov %.6f",
        display.width, display.height, display.aspect, display.fov);
#endif
    for (int i = 2; i < argc; i++)
        if (argv[i][0] == '+' || argv[i][0] == '-' || i > 2) {
            strncat(cmd, " ", sizeof cmd - strlen(cmd) - 1);
            strncat(cmd, argv[i], sizeof cmd - strlen(cmd) - 1);
        }
    guest_command_line = cmd;
    shim_realtime = 1;

    guest_init();
#ifdef CODRECOMP_GAME_UO
    shims_register(uo_thunks);  // first: its GetModuleHandleA replaces kernel32's
#endif
    shims_register(files_thunks);
    shims_register(kernel32_thunks);
    shims_register(misc_thunks);
    shims_register(window_thunks);
    window_menu_pointer = menu_pointer;
    shims_register(gl_thunks);
    shims_register(audio_thunks);
    host_dll_register("opengl32.dll");
#ifdef CODRECOMP_GAME_UO
    host_dll_register("kernel32.dll");
#endif
    module_register_available(&GAME_UI, join(argv[1], GAME_DLL_PREFIX "uix86.dll"));
    module_register_available(&GAME_CGAME, join(argv[1], GAME_DLL_PREFIX "cgamex86.dll"));
    module_register_available(&GAME_GAME, join(argv[1], GAME_DLL_PREFIX "gamex86.dll"));
    if (!module_load(&GAME_ENGINE, join(argv[1], GAME_EXE))) { perror(GAME_EXE); return 2; }
    guest_main_base = GAME_ENGINE.image_base;

    printf("codrecomp: starting " GAME_EXE " entry %08x\n", GAME_ENGINE.entry_point);
    fflush(stdout);
    guest_call(GAME_ENGINE.entry_point, 0, NULL);
    printf("codrecomp: engine entry returned\n");
    return 0;
}
