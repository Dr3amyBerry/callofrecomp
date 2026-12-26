package org.callofrecomp;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.view.KeyEvent;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Player settings shared by the launcher and the in-game gear panel: FPS
 * counter, touch controls, gamepad sensitivity/inversion and button mapping.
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
        void setFpsVisible(boolean visible);
        void gamepadChanged();
    }

    static final String[][] ACTIONS = {
        {"fire", "Disparar", "Fire"}, {"aim", "Apuntar", "Aim"}, {"jump", "Saltar", "Jump"},
        {"crouch", "Agacharse", "Crouch"}, {"prone", "Tumbarse", "Prone"}, {"reload", "Recargar", "Reload"},
        {"use", "Usar", "Use"}, {"weapon_next", "Siguiente arma", "Next weapon"},
        {"grenade", "Granada", "Grenade"}, {"melee", "Golpe", "Melee"},
        {"lean_left", "Inclinarse izq.", "Lean left"}, {"lean_right", "Inclinarse der.", "Lean right"},
        {"objectives", "Objetivos", "Objectives"},
        {"sprint", "Correr (United Offensive)", "Sprint (United Offensive)"}, {"menu", "Menú", "Menu"}};

    private static SharedPreferences pad(Context c) { return c.getSharedPreferences("pad", Context.MODE_PRIVATE); }

    static float sensitivity(Context c) { return pad(c).getFloat("sensitivity", 1f); }
    static boolean invertX(Context c) { return pad(c).getBoolean("invert_x", false); }
    static boolean invertY(Context c) { return pad(c).getBoolean("invert_y", false); }
    /** Touch controls: 1 = normal, 0 = invisible but still working. */
    static float touchOpacity(Context c) {
        return c.getSharedPreferences("display", Context.MODE_PRIVATE).getInt("touch_opacity", 100) / 100f;
    }
    static boolean showFps(Context c) {
        return c.getSharedPreferences("display", Context.MODE_PRIVATE).getBoolean("fps", false);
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

    /** The settings panel; {@code game} is null in the launcher. */
    static void show(Activity activity, Game game) {
        float density = activity.getResources().getDisplayMetrics().density;
        int pad = Math.round(16 * density);
        LinearLayout box = new LinearLayout(activity);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad / 2, pad, pad);
        ScrollView scroll = new ScrollView(activity);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(activity).setTitle(UiText.t("Ajustes", "Settings"))
            .setView(scroll).setPositiveButton(UiText.t("Cerrar", "Close"), null).create();

        header(box, UiText.t("Controles táctiles", "Touch controls"));
        TextView opacityLabel = new TextView(activity);
        box.addView(opacityLabel);
        SeekBar opacity = new SeekBar(activity);
        opacity.setMax(100);
        opacity.setProgress(Math.round(touchOpacity(activity) * 100));
        Runnable opacityText = () -> opacityLabel.setText(UiText.t("Visibilidad de los botones", "Button visibility") + ": "
            + (opacity.getProgress() == 0 ? UiText.t("invisibles (siguen funcionando)", "invisible (still working)")
                                          : opacity.getProgress() + " %"));
        opacityText.run();
        opacity.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                opacityText.run();
                activity.getSharedPreferences("display", Context.MODE_PRIVATE).edit().putInt("touch_opacity", p).apply();
                if (game != null) game.touchOpacityChanged();
            }
            @Override public void onStartTrackingTouch(SeekBar s) { }
            @Override public void onStopTrackingTouch(SeekBar s) { }
        });
        box.addView(opacity);
        if (game != null) {
            Button touch = new Button(activity);
            touch.setText(game.touchVisible() ? UiText.t("Ocultar controles táctiles", "Hide touch controls")
                                              : UiText.t("Mostrar controles táctiles", "Show touch controls"));
            touch.setOnClickListener(v -> { game.setTouchVisible(!game.touchVisible()); dialog.dismiss(); });
            box.addView(touch);
            Button edit = new Button(activity);
            boolean editing = game.editingTouchLayout();
            edit.setText(editing ? UiText.t("Terminar edición y guardar", "Finish editing and save")
                                 : UiText.t("Editar distribución táctil", "Edit touch layout"));
            edit.setOnClickListener(v -> { game.editTouchLayout(!editing); dialog.dismiss(); });
            box.addView(edit);
            Button resetTouch = new Button(activity);
            resetTouch.setText(UiText.t("Restablecer distribución táctil", "Reset touch layout"));
            resetTouch.setOnClickListener(v -> game.resetTouchLayout());
            box.addView(resetTouch);
        }

        header(box, UiText.t("Pantalla", "Display"));
        CheckBox fps = new CheckBox(activity);
        fps.setText(UiText.t("Mostrar FPS", "Show FPS"));
        fps.setChecked(showFps(activity));
        fps.setOnCheckedChangeListener((b, on) -> {
            activity.getSharedPreferences("display", Context.MODE_PRIVATE).edit().putBoolean("fps", on).apply();
            if (game != null) game.setFpsVisible(on);
        });
        box.addView(fps);
        if (game == null) {  // read when the game starts: only offered in the launcher
            TextView uiLabel = new TextView(activity);
            uiLabel.setText(UiText.t("Menús", "Menus"));
            box.addView(uiLabel);
            RadioGroup ui = new RadioGroup(activity);
            RadioButton centred = new RadioButton(activity), stretched = new RadioButton(activity);
            centred.setId(View.generateViewId());
            stretched.setId(View.generateViewId());
            centred.setText(UiText.t("4:3 centrado (recomendado)", "Centred 4:3 (recommended)"));
            stretched.setText(UiText.t("Menús estirados a pantalla completa", "Menus stretched to full screen"));
            ui.addView(centred);
            ui.addView(stretched);
            ui.check(centredUi(activity) ? centred.getId() : stretched.getId());
            ui.setOnCheckedChangeListener((g, id) -> setCentredUi(activity, id == centred.getId()));
            box.addView(ui);
        }

        header(box, UiText.t("Mando", "Controller"));
        TextView sensLabel = new TextView(activity);
        box.addView(sensLabel);
        SeekBar sens = new SeekBar(activity);
        sens.setMax(275);  // 0.25x .. 3.0x in 0.01 steps
        sens.setProgress(Math.round((sensitivity(activity) - 0.25f) * 100));
        Runnable label = () -> sensLabel.setText(String.format(java.util.Locale.ROOT, "%s: %.2fx",
            UiText.t("Sensibilidad de la cámara", "Camera sensitivity"), 0.25f + sens.getProgress() / 100f));
        label.run();
        sens.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                label.run();
                pad(activity).edit().putFloat("sensitivity", 0.25f + p / 100f).apply();
                if (game != null) game.gamepadChanged();
            }
            @Override public void onStartTrackingTouch(SeekBar s) { }
            @Override public void onStopTrackingTouch(SeekBar s) { }
        });
        box.addView(sens);
        CheckBox ix = new CheckBox(activity), iy = new CheckBox(activity);
        ix.setText(UiText.t("Invertir eje X", "Invert X axis")); ix.setChecked(invertX(activity));
        iy.setText(UiText.t("Invertir eje Y", "Invert Y axis")); iy.setChecked(invertY(activity));
        ix.setOnCheckedChangeListener((b, on) -> { pad(activity).edit().putBoolean("invert_x", on).apply();
            if (game != null) game.gamepadChanged(); });
        iy.setOnCheckedChangeListener((b, on) -> { pad(activity).edit().putBoolean("invert_y", on).apply();
            if (game != null) game.gamepadChanged(); });
        box.addView(ix); box.addView(iy);

        TextView hint = new TextView(activity);
        hint.setText(UiText.t("Toca una acción y pulsa el botón del mando que quieras.",
                              "Tap an action, then press the controller button you want."));
        box.addView(hint);
        LinearLayout rows = new LinearLayout(activity);
        rows.setOrientation(LinearLayout.VERTICAL);
        box.addView(rows);
        Runnable[] refresh = new Runnable[1];
        refresh[0] = () -> {
            rows.removeAllViews();
            Map<Integer, String> map = mapping(activity);
            for (String[] action : ACTIONS) {
                String bound = UiText.t("— sin asignar —", "— unassigned —");
                for (Map.Entry<Integer, String> e : map.entrySet())
                    if (action[0].equals(e.getValue())) bound = buttonName(e.getKey());
                Button row = new Button(activity);
                row.setAllCaps(false);
                row.setText(UiText.t(action[1], action[2]) + ":  " + bound);
                row.setOnClickListener(v -> {
                    row.setText(UiText.t(action[1], action[2]) + ":  " + UiText.t("pulsa un botón…", "press a button…"));
                    java.util.function.IntConsumer done = key -> {
                        assign(activity, key, action[0]);
                        if (game != null) game.gamepadChanged();
                        refresh[0].run();
                    };
                    capture(dialog, scroll, done);
                });
                rows.addView(row);
            }
        };
        refresh[0].run();
        Button reset = new Button(activity);
        reset.setText(UiText.t("Restablecer mando", "Reset controller"));
        reset.setOnClickListener(v -> {
            pad(activity).edit().clear().apply();
            if (game != null) game.gamepadChanged();
            sens.setProgress(75); ix.setChecked(false); iy.setChecked(false);
            refresh[0].run();
        });
        box.addView(reset);
        dialog.show();
    }

    /**
     * While the panel is open the controller talks to its window, in the
     * launcher and in the game: buttons arrive as keys, analog triggers and
     * the D-pad hat as joystick motion on the focused view.
     */
    private static void capture(AlertDialog dialog, View focus, java.util.function.IntConsumer done) {
        boolean[] finished = {false};
        java.util.function.IntConsumer once = code -> {
            if (finished[0]) return;
            finished[0] = true;
            dialog.setOnKeyListener(null); focus.setOnGenericMotionListener(null);
            done.accept(code);
        };
        dialog.setOnKeyListener((d, keyCode, event) -> {
            if (event.getAction() != KeyEvent.ACTION_DOWN || !GamepadInput.isPadKey(event)) return false;
            once.accept(keyCode);
            return true;
        });
        focus.setFocusable(true); focus.setFocusableInTouchMode(true); focus.requestFocus();
        focus.setOnGenericMotionListener((v, e) -> {
            if (!GamepadInput.fromGamepad(e.getSource())) return false;
            float rt = Math.max(e.getAxisValue(android.view.MotionEvent.AXIS_RTRIGGER), e.getAxisValue(android.view.MotionEvent.AXIS_GAS));
            float lt = Math.max(e.getAxisValue(android.view.MotionEvent.AXIS_LTRIGGER), e.getAxisValue(android.view.MotionEvent.AXIS_BRAKE));
            float hx = e.getAxisValue(android.view.MotionEvent.AXIS_HAT_X), hy = e.getAxisValue(android.view.MotionEvent.AXIS_HAT_Y);
            if (rt > GamepadInput.TRIGGER_ON) once.accept(KeyEvent.KEYCODE_BUTTON_R2);
            else if (lt > GamepadInput.TRIGGER_ON) once.accept(KeyEvent.KEYCODE_BUTTON_L2);
            else if (hx < -0.5f) once.accept(KeyEvent.KEYCODE_DPAD_LEFT);
            else if (hx > 0.5f) once.accept(KeyEvent.KEYCODE_DPAD_RIGHT);
            else if (hy < -0.5f) once.accept(KeyEvent.KEYCODE_DPAD_UP);
            else if (hy > 0.5f) once.accept(KeyEvent.KEYCODE_DPAD_DOWN);
            return true;
        });
    }

    private static void header(LinearLayout box, String text) {
        TextView t = new TextView(box.getContext());
        t.setText(text); t.setTextSize(18);
        t.setPadding(0, Math.round(14 * box.getResources().getDisplayMetrics().density), 0, 4);
        box.addView(t);
    }
}
