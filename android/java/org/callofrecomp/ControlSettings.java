package org.callofrecomp;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.view.KeyEvent;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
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
 * counter, touch controls, gyroscope, gamepad sensitivity/inversion and button mapping.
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

    private static SharedPreferences pad(Context c) { return c.getSharedPreferences("pad", Context.MODE_PRIVATE); }

    static float sensitivity(Context c) { return pad(c).getFloat("sensitivity", 1f); }
    static boolean invertX(Context c) { return pad(c).getBoolean("invert_x", false); }
    static boolean invertY(Context c) { return pad(c).getBoolean("invert_y", false); }
    /** Touch controls: 1 = normal, 0 = invisible but still working. */
    static float touchOpacity(Context c) {
        return c.getSharedPreferences("display", Context.MODE_PRIVATE).getInt("touch_opacity", 100) / 100f;
    }
    private static SharedPreferences display(Context c) { return c.getSharedPreferences("display", Context.MODE_PRIVATE); }
    static boolean showFps(Context c) { return display(c).getBoolean("fps", false); }
    /** FIRE does not move the view while it is held and dragged. */
    static boolean fixedFire(Context c) { return display(c).getBoolean("fixed_fire", false); }
    static boolean leanToggle(Context c) { return display(c).getBoolean("lean_toggle", false); }
    /** Aiming by turning the phone: GyroInput.OFF, ALWAYS or AIMING (only down the sights). */
    static int gyroMode(Context c) { return Math.max(0, Math.min(2, display(c).getInt("gyro_mode", GyroInput.OFF))); }
    /** Degrees the view turns for each degree of the phone. */
    static float gyroSensitivity(Context c) { return display(c).getFloat("gyro_sensitivity", 2f); }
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

    private static int lastPage;  // the page being looked at, kept for the next time
    /** The settings panel, a page for each subject; {@code game} is null in the launcher. */
    static void show(Activity activity, Game game) {
        float density = activity.getResources().getDisplayMetrics().density;
        int pad = Math.round(16 * density);
        LinearLayout tabs = new LinearLayout(activity), root = new LinearLayout(activity);
        root.setOrientation(LinearLayout.VERTICAL);
        HorizontalScrollView tabStrip = new HorizontalScrollView(activity);
        tabStrip.setPadding(pad / 2, pad / 2, pad / 2, 0);
        tabStrip.addView(tabs);
        root.addView(tabStrip);
        ScrollView scroll = new ScrollView(activity);
        FrameLayout frame = new FrameLayout(activity);
        scroll.addView(frame);
        // The same height for every page, so the tabs stay where they are.
        root.addView(scroll, new LinearLayout.LayoutParams(-1,
            Math.round(activity.getResources().getDisplayMetrics().heightPixels * 0.62f)));
        AlertDialog dialog = new AlertDialog.Builder(activity)
            .setView(root).setPositiveButton(UiText.t("Cerrar", "Close"), null).create();

        String[] names = {UiText.t("Táctil", "Touch"), UiText.t("Giroscopio", "Gyroscope"), UiText.t("Mando", "Controller"),
            UiText.t("Pantalla", "Display"), UiText.t("Otros", "Other")};
        LinearLayout[] pages = new LinearLayout[names.length];
        Button[] buttons = new Button[names.length];
        java.util.function.IntConsumer open = page -> {
            lastPage = page;
            for (int i = 0; i < pages.length; i++) {
                pages[i].setVisibility(i == page ? View.VISIBLE : View.GONE);
                buttons[i].setSelected(i == page);
                buttons[i].setAlpha(i == page ? 1 : .55f);
            }
            scroll.scrollTo(0, 0);
        };
        for (int i = 0; i < names.length; i++) {
            int page = i;
            buttons[i] = button(tabs, names[i], () -> open.accept(page));
            buttons[i].setTextSize(13);  // the five fit across an upright phone
            buttons[i].setMinWidth(0); buttons[i].setMinimumWidth(0);
            buttons[i].setPadding(pad / 2, 0, pad / 2, 0);
            pages[i] = new LinearLayout(activity);
            pages[i].setOrientation(LinearLayout.VERTICAL);
            pages[i].setPadding(pad, pad / 2, pad, pad);
            frame.addView(pages[i]);
        }
        touchPage(pages[0], activity, game, dialog);
        gyroPage(pages[1], activity, game);
        controllerPage(pages[2], activity, game, dialog, scroll);
        displayPage(pages[3], activity, game);
        otherPage(pages[4], activity, game, dialog);
        open.accept(lastPage);
        dialog.show();
    }

    private static void touchPage(LinearLayout box, Activity activity, Game game, AlertDialog dialog) {
        Runnable modes = () -> { if (game != null) { game.touchModesChanged(); game.gamepadChanged(); } };
        header(box, UiText.t("Cámara", "Camera"));
        slider(box, 75, Math.round((touchSensitivity(activity) - 0.25f) * 20),  // 0.25x .. 4.0x in 0.05 steps
            p -> String.format(java.util.Locale.ROOT, "%s: %.2fx", UiText.t("Sensibilidad", "Sensitivity"), 0.25f + p / 20f),
            p -> { display(activity).edit().putFloat("touch_sensitivity", 0.25f + p / 20f).apply(); modes.run(); });
        check(box, "touch_invert_x", touchInvertX(activity), UiText.t("Invertir horizontal", "Invert horizontal"), modes);
        check(box, "touch_invert_y", touchInvertY(activity), UiText.t("Invertir vertical", "Invert vertical"), modes);
        header(box, UiText.t("Botones", "Buttons"));
        slider(box, 100, Math.round(touchOpacity(activity) * 100),
            p -> UiText.t("Visibilidad de los botones", "Button visibility") + ": "
                + (p == 0 ? UiText.t("invisibles (siguen funcionando)", "invisible (still working)") : p + " %"),
            p -> {
                display(activity).edit().putInt("touch_opacity", p).apply();
                if (game != null) game.touchOpacityChanged();
            });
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
        check(box, "fixed_fire", fixedFire(activity), UiText.t("Botón de disparo fijo (no mueve la cámara)",
            "Fixed fire button (does not move the camera)"), modes);
        check(box, "lean_toggle", leanToggle(activity), UiText.t("Inclinarse con un toque (otro toque para volver)",
            "Tap to lean (tap again to straighten up)"), modes);
        stanceButton(box, "crouch", UiText.t("Agacharse", "Crouch"), modes);
        stanceButton(box, "prone", UiText.t("Tumbarse", "Prone"), modes);
    }

    private static void gyroPage(LinearLayout box, Activity activity, Game game) {
        if (!GyroInput.available(activity)) {
            TextView none = new TextView(activity);
            none.setText(UiText.t("Este teléfono no tiene giroscopio.", "This phone has no gyroscope."));
            box.addView(none);
        } else {
            Runnable gyro = () -> { if (game != null) game.gyroChanged(); };
            modeButton(box, "gyro_mode", UiText.t("Giroscopio", "Gyroscope"), new String[]{UiText.t("apagado", "off"),
                UiText.t("siempre", "always"), UiText.t("solo al apuntar con la mira", "only while aiming down the sights")}, gyro);
            slider(box, 155, Math.round((gyroSensitivity(activity) - 0.25f) * 20),  // 0.25x .. 8.0x in 0.05 steps
                p -> String.format(java.util.Locale.ROOT, "%s: %.2fx", UiText.t("Sensibilidad", "Sensitivity"), 0.25f + p / 20f),
                p -> { display(activity).edit().putFloat("gyro_sensitivity", 0.25f + p / 20f).apply(); gyro.run(); });
            calibrateButton(box, activity);
            check(box, "gyro_invert_x", gyroInvertX(activity), UiText.t("Invertir horizontal", "Invert horizontal"), gyro);
            check(box, "gyro_invert_y", gyroInvertY(activity), UiText.t("Invertir vertical", "Invert vertical"), gyro);
        }
    }
    private static void calibrateButton(LinearLayout box, Activity activity) {
        String start = UiText.t("Calibrar (con el teléfono quieto sobre una mesa)", "Calibrate (with the phone still on a table)");
        Button[] b = new Button[1];
        b[0] = button(box, start, () -> {
            b[0].setEnabled(false);
            b[0].setText(UiText.t("Calibrando… no toques el teléfono", "Calibrating… do not touch the phone"));
            GyroInput.calibrate(activity, still -> {
                b[0].setEnabled(true);
                b[0].setText(still ? UiText.t("Calibrado. Toca para repetir", "Calibrated. Tap to repeat")
                    : UiText.t("Se movió: déjalo en una mesa y toca otra vez", "It moved: leave it on a table and tap again"));
            });
        });
    }

    private static void displayPage(LinearLayout box, Activity activity, Game game) {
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
            check(box, "four_thirds", fourThirds(activity), UiText.t("Juego en 4:3 con barras negras",
                "Whole game in 4:3 with black bars"), () -> { });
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
    }

    private static void otherPage(LinearLayout box, Activity activity, Game game, AlertDialog dialog) {
        if (game == null) {
            header(box, UiText.t("Actualizaciones", "Updates"));
            CheckBox updates = new CheckBox(activity);
            updates.setText(UiText.t("Avisar de versiones nuevas (mira en GitHub una vez al día)",
                "Tell me about new versions (looks on GitHub once a day)"));
            updates.setChecked(Updates.enabled(activity));
            updates.setOnCheckedChangeListener((b, on) -> Updates.setEnabled(activity, on));
            box.addView(updates);
        }
        header(box, UiText.t("Consola y trucos", "Console and cheats"));
        if (game != null) button(box, UiText.t("Abrir o cerrar la consola", "Open or close the console"),
            () -> { dialog.dismiss(); game.toggleConsole(); });
        LinearLayout cheatButtons = new LinearLayout(activity);
        cheatButtons.setOrientation(LinearLayout.VERTICAL);
        cheatButtons.setVisibility(cheats(activity) ? View.VISIBLE : View.GONE);
        check(box, "cheats", cheats(activity), UiText.t("Permitir trucos", "Allow cheats"), () -> {
            cheatButtons.setVisibility(cheats(activity) ? View.VISIBLE : View.GONE);
            if (game != null) game.cheatsChanged();
        });
        if (game != null) {
            String[][] cheats = {{"god", UiText.t("Modo dios (sí/no)", "God mode (on/off)")},
                {"give", UiText.t("Todas las armas y munición", "All weapons and ammo")},
                {"notarget", UiText.t("Los enemigos te ignoran (sí/no)", "Enemies ignore you (on/off)")},
                {"noclip", UiText.t("Atravesar paredes (sí/no)", "Walk through walls (on/off)")}};
            for (String[] cheat : cheats) button(cheatButtons, cheat[1], () -> { dialog.dismiss(); game.cheat(cheat[0]); });
            box.addView(cheatButtons);
        }
    }

    private static void controllerPage(LinearLayout box, Activity activity, Game game, AlertDialog dialog, View scroll) {
        SeekBar sens = slider(box, 275, Math.round((sensitivity(activity) - 0.25f) * 100),  // 0.25x .. 3.0x in 0.01 steps
            p -> String.format(java.util.Locale.ROOT, "%s: %.2fx",
                UiText.t("Sensibilidad de la cámara", "Camera sensitivity"), 0.25f + p / 100f),
            p -> {
                pad(activity).edit().putFloat("sensitivity", 0.25f + p / 100f).apply();
                if (game != null) game.gamepadChanged();
            });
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

    private static Button button(LinearLayout box, String text, Runnable tapped) {
        Button b = new Button(box.getContext());
        b.setAllCaps(false); b.setText(text);
        b.setOnClickListener(v -> tapped.run());
        box.addView(b);
        return b;
    }
    /** A stored yes/no option. */
    private static void check(LinearLayout box, String key, boolean on, String text, Runnable changed) {
        CheckBox c = new CheckBox(box.getContext());
        c.setText(text); c.setChecked(on);
        c.setOnCheckedChangeListener((b, value) -> {
            display(box.getContext()).edit().putBoolean(key, value).apply();
            changed.run();
        });
        box.addView(c);
    }
    private static void stanceButton(LinearLayout box, String stance, String name, Runnable changed) {
        modeButton(box, stance + "_mode", name, new String[]{UiText.t("normal (se levanta con SALTAR)", "normal (JUMP stands up)"),
            UiText.t("un toque baja, otro levanta", "tap down, tap up"), UiText.t("mientras se mantiene", "while held")}, changed);
    }
    /** A stored option with several modes (0 by default): each tap moves on to the next one. */
    private static void modeButton(LinearLayout box, String key, String name, String[] modes, Runnable changed) {
        SharedPreferences stored = display(box.getContext());
        Button b = new Button(box.getContext());
        b.setAllCaps(false);
        java.util.function.IntSupplier mode = () -> Math.max(0, Math.min(modes.length - 1, stored.getInt(key, 0)));
        Runnable text = () -> b.setText(name + ":  " + modes[mode.getAsInt()]);
        text.run();
        b.setOnClickListener(v -> {
            stored.edit().putInt(key, (mode.getAsInt() + 1) % modes.length).apply();
            text.run(); changed.run();
        });
        box.addView(b);
    }
    /** A slider with its value written above it; changed gets each new position. */
    private static SeekBar slider(LinearLayout box, int max, int at, java.util.function.IntFunction<String> text,
                                  java.util.function.IntConsumer changed) {
        TextView label = new TextView(box.getContext());
        label.setText(text.apply(at));
        box.addView(label);
        SeekBar bar = new SeekBar(box.getContext());
        bar.setMax(max); bar.setProgress(at);
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                label.setText(text.apply(p));
                changed.accept(p);
            }
            @Override public void onStartTrackingTouch(SeekBar s) { }
            @Override public void onStopTrackingTouch(SeekBar s) { }
        });
        box.addView(bar);
        return bar;
    }

    private static void header(LinearLayout box, String text) {
        TextView t = new TextView(box.getContext());
        t.setText(text); t.setTextSize(18);
        t.setPadding(0, Math.round(14 * box.getResources().getDisplayMetrics().density), 0, 4);
        box.addView(t);
    }
}
