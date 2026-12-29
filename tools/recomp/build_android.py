#!/usr/bin/env python3
"""Build a private ARM64 debug APK using the installed Android SDK/NDK.

No Gradle downloads, original files or generated C are bundled as APK assets.
Dependency sources and all build/signing artifacts stay in ignored directories.
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import struct
import sys
import zipfile

DEPENDENCIES = {
    "SDL": ("https://github.com/libsdl-org/SDL.git", "5d249570393f7a37e037abf22cd6012a4cc56a71"),
    "gl4es": ("https://github.com/ptitSeb/gl4es.git", "ec16bedd8819c475326f4f1a3063772c6d986e06"),
    "RetroTouch": ("https://github.com/Andiweli/RetroTouch.git", "cdc01db0a6d6f9acaef72d7c496f5929b1bc3b8b"),
}


def run(*args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


KEYSTORE_ENV = "CALLOFRECOMP_KEYSTORE"


def official_certificate(root):
    """SHA-256 of the signing certificate that the app itself accepts as official."""
    source = (root / "android/java/org/callofrecomp/Authenticity.java").read_text(encoding="utf-8")
    return re.search(r'CERTIFICATE = "([0-9a-f]{64})"', source).group(1)


def signer_digest(output):
    """SHA-256 of the certificate from `apksigner verify --print-certs` output."""
    return re.search(r"certificate SHA-256 digest: ([0-9a-f]{64})", output).group(1)


def default_keystore(root):
    """The signing key lives outside the repository and its regenerable folders.

    Every published APK must carry the same key: an APK signed with a new key
    cannot update an installed copy, so users would uninstall and lose saves.
    The original key was lost with ignored build folders on 2026-12-19.
    """
    configured = os.environ.get(KEYSTORE_ENV)
    if configured:
        return Path(configured)
    return root.parent / "callofrecomp-backup-key" / "callofrecomp-debug.keystore"


def ensure_keystore(key, root, *, create, keytool=None, env=None):
    """Return the existing key; only --new-keystore may create one, never silently."""
    key = Path(key).resolve()
    if key.is_relative_to(Path(root).resolve()):
        raise SystemExit(f"Keep the signing keystore outside the repository: {key}")
    if key.is_file():
        if create:
            raise SystemExit(f"--new-keystore refused: {key} already exists")
        return key
    if not create:
        raise SystemExit(
            f"Signing keystore not found: {key}\n"
            "Restore it from backup, set CALLOFRECOMP_KEYSTORE or pass --keystore. "
            "APKs signed with a new key cannot update installed copies; use "
            "--new-keystore only to start a new key deliberately.")
    key.parent.mkdir(parents=True, exist_ok=True)
    run(keytool, "-genkeypair", "-keystore", key, "-storepass", "android",
        "-keypass", "android", "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048",
        "-validity", "10000", "-dname", "CN=Android Debug,O=CallofRecomp,C=US", env=env)
    return key


def latest(parent):
    dirs = [d for d in parent.iterdir() if d.is_dir()]
    if not dirs:
        raise SystemExit(f"No installed versions under {parent}")
    return max(dirs, key=lambda p: tuple(int(n) for n in p.name.replace("android-", "").split(".") if n.isdigit()))


NATIVE_GL_BRIDGE_PATCH = Path(__file__).resolve().parent / "patches/gl4es-native-bridge.patch"
NATIVE_GL_BRIDGE_TARGET = "src/gl/texture_params.c"


def set_native_gl_bridge(checkout, wanted):
    """Apply (--native-gl) or revert the export-only GL4ES bridge patch.

    The patch only appends gl4es_cr_native_prepare to texture_params.c; normal
    builds revert it so their libGL.so stays byte-identical. A file that is
    neither upstream nor exactly patched stops the build.
    """
    patch = NATIVE_GL_BRIDGE_PATCH.read_bytes().replace(b"\r\n", b"\n")
    if b"\r\n" in (Path(checkout) / NATIVE_GL_BRIDGE_TARGET).read_bytes():
        patch = patch.replace(b"\n", b"\r\n")

    def git_apply(*extra):
        return subprocess.run(["git", "-C", str(checkout), "apply", *extra, "-"], input=patch,
                              capture_output=True).returncode == 0

    applied = git_apply("--reverse", "--check")
    if not applied and not git_apply("--check"):
        raise SystemExit(f"GL4ES {NATIVE_GL_BRIDGE_TARGET} is neither upstream nor patched by "
                         "gl4es-native-bridge; refusing to touch it")
    if wanted and not applied:
        if not git_apply():
            raise SystemExit("GL4ES native bridge: git apply failed")
        return "applied"
    if not wanted and applied:
        if not git_apply("--reverse"):
            raise SystemExit("GL4ES native bridge: git apply --reverse failed")
        return "reverted"
    return "already applied" if applied else "off"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=os.environ.get("ANDROID_SDK_ROOT", os.environ.get("ANDROID_HOME")))
    parser.add_argument("--ndk", type=Path)
    parser.add_argument("--java", type=Path, default=os.environ.get("JAVA_HOME"))
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--abi", choices=("arm64-v8a", "x86_64"), default="arm64-v8a")
    parser.add_argument("--recomp-opt", choices=("0", "1", "2"), default="2")
    parser.add_argument("--no-x87-double-slots", dest="x87_double_slots", action="store_false",
                        help="compile without CODRECOMP_X87_DOUBLE_SLOTS (recomp_out from regenerate.py "
                             "--no-default-args); the default matches regenerate.py's default translation")
    parser.add_argument("--cpu-profile", action="store_true",
                        help="compile optional sampled guest CPU diagnostics")
    parser.add_argument("--gl-profile", action="store_true",
                        help="compile optional guest OpenGL call counters")
    parser.add_argument("--gl-time-profile", action="store_true",
                        help="compile opt-in CPU timing for GL4ES/GLES entry points")
    parser.add_argument("--memcpy-stats", action="store_true",
                        help="compile opt-in memcpy/memmove accounting per call site (libmain wrappers) "
                             "and the GL4ES client-array copy estimate; logged with profile/frame_stats")
    parser.add_argument("--gl-state-filter", action="store_true",
                        help="opt-in: drop provably redundant guest GL state calls before GL4ES "
                             "(enable/bind/active-texture/depth/blend/cull); default OFF")
    parser.add_argument("--gl4es-fastpath", default="all", metavar="all|none|NAME[,NAME]",
                        help="pixel-identical GL4ES per-draw CPU patches (tools/recomp/patches/gl4es); "
                             "default all, 'none' reverts them in the dependency checkout")
    parser.add_argument("--native-gl", action="store_true",
                        help="opt-in native GLES3 draw path (runtime/native_gl.c) with GL4ES as fallback; "
                             "applies patches/gl4es-native-bridge.patch; enable on the phone with profile/native_gl")
    parser.add_argument("--gl-vk-state-capture", action="store_true",
                        help="compile opt-in GL->Vulkan typed state observer, NOT a Vulkan game backend; default OFF")
    parser.add_argument("--wsa-uncap-bench", action="store_true",
                        help="DIAGNOSTIC WSA x86_64 ONLY: bypass host 60 FPS cap; default OFF")
    parser.add_argument("--core-hot-o2", action="store_true",
                        help="ARM64 offline-profile-guided CoDSP p0/p1/p4 compilation "
                             "at strict-FP -O2; OFF by default")
    parser.add_argument("--core-hot-o2-parts", metavar="p0,p1,p4",
                        help="optional comma-separated subset of p0,p1,p4; "
                             "requires --core-hot-o2, never changes defaults")
    parser.add_argument("--cfg14-geom-region", action="store_true",
                        help="EXP: verified CoDSP 1.5 geometry block start-only native "
                             "CFG cache with original dispatcher fallback; OFF by default")
    parser.add_argument("--render-o2", action="store_true",
                        help="experiment: compile CoDSP renderer partitions p10 and p11 with -O2")
    parser.add_argument("--hot-x87-transform", action="store_true",
                        help="BLOCKED: legacy double transform fails original x87 precision")
    parser.add_argument("--fast-copy32", action="store_true",
                        help="experiment: accelerate CoDSP 1.5 32-byte copy loop; default OFF")
    parser.add_argument("--visibility-o2", action="store_true",
                        help="experiment: compile only CoDSP visibility p8 with -O2; default OFF")
    parser.add_argument("--x87-nan-bits", action="store_true",
                        help="experiment: binary80 NaN bit checks in CoDSP geometry/visibility p1/p8; default OFF")
    parser.add_argument("--x87-normal-f2d", action="store_true",
                        help="experiment: exact canonical x87 normal-to-double path in CoDSP p1/p8; default OFF")
    parser.add_argument("--dispatch-last-cache", action="store_true",
                        help="experiment: per-guest-run last-chunk dispatch hint; default OFF")
    parser.add_argument("--arm64-narrow-right-shift", action="store_true",
                        help="ARM64 experiment: specialize provably narrow logical right shifts; OFF")
    parser.add_argument("--arm64-narrow-sar", action="store_true",
                        help="ARM64 experiment: exact signed <=64-bit SAR; OFF by default")
    parser.add_argument("--arm64-x87-conv-fast", action="store_true",
                        help="ARM64 experiment: exact normal-value binary80<->binary64 d2f/f2d fast paths; OFF")
    parser.add_argument("--audio-mix-span", action="store_true",
                        help="experiment: bit-identical audio mixer span loop (host thread only); OFF by default")
    parser.add_argument("--arm64-dispatch-entry-cache", action="store_true",
                        help="ARM64 experiment: cache last chunk range and callback with layout invalidation; OFF")
    parser.add_argument("--x87-fcom-fastpath", action="store_true",
                        help="experiment: fuse verified CoDSP p1/p8 x87 compare/status/pop blocks; default OFF")
    parser.add_argument("--package-only", action="store_true")
    parser.add_argument("--uo", action=argparse.BooleanOptionalAction, default=None,
                        help="also build the United Offensive engine, libmainuo.so (default for arm64-v8a: needs the "
                             "output of regenerate.py --game uo in recomp_out too)")
    parser.add_argument("--app-id", default="",
                        help="application id of a separate test app (default: org.callofrecomp)")
    parser.add_argument("--keystore", type=Path,
                        help="signing keystore outside the repo (default: $CALLOFRECOMP_KEYSTORE or "
                             "../callofrecomp-backup-key/callofrecomp-debug.keystore)")
    parser.add_argument("--new-keystore", action="store_true",
                        help="deliberately create the keystore; APKs with a new key cannot update installs")
    parser.add_argument("--native-x87-region", type=Path, help="WSA experiment: verified original PE for private binary80 region")
    parser.add_argument("--wsa-cumulative", action="store_true",
                        help="WSA bundle: native x87, copy32, strict renderer/visibility O2, NaN/f2d/FCOM and dispatch cache; requires --native-x87-region PE")
    parser.add_argument("--local-guest-state", action="store_true", help="WSA experiment: link R/MEM/U/PC locally without changing generated instructions")
    parser.add_argument("--arm64-local-guest-state", action="store_true",
                        help="ARM64 experiment: local R/MEM/U/PC ELF binding, same WSA 4-symbol map; OFF by default")
    parser.add_argument("--arm64-safe-icf", action="store_true",
                        help="ARM64 experiment: safe linker folding of address-insignificant identical code; OFF")
    parser.add_argument("--arm64-bind-local", action="store_true",
                        help="ARM64 experiment: -fno-plt + -Bsymbolic-functions for libmain (no PLT for internal calls); OFF")
    parser.add_argument("--arm64-code-layout", action="store_true",
                        help="ARM64 experiment: -ffunction-sections + -mtune=cortex-a55 (MT6768 big.LITTLE), no ISA/FP change; OFF")
    parser.add_argument("--arm64-symbol-order", type=Path, metavar="FILE",
                        help="ARM64 experiment: lld --symbol-ordering-file with hot symbols first; requires --arm64-code-layout")
    parser.add_argument("--arm64-icf-metadata", action="store_true",
                        help="ARM64 ICF A/B reference: emit address-significance metadata without enabling folding; OFF")
    parser.add_argument("--wsa-release", action="store_true", help="WSA cumulative + local-state release; default native x87 on and frame limit 120")
    args = parser.parse_args()
    if args.arm64_narrow_right_shift and args.abi != 'arm64-v8a':
        parser.error('--arm64-narrow-right-shift requires arm64-v8a')
    if args.arm64_x87_conv_fast and args.abi != 'arm64-v8a':
        parser.error('--arm64-x87-conv-fast requires arm64-v8a')
    if args.arm64_narrow_sar and args.abi != 'arm64-v8a':
        parser.error('--arm64-narrow-sar requires arm64-v8a')
    if args.arm64_dispatch_entry_cache and args.abi != 'arm64-v8a':
        parser.error('--arm64-dispatch-entry-cache requires arm64-v8a')
    if args.arm64_dispatch_entry_cache and args.dispatch_last_cache:
        parser.error('choose one dispatch cache: entry or last hint')
    if args.arm64_safe_icf and args.abi != 'arm64-v8a':
        parser.error('--arm64-safe-icf requires arm64-v8a')
    if args.arm64_bind_local and args.abi != 'arm64-v8a':
        parser.error('--arm64-bind-local requires arm64-v8a')
    if args.arm64_code_layout and args.abi != 'arm64-v8a':
        parser.error('--arm64-code-layout requires arm64-v8a')
    if args.arm64_symbol_order and not args.arm64_code_layout:
        parser.error('--arm64-symbol-order requires --arm64-code-layout')
    if args.arm64_symbol_order and not args.arm64_symbol_order.is_file():
        parser.error('--arm64-symbol-order file not found')
    if args.arm64_icf_metadata and args.abi != 'arm64-v8a':
        parser.error('--arm64-icf-metadata requires arm64-v8a')
    if args.wsa_release:
        if args.abi!='x86_64' or not args.native_x87_region:
            parser.error('--wsa-release requires --abi x86_64 --native-x87-region PE')
        args.wsa_cumulative=args.local_guest_state=True
    if args.local_guest_state and args.abi != 'x86_64':
        parser.error('--local-guest-state requires --abi x86_64')
    if args.arm64_local_guest_state and args.abi != "arm64-v8a":
        parser.error("--arm64-local-guest-state requires --abi arm64-v8a")
    if args.wsa_cumulative:
        if args.abi != "x86_64" or not args.native_x87_region:
            parser.error("--wsa-cumulative requires --abi x86_64 --native-x87-region PE")
        args.fast_copy32=args.visibility_o2=args.render_o2=True
        args.x87_nan_bits=args.x87_normal_f2d=args.x87_fcom_fastpath=True
        args.dispatch_last_cache=True
    if args.native_x87_region and args.abi != "x86_64":
        parser.error("--native-x87-region requires x86_64")
    if args.hot_x87_transform:
        parser.error("ORIGINAL_X87_PRECISION_UNSAFE: legacy transform loses binary80 "
                     "cancellation results; independent original-x86 outputs differ. "
                     "Do not enable until full precision/state/fault equivalence is proven.")
    if args.core_hot_o2_parts is not None:
        if not args.core_hot_o2:
            parser.error("--core-hot-o2-parts requires --core-hot-o2")
        requested = args.core_hot_o2_parts.split(",")
        allowed = ("p0", "p1", "p4")
        if (not requested or len(requested) > len(allowed)
                or any(part not in allowed for part in requested)
                or len(set(requested)) != len(requested)):
            parser.error("--core-hot-o2-parts requires distinct p0,p1,p4 "
                         "partition IDs without whitespace")
        args.core_hot_o2_parts = ",".join(
            part for part in allowed if part in requested)
    if args.core_hot_o2 and args.abi != "arm64-v8a":
        parser.error("--core-hot-o2 is ARM64-only")
    if args.cfg14_geom_region and args.abi != "arm64-v8a":
        parser.error("--cfg14-geom-region is ARM64-only")
    if args.cfg14_geom_region and args.recomp_opt != "1":
        parser.error("--cfg14-geom-region requires --recomp-opt 1")
    if args.cfg14_geom_region:
        # Phase14D original x86 fault audit: 15 of 18 sampled mid-block
        # page faults left cached R fields/PC inconsistent. Do not package
        # even an experimental APK until exception-safe deoptimization is
        # implemented and the independent original-x86 gate passes.
        parser.error("--cfg14-geom-region BLOCKED: original x86 page-fault "
                     "audit found stale architectural R/PC (15/18 faults); "
                     "requires exception-safe fallback before APK testing")
    if args.core_hot_o2 and args.recomp_opt != "1":
        parser.error("--core-hot-o2 requires --recomp-opt 1")
    if args.native_x87_region and args.x87_double_slots:
        parser.error("--native-x87-region (WSA) keeps binary80 slots: regenerate with --no-default-args "
                     "and build with --no-x87-double-slots")
    if args.wsa_uncap_bench and args.abi != "x86_64":
        parser.error("--wsa-uncap-bench is for --abi x86_64 WSA only")
    if args.uo is None:
        args.uo = args.abi == "arm64-v8a"
    if not args.sdk or not args.java:
        parser.error("Set ANDROID_HOME and JAVA_HOME, or pass --sdk and --java")
    root = Path(__file__).resolve().parents[2]
    if not args.new_keystore:
        # Fail before a long native build, not at signing time.
        ensure_keystore(args.keystore or default_keystore(root), root, create=False)
    sdk, java = args.sdk.resolve(), args.java.resolve()
    ndk = args.ndk.resolve() if args.ndk else latest(sdk / "ndk")
    build_tools = latest(sdk / "build-tools")
    # Target 35 explicitly: the launcher has no dependency on preview APIs.
    android_jar = sdk / "platforms/android-35/android.jar"
    if not android_jar.is_file():
        parser.error("Install the Android 35 SDK platform")
    deps, native, package = root / "build-android-deps", root / "build-android-native", root / "build-android-package"
    if args.abi != "arm64-v8a":
        native = root / ("build-android-native-" + args.abi)
        package = root / ("build-android-package-" + args.abi)
    package.mkdir(exist_ok=True)
    exe = ".exe" if os.name == "nt" else ""
    batch = ".bat" if os.name == "nt" else ""
    if not args.package_only:
        if args.fast_copy32:
            # Recompilation output is private/ignored; fail closed if exact
            # original CoDSP 1.5 generated labels are missing.
            run(sys.executable, root / 'tools/recomp/patch_codsp_copy32.py',
                root / 'recomp_out/codsp_recomp_p1.c')
        if args.x87_nan_bits:
            run(sys.executable, root / 'tools/recomp/patch_codsp_x87_nan.py',
                root / 'recomp_out/codsp_recomp_p1.c',
                root / 'recomp_out/codsp_recomp_p8.c')
        if args.x87_fcom_fastpath:
            run(sys.executable, root / 'tools/recomp/patch_codsp_fcom.py',
                root / 'recomp_out/codsp_recomp_p1.c',
                root / 'recomp_out/codsp_recomp_p8.c')
        for name, (url, revision) in DEPENDENCIES.items():
            path = deps / name
            if not path.exists():
                path.mkdir(parents=True)
                run("git", "init", path)
                run("git", "-C", path, "fetch", "--depth", "1", url, revision)
                run("git", "-C", path, "checkout", "--detach", "FETCH_HEAD")
            actual = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
            if actual != revision:
                raise SystemExit(f"{name}: expected {revision}, found {actual}; use a clean dependency directory")
        run(sys.executable, root / 'tools/recomp/patch_gl4es.py', deps / 'gl4es',
            '--fastpath', args.gl4es_fastpath)
        print(f"GL4ES native bridge: {set_native_gl_bridge(deps / 'gl4es', args.native_gl)}")
        if args.native_x87_region:
            run(sys.executable, root / 'tools/recomp/native_x87_region.py', '--pe', args.native_x87_region,
                '--out', root / 'recomp_out/codsp_native_x87_region.c')
        run("cmake", "-S", root / "android", "-B", native, "-G", "Ninja",
            f"-DCMAKE_TOOLCHAIN_FILE={(ndk / 'build/cmake/android.toolchain.cmake').as_posix()}",
            f"-DANDROID_ABI={args.abi}", "-DANDROID_PLATFORM=android-26", "-DCMAKE_BUILD_TYPE=Release",
            f"-DRECOMP_OPTIMIZATION={args.recomp_opt}",
            f"-DCODRECOMP_UO={'ON' if args.uo else 'OFF'}",
            f"-DCODRECOMP_CPU_PROFILING={'ON' if args.cpu_profile else 'OFF'}",
            f"-DCODRECOMP_GL_PROFILING={'ON' if args.gl_profile else 'OFF'}",
            f"-DCODRECOMP_GL_TIMING={'ON' if args.gl_time_profile else 'OFF'}",
            f"-DCODRECOMP_MEMCPY_STATS={'ON' if args.memcpy_stats else 'OFF'}",
            f"-DCODRECOMP_GL_VK_STATE_CAPTURE={'ON' if args.gl_vk_state_capture else 'OFF'}",
            f"-DCODRECOMP_GL_STATE_FILTER={'ON' if args.gl_state_filter else 'OFF'}",
            f"-DCODRECOMP_NATIVE_GL={'ON' if args.native_gl else 'OFF'}",
            f"-DCODRECOMP_WSA_UNCAP_BENCH={'ON' if args.wsa_uncap_bench else 'OFF'}",
            f"-DCODRECOMP_CORE_HOT_O2={'ON' if args.core_hot_o2 else 'OFF'}",
            f"-DCODRECOMP_CORE_HOT_O2_PARTS={args.core_hot_o2_parts or 'p0,p1,p4'}",
            f"-DCODRECOMP_CFG14_GEOM_REGION={'ON' if args.cfg14_geom_region else 'OFF'}",
            f"-DCODRECOMP_RENDER_O2={'ON' if args.render_o2 else 'OFF'}",
            f"-DCODRECOMP_X87_DOUBLE_SLOTS={'ON' if args.x87_double_slots else 'OFF'}",
            f"-DCODRECOMP_HOT_X87_FASTPATH={'ON' if args.hot_x87_transform else 'OFF'}",
            f"-DCODRECOMP_NATIVE_X87_REGION={'ON' if args.native_x87_region else 'OFF'}",
            f"-DCODRECOMP_LOCAL_GUEST_STATE={'ON' if args.local_guest_state else 'OFF'}",
            f"-DCODRECOMP_ARM64_LOCAL_GUEST_STATE={'ON' if args.arm64_local_guest_state else 'OFF'}",
            f"-DCODRECOMP_WSA_RELEASE_DEFAULTS={'ON' if args.wsa_release else 'OFF'}",
            f"-DCODRECOMP_CODSP_COPY32_FASTPATH={'ON' if args.fast_copy32 else 'OFF'}",
            f"-DCODRECOMP_VISIBILITY_O2={'ON' if args.visibility_o2 else 'OFF'}",
            f"-DCODRECOMP_X87_NAN_BITS={'ON' if args.x87_nan_bits else 'OFF'}",
            f"-DCODRECOMP_X87_NORMAL_F2D={'ON' if args.x87_normal_f2d else 'OFF'}",
            f"-DCODRECOMP_DISPATCH_LAST_CACHE={'ON' if args.dispatch_last_cache else 'OFF'}",
            f"-DCODRECOMP_DISPATCH_ENTRY_CACHE={'ON' if args.arm64_dispatch_entry_cache else 'OFF'}",
            f"-DCODRECOMP_AUDIO_MIX_SPAN={'ON' if args.audio_mix_span else 'OFF'}",
            f"-DCODRECOMP_ARM64_NARROW_RIGHT_SHIFT={'ON' if args.arm64_narrow_right_shift else 'OFF'}",
             f"-DCODRECOMP_ARM64_NARROW_SAR={'ON' if args.arm64_narrow_sar else 'OFF'}",
            f"-DCODRECOMP_ARM64_BIND_LOCAL={'ON' if args.arm64_bind_local else 'OFF'}",
             f"-DCODRECOMP_ARM64_X87_CONV_FAST={'ON' if args.arm64_x87_conv_fast else 'OFF'}",
            f"-DCODRECOMP_ARM64_SAFE_ICF={'ON' if args.arm64_safe_icf else 'OFF'}",
            f"-DCODRECOMP_ARM64_CODE_LAYOUT={'ON' if args.arm64_code_layout else 'OFF'}",
            f"-DCODRECOMP_ARM64_SYMBOL_ORDER={args.arm64_symbol_order.resolve().as_posix() if args.arm64_symbol_order else ''}",
            f"-DCODRECOMP_ARM64_ICF_METADATA={'ON' if args.arm64_icf_metadata else 'OFF'}",
            f"-DCODRECOMP_X87_FCOM_FASTPATH={'ON' if args.x87_fcom_fastpath else 'OFF'}",
            f"-DSDL2_SOURCE_DIR={(deps / 'SDL').as_posix()}", f"-DGL4ES_SOURCE_DIR={(deps / 'gl4es').as_posix()}")
        run("cmake", "--build", native, "--parallel", args.jobs)
    classes, dex = package / "classes", package / "dex"
    # Remove only this builder's disposable outputs, never imported game data.
    for path in (classes, dex):
        if path.exists():
            shutil.rmtree(path)
        path.mkdir()
    sources = sorted((deps / "SDL/android-project/app/src/main/java").rglob("*.java"))
    # The keyboard is only used to type console commands: no autocorrection.
    activity = next(p for p in sources if p.name == "SDLActivity.java")
    text, plain = activity.read_text(encoding="utf-8"), "outAttrs.inputType = InputType.TYPE_CLASS_TEXT |"
    if text.count(plain) != 1:
        raise RuntimeError("Unexpected SDLActivity source: the keyboard patch does not apply")
    patched_activity = package / "sdl-patch/org/libsdl/app/SDLActivity.java"
    patched_activity.parent.mkdir(parents=True, exist_ok=True)
    patched_activity.write_text(text.replace(plain, plain + " InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD |"
                                             " InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS |"), encoding="utf-8")
    sources[sources.index(activity)] = patched_activity
    sources += sorted((root / "android/java").rglob("*.java"))
    # The pinned AAR has no resources/dependencies; keep its binary API boundary.
    retro_jar = package / "retrotouch.jar"
    with zipfile.ZipFile(deps / "RetroTouch/source/RetroTouch-1.0.0-beta.4.aar") as aar:
        retro_jar.write_bytes(aar.read("classes.jar"))
    response = package / "javac.args"
    response.write_text("\n".join('"' + str(p).replace("\\", "/") + '"' for p in sources), encoding="utf-8")
    env = dict(os.environ, JAVA_HOME=str(java))
    env["PATH"] = str(java / "bin") + os.pathsep + env.get("PATH", "")
    # FIRE knob, round touch areas, 32 buttons: exact patches (tools/recomp/patch_retrotouch.py).
    sys.path.insert(0, str(root / "tools/recomp"))
    import patch_retrotouch
    retro_src, retro_classes = package / "retrotouch-patch", package / "retrotouch-classes"
    for path in (retro_src, retro_classes):
        if path.exists():
            shutil.rmtree(path)
    retro_package = retro_src / "com/ast/retrotouch"
    retro_package.mkdir(parents=True)
    patched = []
    for name, text in patch_retrotouch.patched_sources(deps).items():
        patched.append(retro_package / f"{name}.java")
        patched[-1].write_text(text, encoding="utf-8")
    retro_classes.mkdir()
    run(java / f"bin/javac{exe}", "-encoding", "UTF-8", "-source", "8", "-target", "8",
        "-classpath", str(android_jar) + os.pathsep + str(retro_jar), "-d", retro_classes, *patched, env=env)
    patch_retrotouch.replace_classes(retro_jar, retro_classes)
    run(java / f"bin/javac{exe}", "-encoding", "UTF-8", "-source", "8", "-target", "8",
        "-classpath", str(android_jar) + os.pathsep + str(retro_jar), "-d", classes, "@" + str(response), env=env)
    class_jar = package / "classes.jar"
    with zipfile.ZipFile(class_jar, "w") as jar:
        for path in classes.rglob("*.class"):
            jar.write(path, path.relative_to(classes).as_posix())
    run(build_tools / f"d8{batch}", "--min-api", "26", "--lib", android_jar, "--output", dex, class_jar, retro_jar, env=env)
    unsigned, aligned = package / "unsigned.apk", package / "aligned.apk"
    # Original launcher icon (android/res); no commercial artwork is packaged.
    compiled_res = package / "res.zip"
    run(build_tools / f"aapt2{exe}", "compile", "--dir", root / "android/res", "-o", compiled_res)
    run(build_tools / f"aapt2{exe}", "link", "-I", android_jar, "--manifest", root / "android/AndroidManifest.xml",
        *(["--rename-manifest-package", args.app_id] if args.app_id else []),
        "-R", compiled_res, "--auto-add-overlay", "-o", unsigned)
    with zipfile.ZipFile(unsigned, "a") as apk:
        apk.write(dex / "classes.dex", "classes.dex", compress_type=zipfile.ZIP_DEFLATED)
        apk.write(deps / "SDL/LICENSE.txt", "assets/licenses/SDL2.txt", compress_type=zipfile.ZIP_DEFLATED)
        apk.write(deps / "gl4es/LICENSE", "assets/licenses/GL4ES.txt", compress_type=zipfile.ZIP_DEFLATED)
        apk.write(deps / "RetroTouch/LICENSE", "assets/licenses/RetroTouch.txt", compress_type=zipfile.ZIP_DEFLATED)
        third_party = Path(__file__).resolve().parent / "third_party"
        apk.write(third_party / "minimp3/LICENSE", "assets/licenses/minimp3.txt", compress_type=zipfile.ZIP_DEFLATED)
        apk.write(third_party / "bink/COPYING.LGPLv2.1", "assets/licenses/FFmpeg-Bink.txt", compress_type=zipfile.ZIP_DEFLATED)
        ndk_host = "windows-x86_64" if os.name == "nt" else ("darwin-x86_64" if os.sys.platform == "darwin" else "linux-x86_64")
        strip = ndk / f"toolchains/llvm/prebuilt/{ndk_host}/bin/llvm-strip{exe}"
        stripped = package / "native"
        stripped.mkdir(exist_ok=True)
        for name in ("SDL2", "GL", "shaders", "main", *(["mainuo"] if args.uo else [])):
            library = stripped / f"lib{name}.so"
            shutil.copy2(native / f"lib/lib{name}.so", library)
            run(strip, "--strip-unneeded", library)
            with library.open("rb") as stream:
                header = stream.read(64)
                machine = 183 if args.abi == "arm64-v8a" else 62
                if header[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", header, 18)[0] != machine:
                    raise SystemExit(f"Not a {args.abi} ELF: {library}")
                offset = struct.unpack_from("<Q", header, 32)[0]
                size, count = struct.unpack_from("<HH", header, 54)
                for i in range(count):
                    stream.seek(offset + i * size); entry = stream.read(size)
                    if struct.unpack_from("<I", entry)[0] == 1 and struct.unpack_from("<Q", entry, 48)[0] < 16384:
                        raise SystemExit(f"ELF LOAD segment lacks 16-KiB alignment: {library}")
            apk.write(library, f"lib/{args.abi}/lib{name}.so", compress_type=zipfile.ZIP_STORED)
    run(build_tools / f"zipalign{exe}", "-f", "-P", "16", "4", unsigned, aligned)
    key = ensure_keystore(args.keystore or default_keystore(root), root,
                          create=args.new_keystore, keytool=java / f"bin/keytool{exe}", env=env)
    label = "arm64" if args.abi == "arm64-v8a" else args.abi
    output = root / f"recomp_out/callofrecomp-{label}-debug.apk"
    run(build_tools / f"apksigner{batch}", "sign", "--ks", key, "--ks-pass", "pass:android",
        "--key-pass", "pass:android", "--out", output, aligned, env=env)
    run(build_tools / f"apksigner{batch}", "verify", "--verbose", output, env=env)
    certs = subprocess.run([str(build_tools / f"apksigner{batch}"), "verify", "--print-certs", str(output)],
                           check=True, capture_output=True, text=True, env=env).stdout
    if signer_digest(certs) != official_certificate(root):
        print("WARNING: signed with another key: the app will say on every start that this copy was altered. "
              "For your own build, put its certificate digest in Authenticity.java.")
    run(build_tools / f"zipalign{exe}", "-c", "-P", "16", "4", output)
    print(output)


if __name__ == "__main__":
    main()
