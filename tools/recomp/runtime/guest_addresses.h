/* Original addresses the runtime reads, per game. One native library is built
 * for each game: CODRECOMP_GAME_UO selects United Offensive 1.51, the default
 * is CoD 1.5. The UO values are the operands at the same place of the twin
 * functions (tools/recomp/match_functions.py); see
 * analysis/united_offensive_findings.md. */
#ifndef CODRECOMP_GUEST_ADDRESSES_H
#define CODRECOMP_GUEST_ADDRESSES_H
#ifdef CODRECOMP_GAME_UO
#define GAME_VID_WIDTH 0x047be104u        /* glConfig.vidWidth (int) */
#define GAME_VID_HEIGHT 0x047be108u       /* glConfig.vidHeight (int) */
#define GAME_KEY_CATCHERS 0x04842104u     /* cls.keyCatchers (Key_GetCatcher) */
#define GAME_CLIENT_STATE 0x04842100u     /* cls.state; 3 = full-screen video */
#define GAME_CVAR_RUN 0x048cd5ccu        /* cvar_t *cl_run; 0 = aiming down the sights */
#define GAME_VIEW_ANGLES 0x0483736cu      /* cl.viewangles: pitch, yaw (float, degrees) */
#define GAME_VIEW_ZOOM 0x0483734cu        /* look scale while zoomed (float) */
#define GAME_VIEW_MAX_SPEED 0x04837350u   /* pitch, yaw: degrees/s allowed (float), 0 = free */
#define GAME_PLAYER_FLAGS 0x0482e0a0u     /* 0x4000: the game holds the view */
#define GAME_PLAYER_MOUNTED 0x0482e108u   /* entity flags, with the bits of a mounted gun */
#define GAME_PLAYER_TIME 0x0482e094u /* player state (snapshot): its clock */
#define GAME_PLAYER_ORIGIN 0x0482e0a8u
#define GAME_PLAYER_DELTA_ANGLES 0x0482e0e0u
#define GAME_MOUNTED_BITS 0x6000u
#define GAME_REFDEF_FOV_X 0x30275ec0u     /* cg.refdef.fov_x, fov_y (float, degrees; cgame) */
#define GAME_CG_WEAPON 0x30275df0u        /* weapon definition in use (pointer; cgame) */
#define GAME_RETICLE_SIDE 0x2c0u          /* its float: crosshair bar shift, in bar sizes */
#define GAME_GLYPH_LO 0x004d8da0u         /* per-glyph emitter called by text */
#define GAME_GLYPH_HI 0x004d8ef0u
#define GAME_CHEATS_INTEGER 0x202c096cu   /* g_cheats.integer (uo_gamex86) */
#define GAME_SMC_BASE_PTR 0x047bcbc0u     /* static model cache: runtime/smc_vbo.c */
#define GAME_SMC_KIND 0x047bcbbcu
#define GAME_SMC_TABLE 0x026e1940u
#define GAME_SMC_CALLER_RET 0x004ffa52u
#define GAME_CM 0x04823de0u               /* clipMap_t cm: runtime/trace_cache.c */
#define GAME_CM_NOCURVES 0x04823ddcu      /* cvar_t *cm_noCurves */
#define GAME_TRACE_MASK 20                /* CM_BoxTrace: stack offset of the contents mask */
#define GAME_CG_SOLID_COUNT 0x300e3144u   /* solid objects of the snapshot (cgame) */
#define GAME_CG_SOLIDS 0x300e3148u
#define GAME_CG_CLIP 0x30026080u          /* CG_ClipMoveToEntities */
#define GAME_CENT_ORIGIN 0x160u           /* centity_t.lerpOrigin */
#define GAME_DRAW_SHADER 0x04699830u      /* shader being drawn; its map vertices: runtime/smc_vbo.c */
#else
#define GAME_VID_WIDTH 0x015347c4u
#define GAME_VID_HEIGHT 0x015347c8u
#define GAME_KEY_CATCHERS 0x01439264u
#define GAME_CVAR_RUN 0x01423c70u
#define GAME_VIEW_ANGLES 0x0142f304u
#define GAME_VIEW_ZOOM 0x0142f2e4u
#define GAME_VIEW_MAX_SPEED 0x0142f2e8u
#define GAME_PLAYER_FLAGS 0x01426e80u
#define GAME_PLAYER_MOUNTED 0x01426ee4u
#define GAME_PLAYER_TIME 0x01426e74u
#define GAME_PLAYER_ORIGIN 0x01426e88u
#define GAME_PLAYER_DELTA_ANGLES 0x01426ec0u
#define GAME_MOUNTED_BITS 0xc000u
#define GAME_REFDEF_FOV_X 0x30125734u
#define GAME_CG_WEAPON 0x30125668u
#define GAME_RETICLE_SIDE 0x264u
#define GAME_GLYPH_LO 0x004cdc10u
#define GAME_GLYPH_HI 0x004cdcc0u
#define GAME_CHEATS_INTEGER 0x2029762cu
#define GAME_SMC_BASE_PTR 0x0154955cu
#define GAME_SMC_KIND 0x01549558u
#define GAME_SMC_TABLE 0x011bec28u
#define GAME_SMC_CALLER_RET 0x004fa872u
#define GAME_CM 0x014bd660u
#define GAME_CM_NOCURVES 0x014bd64cu
#define GAME_TRACE_MASK 24
#define GAME_CG_SOLID_COUNT 0x30074814u
#define GAME_CG_SOLIDS 0x30074818u
#define GAME_CG_CLIP 0x3001e960u
#define GAME_CENT_ORIGIN 0x150u
#define GAME_DRAW_SHADER 0x017f0c70u
#endif
#endif
