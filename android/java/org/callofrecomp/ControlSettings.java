package org.callofrecomp;

import android.content.Context;
import android.content.SharedPreferences;
import android.view.KeyEvent;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The player's settings as they are kept, shared by the launcher and the game;
 * SettingsPanel is where they are changed.
 */
final class ControlSettings {
    /** Live hooks for the in-game panel; null in the launcher. */
    interface Game {
        boolean touchVisible();
        void setTouchVisible(boolean visible);
        boolean editingTouchLayout();
        void editTouchLayout(boolean edit);
        void resetTouchLayout();
        void touchOpacityChanged();
        boolean copyTouchLayout(org.callofrecomp.Game from);
        void setFpsVisible(boolean visible);
        void gamepadChanged();
        void gyroChanged();
        void touchModesChanged();
        void cheatsChanged();
        void cheat(String name);
        void toggleConsole();
    }

    static final String[][] ACTIONS = {
        {"fire", "Disparar", "Fire"}, {"aim", "Apuntar", "Aim"}, {"jump", "Saltar", "Jump"},
        {"crouch", "Agacharse", "Crouch"}, {"prone", "Tumbarse", "Prone"}, {"reload", "Recargar", "Reload"},
        {"use", "Usar", "Use"}, {"weapon_next", "Siguiente arma", "Next weapon"},
        {"grenade", "Granada", "Grenade"}, {"melee", "Golpe", "Melee"},
        {"lean_left", "Inclinarse izq.", "Lean left"}, {"lean_right", "Inclinarse der.", "Lean right"},
        {"objectives", "Objetivos", "Objectives"},
        {"sprint", "Correr (United Offensive)", "Sprint (United Offensive)"},
        {"fire_mode", "Modo de disparo", "Fire mode"}, {"weapon_1", "Arma 1", "Weapon 1"},
        {"weapon_2", "Arma 2", "Weapon 2"}, {"weapon_3", "Pistola", "Pistol"},
        {"console", "Consola", "Console"}, {"menu", "Menú", "Menu"}};

    static SharedPreferences pad(Context c) { return c.getSharedPreferences("pad", Context.MODE_PRIVATE); }

    static float sensitivity(Context c) { return pad(c).getFloat("sensitivity", 1f); }
    static boolean invertX(Context c) { return pad(c).getBoolean("invert_x", false); }
    static boolean invertY(Context c) { return pad(c).getBoolean("invert_y", false); }
    /** Touch controls: 1 = normal, 0 = invisible but still working. */
    static float touchOpacity(Context c) {
        return c.getSharedPreferences("display", Context.MODE_PRIVATE).getInt("touch_opacity", 100) / 100f;
    }
    static SharedPreferences display(Context c) { return c.getSharedPreferences("display", Context.MODE_PRIVATE); }
    static boolean showFps(Context c) { return display(c).getBoolean("fps", false); }
    /** FIRE does not move the view while it is held and dragged. */
    static boolean fixedFire(Context c) { return display(c).getBoolean("fixed_fire", false); }
    static boolean leanToggle(Context c) { return display(c).getBoolean("lean_toggle", false); }
    /** Aiming by turning the phone: GyroInput.OFF, ALWAYS or AIMING (only down the sights). */
    static int gyroMode(Context c) { return Math.max(0, Math.min(2, display(c).getInt("gyro_mode", GyroInput.OFF))); }
    /** Degrees the view turns for each degree of the phone. */
    static float gyroSensitivity(Context c) { return display(c).getFloat("gyro_sensitivity", 2f); }
    /** Look up and down by the phone's tilt alone (GyroMotion.tiltOnly). */
    static boolean gyroTiltOnly(Context c) { return display(c).getBoolean("gyro_tilt", false); }
    static boolean gyroInvertX(Context c) { return display(c).getBoolean("gyro_invert_x", false); }
    static boolean gyroInvertY(Context c) { return display(c).getBoolean("gyro_invert_y", false); }
    /** What the gyroscope reads with the phone still, in rad/s (GyroMotion). */
    static void gyroError(Context c, float[] to) {
        for (int i = 0; i < 3; i++) to[i] = display(c).getFloat("gyro_error_" + i, 0);
    }
    static void setGyroError(Context c, float[] error) {
        SharedPreferences.Editor edit = display(c).edit();
        for (int i = 0; i < 3; i++) edit.putFloat("gyro_error_" + i, error[i]);
        edit.apply();
    }
    static float touchSensitivity(Context c) { return display(c).getFloat("touch_sensitivity", 1f); }
    static boolean touchInvertX(Context c) { return display(c).getBoolean("touch_invert_x", false); }
    static boolean touchInvertY(Context c) { return display(c).getBoolean("touch_invert_y", false); }
    static boolean cheats(Context c) { return display(c).getBoolean("cheats", false); }
    /** The whole game in 4:3 with black bars at the sides; read when the game starts. */
    static boolean fourThirds(Context c) { return display(c).getBoolean("four_thirds", false); }
    /** 0 = original, 1 = toggle, 2 = hold; stance is "crouch" or "prone". */
    static int stance(Context c, String stance) {
        return Math.max(0, Math.min(2, display(c).getInt(stance + "_mode", 0)));
    }

    /** 2D mode read by the native host at start-up: profile/ui_aspect "1" = centred 4:3 (default), "0" = stretched. */
    static boolean centredUi(Context c) {
        java.io.File f = new java.io.File(LauncherActivity.profile(c), "ui_aspect");
        try (java.io.FileInputStream in = new java.io.FileInputStream(f)) { return in.read() != '0'; }
        catch (java.io.IOException e) { return true; }
    }
    static void setCentredUi(Context c, boolean centred) {
        for (org.callofrecomp.Game game : org.callofrecomp.Game.values()) {  // one setting for all the games
            java.io.File dir = LauncherActivity.profile(c, game);
            dir.mkdirs();
            try (java.io.FileOutputStream out = new java.io.FileOutputStream(new java.io.File(dir, "ui_aspect"))) {
                out.write(centred ? '1' : '0');
            } catch (java.io.IOException ignored) { }
        }
    }

    static Map<Integer, String> defaultMapping() {
        Map<Integer, String> map = new LinkedHashMap<>();
        int[] keys = {KeyEvent.KEYCODE_BUTTON_A, KeyEvent.KEYCODE_BUTTON_B, KeyEvent.KEYCODE_BUTTON_X,
            KeyEvent.KEYCODE_BUTTON_Y, KeyEvent.KEYCODE_BUTTON_L1, KeyEvent.KEYCODE_BUTTON_R1,
            KeyEvent.KEYCODE_BUTTON_L2, KeyEvent.KEYCODE_BUTTON_R2, KeyEvent.KEYCODE_BUTTON_THUMBL,
            KeyEvent.KEYCODE_BUTTON_THUMBR, KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT,
            KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_BUTTON_START,
            KeyEvent.KEYCODE_BUTTON_SELECT};
        for (int key : keys) map.put(key, GamepadInput.action(key));
        return map;
    }

    /** Key code -> action; stored as "code=action;..." so unmapped buttons stay unmapped. */
    static Map<Integer, String> mapping(Context c) {
        String stored = pad(c).getString("map", null);
        if (stored == null) return defaultMapping();
        Map<Integer, String> map = new LinkedHashMap<>();
        for (String entry : stored.split(";")) {
            int eq = entry.indexOf('=');
            if (eq <= 0) continue;
            try { map.put(Integer.parseInt(entry.substring(0, eq)), entry.substring(eq + 1)); }
            catch (NumberFormatException ignored) { }
        }
        return map;
    }

    /** One button per action: the action leaves its old button, the button leaves its old action. */
    static void assign(Context c, int keyCode, String action) {
        Map<Integer, String> map = mapping(c);
        map.values().removeIf(action::equals);
        map.put(keyCode, action);
        StringBuilder text = new StringBuilder();
        for (Map.Entry<Integer, String> e : map.entrySet())
            text.append(e.getKey()).append('=').append(e.getValue()).append(';');
        pad(c).edit().putString("map", text.toString()).apply();
    }

    static String buttonName(int keyCode) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_BUTTON_A: return "A";
            case KeyEvent.KEYCODE_BUTTON_B: return "B";
            case KeyEvent.KEYCODE_BUTTON_X: return "X";
            case KeyEvent.KEYCODE_BUTTON_Y: return "Y";
            case KeyEvent.KEYCODE_BUTTON_L1: return "LB";
            case KeyEvent.KEYCODE_BUTTON_R1: return "RB";
            case KeyEvent.KEYCODE_BUTTON_L2: return "LT";
            case KeyEvent.KEYCODE_BUTTON_R2: return "RT";
            case KeyEvent.KEYCODE_BUTTON_THUMBL: return "LS";
            case KeyEvent.KEYCODE_BUTTON_THUMBR: return "RS";
            case KeyEvent.KEYCODE_DPAD_LEFT: return UiText.t("Cruceta ←", "D-pad ←");
            case KeyEvent.KEYCODE_DPAD_RIGHT: return UiText.t("Cruceta →", "D-pad →");
            case KeyEvent.KEYCODE_DPAD_UP: return UiText.t("Cruceta ↑", "D-pad ↑");
            case KeyEvent.KEYCODE_DPAD_DOWN: return UiText.t("Cruceta ↓", "D-pad ↓");
            case KeyEvent.KEYCODE_BUTTON_START: return "Menu/Start";
            case KeyEvent.KEYCODE_BUTTON_SELECT: return "View/Back";
            default: return KeyEvent.keyCodeToString(keyCode).replace("KEYCODE_BUTTON_", "").replace("KEYCODE_", "");
        }
    }
}
