package org.callofrecomp;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;
import java.util.Locale;
import java.util.Map;
import java.util.function.Consumer;
import java.util.function.IntConsumer;
import java.util.function.IntFunction;

/** The settings, a page for each subject, in the launcher and behind the game's gear. */
final class SettingsPanel {
    private static int lastPage;  // the page being looked at, kept for the next time
    private final Activity activity;
    private final ControlSettings.Game game;  // null in the launcher
    private final Dialog dialog;
    private final ScrollView scroll;

    SettingsPanel(Activity activity, ControlSettings.Game game) {
        this.activity = activity; this.game = game;
        DisplayMetrics screen = activity.getResources().getDisplayMetrics();
        boolean wide = screen.widthPixels > screen.heightPixels;
        dialog = new Dialog(activity);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);

        LinearLayout root = column();
        root.setBackground(Look.rounded(Color.rgb(28, 33, 22), dp(20), Look.EDGE));
        LinearLayout top = new LinearLayout(activity);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.setPadding(dp(20), dp(8), dp(8), 0);
        TextView title = text(UiText.t("Ajustes", "Settings"), 20, Look.SAND);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        top.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        Button close = Look.button(activity, "✕");
        close.setContentDescription(UiText.t("Cerrar", "Close"));
        close.setBackground(Look.touchable(Look.rounded(Color.TRANSPARENT, dp(22), 0)));
        close.setOnClickListener(v -> dialog.dismiss());
        top.addView(close, new LinearLayout.LayoutParams(dp(44), dp(44)));
        root.addView(top);

        // Lying down the pages are chosen at the left; upright, above them.
        LinearLayout body = new LinearLayout(activity), tabs = new LinearLayout(activity);
        body.setOrientation(wide ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
        tabs.setOrientation(wide ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        tabs.setPadding(dp(12), dp(4), wide ? dp(4) : dp(12), dp(8));
        body.addView(tabs, wide ? new LinearLayout.LayoutParams(dp(132), -1) : new LinearLayout.LayoutParams(-1, -2));
        scroll = new ScrollView(activity);
        FrameLayout pages = new FrameLayout(activity);
        scroll.addView(pages);
        body.addView(scroll, wide ? new LinearLayout.LayoutParams(0, -1, 1) : new LinearLayout.LayoutParams(-1, 0, 1));
        root.addView(body, new LinearLayout.LayoutParams(-1, 0, 1));

        String[] names = {UiText.t("Táctil", "Touch"), UiText.t("Giroscopio", "Gyroscope"), UiText.t("Mando", "Controller"),
            UiText.t("Pantalla", "Display"), UiText.t("Otros", "Other")};
        Button[] buttons = new Button[names.length];
        IntConsumer open = page -> {
            lastPage = page;
            for (int i = 0; i < names.length; i++) {
                pages.getChildAt(i).setVisibility(i == page ? View.VISIBLE : View.GONE);
                Look.option(buttons[i], i == page);
            }
            scroll.scrollTo(0, 0);
        };
        for (int i = 0; i < names.length; i++) {
            int page = i;
            buttons[i] = Look.button(activity, names[i]);
            buttons[i].setMaxLines(1);
            buttons[i].setPadding(dp(4), 0, dp(4), 0);
            buttons[i].setAutoSizeTextTypeUniformWithConfiguration(8, 14, 1, android.util.TypedValue.COMPLEX_UNIT_SP);
            buttons[i].setOnClickListener(v -> open.accept(page));
            LinearLayout.LayoutParams at = wide ? new LinearLayout.LayoutParams(-1, dp(44)) : new LinearLayout.LayoutParams(0, dp(44), names[i].length() + 4);
            if (i > 0) { if (wide) at.topMargin = dp(6); else at.leftMargin = dp(4); }
            tabs.addView(buttons[i], at);
            LinearLayout content = column();
            content.setPadding(dp(12), 0, dp(12), dp(12));
            pages.addView(content);
        }
        touchPage((LinearLayout)pages.getChildAt(0));
        gyroPage((LinearLayout)pages.getChildAt(1));
        controllerPage((LinearLayout)pages.getChildAt(2));
        displayPage((LinearLayout)pages.getChildAt(3));
        otherPage((LinearLayout)pages.getChildAt(4));
        open.accept(lastPage);

        dialog.setContentView(root);
        Window window = dialog.getWindow();
        window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        dialog.show();
        window.setLayout(Math.min(Math.round(screen.widthPixels * .95f), dp(760)),
            Math.round(screen.heightPixels * (wide ? .94f : .8f)));
    }

    // ---- pages

    private void touchPage(LinearLayout page) {
        Runnable modes = () -> { if (game != null) { game.touchModesChanged(); game.gamepadChanged(); } };
        LinearLayout camera = card(page, UiText.t("Cámara", "Camera"));
        slider(camera, UiText.t("Sensibilidad", "Sensitivity"), 75, Math.round((ControlSettings.touchSensitivity(activity) - 0.25f) * 20),
            p -> times(0.25f + p / 20f), p -> { store("touch_sensitivity", 0.25f + p / 20f); modes.run(); });  // 0.25x .. 4.0x
        option(camera, "touch_invert_x", ControlSettings.touchInvertX(activity), UiText.t("Invertir horizontal", "Invert horizontal"), null, modes);
        option(camera, "touch_invert_y", ControlSettings.touchInvertY(activity), UiText.t("Invertir vertical", "Invert vertical"), null, modes);

        LinearLayout buttons = card(page, UiText.t("Botones", "Buttons"));
        slider(buttons, UiText.t("Visibilidad", "Visibility"), 100, Math.round(ControlSettings.touchOpacity(activity) * 100),
            p -> p == 0 ? UiText.t("invisibles, pero funcionan", "invisible, still working") : p + " %",
            p -> {
                ControlSettings.display(activity).edit().putInt("touch_opacity", p).apply();
                if (game != null) game.touchOpacityChanged();
            });
        option(buttons, "fixed_fire", ControlSettings.fixedFire(activity), UiText.t("Botón de disparo fijo", "Fixed fire button"),
            UiText.t("Disparar y arrastrar no mueve la cámara", "Firing and dragging does not move the camera"), modes);
        option(buttons, "lean_toggle", ControlSettings.leanToggle(activity), UiText.t("Inclinarse con un toque", "Tap to lean"),
            UiText.t("Otro toque para volver", "Tap again to straighten up"), modes);
        stance(buttons, "crouch", UiText.t("Agacharse", "Crouch"), modes);
        stance(buttons, "prone", UiText.t("Tumbarse", "Prone"), modes);

        LinearLayout layout = card(page, UiText.t("Distribución", "Layout"));
        if (game != null) {
            action(layout, game.touchVisible() ? UiText.t("Ocultar controles táctiles", "Hide touch controls")
                                               : UiText.t("Mostrar controles táctiles", "Show touch controls"),
                () -> { game.setTouchVisible(!game.touchVisible()); dialog.dismiss(); });
            boolean editing = game.editingTouchLayout();
            action(layout, editing ? UiText.t("Terminar edición y guardar", "Finish editing and save")
                                   : UiText.t("Mover y cambiar botones", "Move and change buttons"),
                () -> { game.editTouchLayout(!editing); dialog.dismiss(); });
            action(layout, UiText.t("Restablecer distribución", "Reset layout"), () -> confirm(
                UiText.t("¿Poner todos los botones como al principio?", "Put every button back as it was at first?"), game::resetTouchLayout));
        }
        Game mine = LauncherActivity.game(activity), other = mine == Game.UO ? Game.COD1 : Game.UO;
        action(layout, UiText.t("Copiar los botones de ", "Copy the buttons from ") + other.title, () -> confirm(
            UiText.t("Los botones de " + mine.title + " quedarán como los de " + other.title + ": lugar, tamaño y transparencia.",
                     mine.title + " will get the buttons of " + other.title + ": place, size and transparency."),
            () -> say((game != null ? game.copyTouchLayout(other) : TouchLayouts.copy(activity, other, mine))
                ? UiText.t("Botones copiados", "Buttons copied")
                : UiText.t("Aún no has cambiado los botones de ", "You have not changed the buttons yet in ") + other.title)));
    }

    private void gyroPage(LinearLayout page) {
        LinearLayout sensor = card(page, UiText.t("Sensor de este teléfono", "Sensor of this phone"));
        if (!GyroInput.available(activity)) {
            notice(sensor, Look.WARNING, UiText.t("Este teléfono no tiene giroscopio.", "This phone has no gyroscope."), null);
            return;
        }
        boolean real = GyroInput.real(activity);
        if (real) notice(sensor, Look.GOOD, UiText.t("Giroscopio real", "Real gyroscope"), UiText.t(
            "Si la vista se mueve sola, calíbralo con el teléfono quieto sobre una mesa.",
            "If the view moves by itself, calibrate it with the phone still on a table."));
        else notice(sensor, Look.WARNING, GyroInput.computedTitle(), GyroInput.computedAdvice());
        if (real) calibrateButton(sensor);

        Runnable changed = () -> { if (game != null) game.gyroChanged(); };
        LinearLayout aim = card(page, UiText.t("Apuntar moviendo el teléfono", "Aim by moving the phone"));
        choice(aim, null, new String[]{UiText.t("Apagado", "Off"), UiText.t("Siempre", "Always"), UiText.t("Solo al apuntar", "Only aiming")},
            new String[]{null, null, UiText.t("Se activa con la mira (botón APUNTAR)", "Works down the sights (AIM button)")},
            ControlSettings.gyroMode(activity), i -> {
                boolean first = i != GyroInput.OFF && ControlSettings.gyroMode(activity) == GyroInput.OFF;
                ControlSettings.display(activity).edit().putInt("gyro_mode", i).apply();
                changed.run();
                if (first && !real) new AlertDialog.Builder(activity).setTitle(GyroInput.computedTitle())
                    .setMessage(GyroInput.computedAdvice()).setPositiveButton(UiText.t("Entendido", "Got it"), null).show();
            });
        slider(aim, UiText.t("Sensibilidad", "Sensitivity"), 155, Math.round((ControlSettings.gyroSensitivity(activity) - 0.25f) * 20),
            p -> times(0.25f + p / 20f), p -> { store("gyro_sensitivity", 0.25f + p / 20f); changed.run(); });  // 0.25x .. 8.0x
        option(aim, "gyro_invert_x", ControlSettings.gyroInvertX(activity), UiText.t("Invertir horizontal", "Invert horizontal"), null, changed);
        option(aim, "gyro_invert_y", ControlSettings.gyroInvertY(activity), UiText.t("Invertir vertical", "Invert vertical"), null, changed);
        if (GyroInput.canTilt(activity)) option(aim, "gyro_tilt", ControlSettings.gyroTiltOnly(activity),
            UiText.t("Arriba y abajo solo con el acelerómetro", "Up and down with the accelerometer only"),
            UiText.t("Para teléfonos sin giroscopio real: la brújula ya no tuerce ese movimiento. Puede temblar algo más.",
                     "For phones without a real gyroscope: the compass no longer bends that movement. It may shake a little more."), changed);
    }
    private void calibrateButton(LinearLayout card) {
        Button[] b = new Button[1];
        b[0] = action(card, UiText.t("Calibrar", "Calibrate"), () -> {
            b[0].setEnabled(false);
            b[0].setText(UiText.t("Calibrando… no toques el teléfono", "Calibrating… do not touch the phone"));
            GyroInput.calibrate(activity, still -> {
                b[0].setEnabled(true);
                b[0].setText(still ? UiText.t("Calibrado. Toca para repetir", "Calibrated. Tap to repeat")
                    : UiText.t("Se movió: déjalo en una mesa y toca otra vez", "It moved: leave it on a table and tap again"));
            });
        });
    }

    private void controllerPage(LinearLayout page) {
        Runnable changed = () -> { if (game != null) game.gamepadChanged(); };
        LinearLayout camera = card(page, UiText.t("Cámara", "Camera"));
        SeekBar sens = slider(camera, UiText.t("Sensibilidad", "Sensitivity"), 275, Math.round((ControlSettings.sensitivity(activity) - 0.25f) * 100),
            p -> times(0.25f + p / 100f), p -> {  // 0.25x .. 3.0x
                ControlSettings.pad(activity).edit().putFloat("sensitivity", 0.25f + p / 100f).apply(); changed.run(); });
        Switch ix = toggle(camera, UiText.t("Invertir horizontal", "Invert horizontal"), null, ControlSettings.invertX(activity),
            on -> { ControlSettings.pad(activity).edit().putBoolean("invert_x", on).apply(); changed.run(); });
        Switch iy = toggle(camera, UiText.t("Invertir vertical", "Invert vertical"), null, ControlSettings.invertY(activity),
            on -> { ControlSettings.pad(activity).edit().putBoolean("invert_y", on).apply(); changed.run(); });

        LinearLayout map = card(page, UiText.t("Botones", "Buttons"));
        hint(map, UiText.t("Toca una acción y pulsa el botón del mando que quieras.",
                           "Tap an action, then press the controller button you want."));
        LinearLayout rows = column();
        map.addView(rows);
        Runnable[] refresh = new Runnable[1];
        refresh[0] = () -> {
            rows.removeAllViews();
            Map<Integer, String> mapping = ControlSettings.mapping(activity);
            for (String[] action : ControlSettings.ACTIONS) {
                String bound = "—";
                for (Map.Entry<Integer, String> e : mapping.entrySet())
                    if (action[0].equals(e.getValue())) bound = ControlSettings.buttonName(e.getKey());
                LinearLayout row = row(rows, UiText.t(action[1], action[2]), null);
                Button button = Look.button(activity, bound);
                button.setOnClickListener(v -> {
                    button.setText(UiText.t("pulsa un botón…", "press a button…"));
                    capture(key -> {
                        ControlSettings.assign(activity, key, action[0]);
                        changed.run();
                        refresh[0].run();
                    });
                });
                row.addView(button, new LinearLayout.LayoutParams(dp(150), dp(40)));
            }
        };
        refresh[0].run();
        action(map, UiText.t("Restablecer mando", "Reset controller"), () -> {
            ControlSettings.pad(activity).edit().clear().apply();
            sens.setProgress(75); ix.setChecked(false); iy.setChecked(false);
            changed.run();
            refresh[0].run();
        });
    }

    private void displayPage(LinearLayout page) {
        LinearLayout screen = card(page, UiText.t("Pantalla", "Display"));
        option(screen, "fps", ControlSettings.showFps(activity), UiText.t("Mostrar FPS", "Show FPS"), null,
            () -> { if (game != null) game.setFpsVisible(ControlSettings.showFps(activity)); });
        if (game != null) {
            hint(screen, UiText.t("El formato 4:3 y los menús se cambian en los ajustes del lanzador, antes de jugar.",
                "4:3 and the menus are changed in the launcher's settings, before playing."));
            return;
        }
        option(screen, "four_thirds", ControlSettings.fourThirds(activity), UiText.t("Juego en 4:3", "Whole game in 4:3"),
            UiText.t("Con barras negras a los lados", "With black bars at the sides"), () -> { });
        choice(screen, UiText.t("Menús", "Menus"), new String[]{UiText.t("4:3 centrado", "Centred 4:3"), UiText.t("Estirados", "Stretched")},
            new String[]{UiText.t("Recomendado: con sus proporciones originales", "Recommended: with their original proportions"),
                UiText.t("Ocupan toda la pantalla", "They fill the screen")},
            ControlSettings.centredUi(activity) ? 0 : 1, i -> ControlSettings.setCentredUi(activity, i == 0));
    }

    private void otherPage(LinearLayout page) {
        if (game == null) toggle(card(page, UiText.t("Actualizaciones", "Updates")), UiText.t("Avisar de versiones nuevas", "Tell me about new versions"),
            UiText.t("Mira en GitHub una vez al día", "Looks on GitHub once a day"), Updates.enabled(activity), on -> Updates.setEnabled(activity, on));
        LinearLayout console = card(page, UiText.t("Consola y trucos", "Console and cheats"));
        if (game != null) action(console, UiText.t("Abrir o cerrar la consola", "Open or close the console"),
            () -> { dialog.dismiss(); game.toggleConsole(); });
        LinearLayout cheats = column();
        option(console, "cheats", ControlSettings.cheats(activity), UiText.t("Permitir trucos", "Allow cheats"), null, () -> {
            cheats.setVisibility(ControlSettings.cheats(activity) ? View.VISIBLE : View.GONE);
            if (game != null) game.cheatsChanged();
        });
        if (game == null) return;
        cheats.setVisibility(ControlSettings.cheats(activity) ? View.VISIBLE : View.GONE);
        String[][] all = {{"god", UiText.t("Modo dios (sí/no)", "God mode (on/off)")},
            {"give", UiText.t("Todas las armas y munición", "All weapons and ammo")},
            {"notarget", UiText.t("Los enemigos te ignoran (sí/no)", "Enemies ignore you (on/off)")},
            {"noclip", UiText.t("Atravesar paredes (sí/no)", "Walk through walls (on/off)")}};
        for (String[] cheat : all) action(cheats, cheat[1], () -> { dialog.dismiss(); game.cheat(cheat[0]); });
        console.addView(cheats);
    }

    // ---- pieces

    private int dp(float v) { return Look.dp(activity, v); }
    private static String times(float v) { return String.format(Locale.ROOT, "%.2fx", v); }
    private void store(String key, float value) { ControlSettings.display(activity).edit().putFloat(key, value).apply(); }
    private void say(String text) { Toast.makeText(activity, text, Toast.LENGTH_LONG).show(); }
    private void confirm(String question, Runnable yes) {
        new AlertDialog.Builder(activity).setMessage(question)
            .setPositiveButton(UiText.t("Sí", "Yes"), (d, w) -> yes.run())
            .setNegativeButton(UiText.t("Cancelar", "Cancel"), null).show();
    }
    private LinearLayout column() {
        LinearLayout c = new LinearLayout(activity);
        c.setOrientation(LinearLayout.VERTICAL);
        return c;
    }
    private TextView text(String text, int size, int color) {
        TextView t = new TextView(activity);
        t.setText(text); t.setTextSize(size); t.setTextColor(color);
        return t;
    }
    private LinearLayout card(LinearLayout page, String title) {
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-1, -2);
        at.topMargin = dp(page.getChildCount() == 0 ? 4 : 16); at.bottomMargin = dp(6); at.leftMargin = dp(4);
        page.addView(Look.section(activity, title), at);
        LinearLayout card = column();
        card.setBackground(Look.rounded(Look.CARD, dp(14), Look.EDGE));
        card.setPadding(dp(14), dp(6), dp(14), dp(6));
        page.addView(card, new LinearLayout.LayoutParams(-1, -2));
        return card;
    }
    private void hint(LinearLayout card, String text) {
        TextView t = text(text, 12, Look.MUTED);
        t.setPadding(0, dp(4), 0, dp(6));
        card.addView(t);
    }
    /** A name, maybe with an explanation below, and room for a control at the right. */
    private LinearLayout row(LinearLayout card, String name, String explanation) {
        LinearLayout row = new LinearLayout(activity), words = column();
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(48));
        words.setPadding(0, dp(6), dp(12), dp(6));
        words.addView(text(name, 15, Color.WHITE));
        if (explanation != null) words.addView(text(explanation, 12, Look.MUTED));
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        card.addView(row);
        return row;
    }
    private void notice(LinearLayout card, int color, String title, String explanation) {
        LinearLayout row = row(card, title, explanation);
        View dot = new View(activity);
        dot.setBackground(Look.rounded(color, dp(6), 0));
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(dp(12), dp(12));
        at.rightMargin = dp(12);
        row.addView(dot, 0, at);
    }
    private Switch toggle(LinearLayout card, String name, String explanation, boolean on, Consumer<Boolean> changed) {
        LinearLayout row = row(card, name, explanation);
        Switch s = new Switch(activity);
        int[][] states = {{android.R.attr.state_checked}, {}};
        s.setThumbTintList(new ColorStateList(states, new int[]{Look.SAND, Color.rgb(190, 192, 176)}));
        s.setTrackTintList(new ColorStateList(states, new int[]{Look.ACCENT, Color.rgb(110, 116, 96)}));
        s.setTrackTintMode(android.graphics.PorterDuff.Mode.SRC_IN);
        s.setContentDescription(name);
        s.setChecked(on);
        s.setOnCheckedChangeListener((b, value) -> changed.accept(value));
        row.addView(s);
        row.setOnClickListener(v -> s.toggle());
        return s;
    }
    /** A yes/no kept in the "display" settings. */
    private void option(LinearLayout card, String key, boolean on, String name, String explanation, Runnable changed) {
        toggle(card, name, explanation, on, value -> {
            ControlSettings.display(activity).edit().putBoolean(key, value).apply();
            changed.run();
        });
    }
    private Button action(LinearLayout card, String text, Runnable tapped) {
        Button b = Look.button(activity, text);
        b.setOnClickListener(v -> tapped.run());
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-1, dp(44));
        at.topMargin = at.bottomMargin = dp(5);
        card.addView(b, at);
        return b;
    }
    /** Options side by side; each may have an explanation, shown while it is the chosen one. */
    private void choice(LinearLayout card, String name, String[] options, String[] explanations, int at, IntConsumer changed) {
        if (name != null) {
            TextView t = text(name, 15, Color.WHITE);
            t.setPadding(0, dp(8), 0, dp(4));
            card.addView(t);
        }
        LinearLayout row = new LinearLayout(activity);
        row.setPadding(0, dp(5), 0, dp(3));
        Button[] buttons = new Button[options.length];
        TextView explanation = text("", 12, Look.MUTED);
        explanation.setPadding(0, 0, 0, dp(6));
        IntConsumer show = chosen -> {
            for (int i = 0; i < buttons.length; i++) Look.option(buttons[i], i == chosen);
            explanation.setText(explanations[chosen]);
            explanation.setVisibility(explanations[chosen] == null ? View.GONE : View.VISIBLE);
        };
        for (int i = 0; i < options.length; i++) {
            int chosen = i;
            buttons[i] = Look.button(activity, options[i]);
            buttons[i].setPadding(dp(4), 0, dp(4), 0);
            buttons[i].setOnClickListener(v -> { show.accept(chosen); changed.accept(chosen); });
            LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(0, dp(42), 1);
            if (i > 0) place.leftMargin = dp(6);
            row.addView(buttons[i], place);
        }
        card.addView(row);
        card.addView(explanation);
        show.accept(at);
    }
    private void stance(LinearLayout card, String stance, String name, Runnable modes) {
        choice(card, name, new String[]{"Normal", UiText.t("Un toque", "Tap"), UiText.t("Mantener", "Hold")},
            new String[]{UiText.t("Se levanta con SALTAR", "JUMP stands up"),
                UiText.t("Un toque baja, otro levanta", "Tap down, tap up"), UiText.t("Solo mientras lo pulsas", "Only while you hold it")},
            ControlSettings.stance(activity, stance), i -> {
                ControlSettings.display(activity).edit().putInt(stance + "_mode", i).apply();
                modes.run();
            });
    }
    /** A slider with its value at the right of its name; changed gets each new position. */
    private SeekBar slider(LinearLayout card, String name, int max, int at, IntFunction<String> value, IntConsumer changed) {
        LinearLayout row = row(card, name, null);
        row.setMinimumHeight(0);
        TextView label = text(value.apply(at), 15, Look.SAND);
        label.setTypeface(Typeface.DEFAULT_BOLD);
        row.addView(label);
        SeekBar bar = new SeekBar(activity);
        bar.setMax(max); bar.setProgress(at);
        bar.setContentDescription(name);
        bar.setProgressTintList(ColorStateList.valueOf(Look.ACCENT));
        bar.setThumbTintList(ColorStateList.valueOf(Look.SAND));
        bar.setPadding(dp(10), dp(4), dp(10), dp(10));
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                label.setText(value.apply(p));
                changed.accept(p);
            }
            @Override public void onStartTrackingTouch(SeekBar s) { }
            @Override public void onStopTrackingTouch(SeekBar s) { }
        });
        card.addView(bar, new LinearLayout.LayoutParams(-1, -2));
        return bar;
    }

    /**
     * While the panel is open the controller talks to its window, in the
     * launcher and in the game: buttons arrive as keys, analog triggers and
     * the D-pad hat as joystick motion on the focused view.
     */
    private void capture(IntConsumer done) {
        boolean[] finished = {false};
        IntConsumer once = code -> {
            if (finished[0]) return;
            finished[0] = true;
            dialog.setOnKeyListener(null); scroll.setOnGenericMotionListener(null);
            done.accept(code);
        };
        dialog.setOnKeyListener((d, keyCode, event) -> {
            if (event.getAction() != KeyEvent.ACTION_DOWN || !GamepadInput.isPadKey(event)) return false;
            once.accept(keyCode);
            return true;
        });
        scroll.setFocusable(true); scroll.setFocusableInTouchMode(true); scroll.requestFocus();
        scroll.setOnGenericMotionListener((v, e) -> {
            if (!GamepadInput.fromGamepad(e.getSource())) return false;
            float rt = Math.max(e.getAxisValue(MotionEvent.AXIS_RTRIGGER), e.getAxisValue(MotionEvent.AXIS_GAS));
            float lt = Math.max(e.getAxisValue(MotionEvent.AXIS_LTRIGGER), e.getAxisValue(MotionEvent.AXIS_BRAKE));
            float hx = e.getAxisValue(MotionEvent.AXIS_HAT_X), hy = e.getAxisValue(MotionEvent.AXIS_HAT_Y);
            if (rt > GamepadInput.TRIGGER_ON) once.accept(KeyEvent.KEYCODE_BUTTON_R2);
            else if (lt > GamepadInput.TRIGGER_ON) once.accept(KeyEvent.KEYCODE_BUTTON_L2);
            else if (hx < -0.5f) once.accept(KeyEvent.KEYCODE_DPAD_LEFT);
            else if (hx > 0.5f) once.accept(KeyEvent.KEYCODE_DPAD_RIGHT);
            else if (hy < -0.5f) once.accept(KeyEvent.KEYCODE_DPAD_UP);
            else if (hy > 0.5f) once.accept(KeyEvent.KEYCODE_DPAD_DOWN);
            return true;
        });
    }
}
