package org.callofrecomp;

import android.os.Bundle;
import android.content.Context;
import android.graphics.Rect;
import android.view.ViewGroup;
import android.view.View;
import android.os.Handler;
import android.os.Looper;
import android.graphics.Color;
import android.view.Gravity;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import org.libsdl.app.SDLActivity;
import org.libsdl.app.SDLSurface;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

public final class GameActivity extends SDLActivity {
    private TouchControls controls;
    private final GamepadInput gamepad = new GamepadInput(new TouchInput(GameActivity::nativeInput), this::menuActive);
    private final GyroInput gyro = new GyroInput(this, this::playing);
    private void setFpsVisible(boolean on) {
        if (fps == null) return;
        loadingHandler.removeCallbacks(updateFps);
        fps.setVisibility(on ? View.VISIBLE : View.GONE);
        if (on) loadingHandler.post(updateFps);
    }
    private final ControlSettings.Game gameHooks = new ControlSettings.Game() {
        @Override public boolean touchVisible() { return controls != null && controls.touchVisible(); }
        @Override public void setTouchVisible(boolean visible) { if (controls != null) controls.setTouchVisible(visible); }
        @Override public boolean editingTouchLayout() { return controls != null && controls.editing(); }
        @Override public void editTouchLayout(boolean edit) { if (controls != null) controls.editLayout(edit); }
        @Override public void resetTouchLayout() { if (controls != null) controls.resetLayout(); }
        @Override public boolean copyTouchLayout(Game from) { return controls != null && controls.copyLayout(from); }
        @Override public void touchOpacityChanged() { if (controls != null) controls.applyOpacity(); }
        @Override public void setFpsVisible(boolean visible) { GameActivity.this.setFpsVisible(visible); }
        @Override public void gamepadChanged() { gamepad.reload(GameActivity.this); }
        @Override public void gyroChanged() { if (hasWindowFocus()) gyro.start(); }
        @Override public void touchModesChanged() { if (controls != null) controls.applyModes(); }
        @Override public void cheatsChanged() { nativeCheats(ControlSettings.cheats(GameActivity.this)); }
        @Override public void cheat(String name) { tapKey(TouchInput.cheatKey(name)); }
        @Override public void toggleConsole() { tapKey(TouchInput.CONSOLE_KEY); }
    };
    /** After the settings panel has closed and the game has the focus again. */
    private void tapKey(int code) {
        loadingHandler.postDelayed(() -> { nativeInput(1, code, 1, 0); nativeInput(1, code, 0, 0); }, 200);
    }
    /** Shown while the game's console is open: Android's keyboard and a way out. */
    private View consoleBar;
    private boolean consoleOpen;
    private void consoleState(boolean open) {
        if (open == consoleOpen) return;
        consoleOpen = open;
        if (consoleBar != null) consoleBar.setVisibility(open ? View.VISIBLE : View.GONE);
        showKeyboard(open);
    }
    /** The console covers the upper half of the screen and is typed in at its last line. */
    private void showKeyboard(boolean shown) { nativeKeyboard(shown ? mLayout.getHeight() / 2 : 0); }
    private View consoleBar(int height) {
        LinearLayout bar = new LinearLayout(this);
        String[] texts = {UiText.t("TECLADO", "KEYBOARD"), UiText.t("CERRAR", "CLOSE")};
        for (int i = 0; i < texts.length; i++) {
            boolean keyboard = i == 0;
            android.widget.Button button = new android.widget.Button(this);
            button.setText(texts[i]); button.setAlpha(.8f); button.setFocusable(false);
            button.setOnClickListener(v -> { if (keyboard) showKeyboard(true); else gameHooks.toggleConsole(); });
            bar.addView(button, new LinearLayout.LayoutParams(-2, height));
        }
        android.widget.RelativeLayout.LayoutParams at = new android.widget.RelativeLayout.LayoutParams(-2, -2);
        at.addRule(android.widget.RelativeLayout.ALIGN_PARENT_TOP);
        at.addRule(android.widget.RelativeLayout.ALIGN_PARENT_RIGHT);
        // Beside the input line: the window scrolls up under the keyboard, but never past that line.
        android.util.DisplayMetrics screen = getResources().getDisplayMetrics();
        at.topMargin = Math.min(screen.widthPixels, screen.heightPixels) / 2 - height;
        bar.setVisibility(View.GONE);
        mLayout.addView(bar, at);
        return bar;
    }
    /** The view the game draws in. */
    static View gameView() { return mSurface; }
    public static native void nativeCheats(boolean allowed);
    /** Android's keyboard for the engine (SDL text input): lower edge of the text line, 0 hides it. */
    public static native void nativeKeyboard(int bottom);
    private View loading;
    private TextView loadingText, loadingPercent, loadingSubtitle;
    private String introMap;  // map whose place/date the subtitle shows (or is loading)
    private final Handler loadingHandler = new Handler(Looper.getMainLooper());
    private int loadingPhase = -1;
    public static native int nativeLoadState();
    public static native int nativeLoadKb();
    public static native int nativeShaderPermille();
    public static native int nativeShaderHelp();
    private ShaderHelper.Group shaderHelpers;
    /** This load began by preparing effects: they take the first 30 % of the bar. */
    private boolean shadersInBar;
    public static native String nativeLoadMap();
    private ProgressBar loadingBar;
    public static native int nativeFps();
    public static native int nativeKeyCatchers();
    /** Aiming down the sights. */
    public static native boolean nativeAiming();
    /** Degrees to turn the view since the previous reading of the gyroscope; time is this one's. */
    public static native void nativeTurn(long time, float right, float down);
    /** A UI menu or the console is open (keys then navigate instead of playing). */
    private boolean menuActive() { return loadingPhase == 0 && (nativeKeyCatchers() & 3) != 0; }
    private boolean playing() { return loadingPhase == 0 && !menuActive() && !gameHooks.editingTouchLayout(); }
    private TextView fps;
    private final Runnable updateFps = new Runnable() {
        @Override public void run() {
            int tenths = nativeFps();
            fps.setText(tenths > 0 ? String.format(java.util.Locale.ROOT, "%d FPS", (tenths + 5) / 10) : "");
            loadingHandler.postDelayed(this, 500);
        }
    };
    private final Runnable updateLoading = new Runnable() {
        @Override public void run() {
            int phase = nativeLoadState();
            // A loading screen counts as a menu: no touch controls behind it.
            if (controls != null) controls.menuState(phase != 0 || menuActive());
            consoleState(phase == 0 && (nativeKeyCatchers() & 1) != 0);
            if (phase != loadingPhase) {
                loadingPhase = phase; shadersInBar = false;
                loading.setVisibility(phase == 0 ? View.GONE : View.VISIBLE);
                String[] messages = {"", UiText.t("Preparando el motor…", "Starting the engine…"),
                    UiText.t("Leyendo archivos del juego…", "Reading game files…"),
                    UiText.t("Preparando gráficos…", "Preparing graphics…"),
                    UiText.t("Cargando el menú…", "Loading the menu…"),
                    UiText.t("Cargando la misión…", "Loading the mission…"),
                    UiText.t("Preparando la imagen…", "Preparing the display…")};
                loadingText.setText(messages[Math.max(0, Math.min(phase, messages.length - 1))]);
            }
            updateLoadingBar(phase);
            if (shaderHelpers == null) shaderHelpers = new ShaderHelper.Group(GameActivity.this);
            shaderHelpers.run(nativeShaderHelp() != 0);
            loadingHandler.postDelayed(this, 250);
        }
    };
    /** Real progress while a map with a measured curve loads (LoadProfiles); otherwise indeterminate. */
    private void updateLoadingBar(int phase) {
        if (loadingBar == null) return;
        int permille = -1;
        String map = null;
        if (phase == 5) {
            int kb = nativeLoadKb();
            if (kb >= 0) { map = nativeLoadMap(); permille = LoadProfiles.permille(map, kb); showMissionIntro(map); }
            int shaders = nativeShaderPermille();
            if (shaders >= 0) {
                if (!shadersInBar) loadingText.setText(UiText.t("Preparando los efectos…", "Preparing the effects…"));
                shadersInBar = true;
                permille = shaders * 3 / 10;
            } else if (shadersInBar) {
                loadingText.setText(UiText.t("Cargando la misión…", "Loading the mission…"));
                if (permille >= 0) permille = 300 + permille * 7 / 10;
            }
        }
        if (permille < 0) {
            if (!loadingBar.isIndeterminate()) loadingBar.setIndeterminate(true);
            loadingPercent.setText("");
            return;
        }
        if (loadingBar.isIndeterminate()) { loadingBar.setIndeterminate(false); loadingBar.setProgress(0); }
        // Never move backwards (a later read can map to a slightly lower point).
        if (permille > loadingBar.getProgress()) loadingBar.setProgress(permille);
        loadingPercent.setText((loadingBar.getProgress() / 10) + "\u00a0%");
    }
    /** Place and date of the mission being loaded, read off the UI thread from the installation. */
    private void showMissionIntro(String map) {
        if (map == null || map.equals(introMap)) return;
        introMap = map;
        loadingSubtitle.setText("");
        java.io.File originals = LauncherActivity.originals(this);
        String language = Installation.language(originals);
        new Thread(() -> {
            String[] intro = MissionIntro.placeAndDate(originals, language, map);
            if (intro == null) return;
            String text = intro[1] == null ? intro[0] : intro[0] + "  \u00b7  " + intro[1];
            loadingHandler.post(() -> { if (map.equals(introMap)) loadingSubtitle.setText(text); });
        }, "mission-intro").start();
    }
    public static native int nativeInput(int kind, int control, int x, int y);
    private static Game loaded;  // game whose native library this process holds
    private static String loadedMod;  // and its mod ("" for none)
    /**
     * Starts the selected game. The engine keeps its state in static memory and the
     * native methods bind to the first library loaded, so another game needs a new
     * process: the pending start brings it up after this one ends. So do another mod
     * and a mission chosen in the launcher.
     */
    static void launch(android.app.Activity from) {
        android.content.Intent start = new android.content.Intent(from, GameActivity.class);
        if (loaded != null && (loaded != LauncherActivity.game(from) || !LauncherActivity.mod(from).equals(loadedMod)
                || LauncherActivity.hasStartMap(from))) {
            start.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK | android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK);
            from.startActivity(start);
            from.finishAffinity();
            Runtime.getRuntime().exit(0);
        }
        from.startActivity(start);
    }
    @Override protected String[] getLibraries() {
        if (loaded == null) loaded = LauncherActivity.game(this);
        return new String[]{"SDL2", "GL", loaded.library};
    }
    @Override protected SDLSurface createSDLSurface(Context context) {
        return new PerformanceSurface(context, LauncherActivity.performanceMode(context));
    }
    @Override protected String[] getArguments() {
        Rect buffer = mSurface.getHolder().getSurfaceFrame();
        // All 2D (menus, text, HUD) is now drawn with the right aspect by the
        // native runtime (ui_aspect.h). Remove the HUD overlay that versions
        // up to 0.2.7 generated, or the compass would be narrowed twice.
        File oldHudOverlay = new File(LauncherActivity.profile(this), "main/zzzz_codrecomp_hud_fix.pk3");
        if (oldHudOverlay.isFile() && !oldHudOverlay.delete())
            android.util.Log.w("CallofRecompHud", "Could not remove " + oldHudOverlay);
        // SDL supplies argv[0] itself; these begin at argv[1].
        java.util.ArrayList<String> arguments = new java.util.ArrayList<>(java.util.Arrays.asList(
            LauncherActivity.originals(this).getAbsolutePath(),
            LauncherActivity.profile(this).getAbsolutePath(), "+set", "com_introplayed", "1",
            "+set", "com_maxfps", "60", "+set", "cg_nopredict", "0", "+set", "cl_language",
            Installation.language(LauncherActivity.originals(this)),
            "+set", "r_customwidth", Integer.toString(buffer.width()),
            "+set", "r_customheight", Integer.toString(buffer.height()),
            "+exec", "android_touch.cfg"));
        // The expansion's default of 128 MB leaves too little to save in its big
        // maps (sicily1: "Hunk_AllocateTempMemory: failed" when quick saving).
        if (LauncherActivity.game(this) == Game.UO)
            java.util.Collections.addAll(arguments, "+set", "com_hunkMegs", "160");
        loadedMod = LauncherActivity.mod(this);
        try { android.system.Os.setenv("CODRECOMP_MODS", LauncherActivity.mods(this, LauncherActivity.game(this)).getAbsolutePath(), true); }
        catch (android.system.ErrnoException e) { android.util.Log.w("CallofRecompMods", e); }
        if (!loadedMod.isEmpty()) java.util.Collections.addAll(arguments, "+set", "fs_game", loadedMod);
        java.util.Collections.addAll(arguments, RenderProfile.graphicsArguments(LauncherActivity.performanceMode(this)));
        // Benchmarks only: optional profile/bench_args (whitespace-separated startup
        // tokens such as +exec bench.cfg +loadgame stalingrad). Absent in normal play.
        File benchArgs = new File(LauncherActivity.profile(this), "bench_args");
        if (benchArgs.isFile()) {
            try {
                String text = new String(java.nio.file.Files.readAllBytes(benchArgs.toPath()), StandardCharsets.UTF_8);
                for (String token : text.trim().split("\\s+")) if (!token.isEmpty()) arguments.add(token);
            } catch (IOException ignored) { }
        }
        String map = LauncherActivity.takeStartMap(this);
        if (map != null) java.util.Collections.addAll(arguments, "+spmap", map);
        return arguments.toArray(new String[0]);
    }
    @Override protected void onCreate(Bundle saved) {
        // '+' binding commands cannot be passed as startup command arguments:
        // the original startup parser splits them into new console commands.
        File main = new File(LauncherActivity.profile(this), "main");
        main.mkdirs();
        try (FileOutputStream cfg = new FileOutputStream(new File(main, "android_touch.cfg"))) {
            cfg.write(TouchInput.BINDINGS.getBytes(StandardCharsets.UTF_8));
        } catch (IOException error) {
            throw new IllegalStateException(UiText.t("No se pudieron guardar los controles", "Could not save the controls"), error);
        }
        super.onCreate(saved);
        setWindowStyle(true);
        gamepad.reload(this);
        nativeCheats(ControlSettings.cheats(this));
        if (mLayout != null) {
            mLayout.setBackgroundColor(Color.BLACK);  // bars of the 4:3 screen
            controls = new TouchControls(this);
            mLayout.addView(controls, new ViewGroup.LayoutParams(-1, -1));
            LoadingScreen overlay = new LoadingScreen(this);  // original artwork, symmetric
            loadingText = overlay.title;
            loadingText.setText(UiText.t("Preparando el motor…", "Starting the engine…"));
            loadingBar = overlay.bar;
            loadingPercent = overlay.percent;
            loadingSubtitle = overlay.subtitle;
            loading = overlay; mLayout.addView(overlay, new ViewGroup.LayoutParams(-1, -1));
            loadingHandler.post(updateLoading);
            fps = new TextView(this);
            fps.setTextColor(Color.rgb(170, 255, 120)); fps.setTextSize(14);
            fps.setShadowLayer(3, 1, 1, Color.BLACK); fps.setPadding(16, 8, 16, 8);
            // At the right, to the left of the gear: rounded corners never cover it.
            int gearSize = Math.round(48 * getResources().getDisplayMetrics().density);
            android.widget.RelativeLayout.LayoutParams fpsAt = new android.widget.RelativeLayout.LayoutParams(-2, gearSize);
            fpsAt.addRule(android.widget.RelativeLayout.ALIGN_PARENT_TOP);
            fpsAt.addRule(android.widget.RelativeLayout.ALIGN_PARENT_RIGHT);
            fpsAt.rightMargin = gearSize;
            fps.setGravity(Gravity.CENTER_VERTICAL);
            mLayout.addView(fps, fpsAt);
            setFpsVisible(ControlSettings.showFps(this));
            // Always-visible translucent gear: touch controls, FPS and controller settings.
            TextView gear = new TextView(this);
            gear.setText("⚙"); gear.setTextSize(26); gear.setTextColor(Color.WHITE); gear.setAlpha(.45f);
            gear.setShadowLayer(4, 0, 0, Color.BLACK); gear.setGravity(Gravity.CENTER);
            gear.setContentDescription(UiText.t("Ajustes", "Settings"));
            gear.setOnClickListener(v -> new SettingsPanel(this, gameHooks));
            // SDL's mLayout is a RelativeLayout: FrameLayout gravity would be ignored (gear at the left).
            android.widget.RelativeLayout.LayoutParams gearAt = new android.widget.RelativeLayout.LayoutParams(gearSize, gearSize);
            gearAt.addRule(android.widget.RelativeLayout.ALIGN_PARENT_TOP);
            gearAt.addRule(android.widget.RelativeLayout.ALIGN_PARENT_RIGHT);
            mLayout.addView(gear, gearAt);
            consoleBar = consoleBar(gearSize);
        }
    }
    @Override protected void onResume() {
        super.onResume();
        if (loading != null) { loadingHandler.removeCallbacks(updateLoading); loadingHandler.post(updateLoading); }
        if (fps != null) setFpsVisible(ControlSettings.showFps(this));
    }
    @Override protected void onPause() {
        loadingHandler.removeCallbacks(updateLoading); loadingHandler.removeCallbacks(updateFps);
        if (controls != null) controls.releaseAll();
        gamepad.releaseAll();
        gyro.stop();
        super.onPause();
    }
    @Override protected void onDestroy() {
        loadingHandler.removeCallbacks(updateLoading); loadingHandler.removeCallbacks(updateFps);
        if (shaderHelpers != null) shaderHelpers.stop();
        super.onDestroy();
    }
    /** Gamepads go to GamepadInput before SDL (which would not deliver them to the engine). */
    @Override public boolean dispatchKeyEvent(android.view.KeyEvent event) {
        return gamepad.key(event) || super.dispatchKeyEvent(event);
    }
    @Override public boolean dispatchGenericMotionEvent(android.view.MotionEvent event) {
        return gamepad.motion(event) || super.dispatchGenericMotionEvent(event);
    }
    @Override public void onWindowFocusChanged(boolean focus) {
        if (!focus && controls != null) controls.releaseAll();
        if (!focus) gamepad.releaseAll();
        if (focus) gyro.start(); else gyro.stop();
        super.onWindowFocusChanged(focus);
    }
}
