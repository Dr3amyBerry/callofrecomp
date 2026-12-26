package org.callofrecomp;

import android.content.Context;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.View;
import android.widget.Button;
import android.widget.FrameLayout;
import com.ast.retrotouch.RetroTouchAdapter;
import com.ast.retrotouch.RetroTouchControl;
import com.ast.retrotouch.RetroTouchLayout;
import com.ast.retrotouch.RetroTouchMode;
import com.ast.retrotouch.RetroTouchView;
import java.util.ArrayList;
import java.util.List;

/** RetroTouch owns drawing, multitouch and editing; this bridge owns CoD input. */
final class TouchControls extends FrameLayout {
    private final TouchInput input = new TouchInput((kind, code, x, y) ->
        GameActivity.nativeInput(kind, code, x, y));
    private final RetroTouchView retro;
    private final MenuPointer menu;
    private boolean visible;

    TouchControls(Context context) {
        super(context);
        menu = new MenuPointer(context);
        addView(menu, new LayoutParams(-1, -1));
        retro = new RetroTouchView(context);
        // Fade each draw instead of a full-screen layer: cheaper for the GPU.
        if (android.os.Build.VERSION.SDK_INT >= 24) retro.forceHasOverlappingRendering(false);
        addView(retro, new LayoutParams(-1, -1));
        String[][] actions = {{"fire", UiText.t("DISPARO", "FIRE")}, {"aim", UiText.t("APUNTAR", "AIM")},
            {"reload", UiText.t("RECARGA", "RELOAD")}, {"use", UiText.t("USAR", "USE")},
            {"jump", UiText.t("SALTAR", "JUMP")}, {"crouch", UiText.t("AGACHAR", "CROUCH")},
            {"weapon_next", UiText.t("SIG. ARMA", "NEXT WEAPON")},
            {"grenade", UiText.t("GRANADA", "GRENADE")}, {"melee", UiText.t("GOLPE", "MELEE")},
            {"menu", UiText.t("MENÚ", "MENU")}, {"prone", UiText.t("TUMBARSE", "PRONE")},
            {"lean_left", UiText.t("INCL. IZQ.", "LEAN LEFT")},
            {"lean_right", UiText.t("INCL. DER.", "LEAN RIGHT")},
            {"objectives", UiText.t("OBJETIVOS", "OBJECTIVES")}, {"sprint", UiText.t("CORRER", "SPRINT")}};
        for (String[] action : actions) retro.registerAction(action[0], action[1]);
        // Default layout (MW-style, from issue #2; mock-up 2400x1080 in entregas/):
        // left thumb moves and aims, right thumb fires with stance/jump/reload
        // around FIRE; rare actions at the top. x/y are fractions of the
        // screen, sizes (diameters) fractions of the short edge.
        List<RetroTouchControl> layout = new ArrayList<>();
        layout.add(RetroTouchControl.lookZone("look", .72f, .48f, .56f, .96f));
        layout.add(RetroTouchControl.moveStick("move", 0.1875f, 0.7130f, 0.3704f));
        layout.add(RetroTouchControl.button("menu_button", "menu", UiText.t("MENÚ", "MENU"), 0.0583f, 0.1296f, 0.1185f));
        layout.add(RetroTouchControl.button("weapon_button", "weapon_next", UiText.t("SIG.\nARMA", "NEXT\nWEAPON"), 0.0583f, 0.3194f, 0.1185f));
        layout.add(RetroTouchControl.button("lean_left_button", "lean_left", UiText.t("INCL.\nIZQ.", "LEAN\nLEFT"), 0.0583f, 0.5093f, 0.1185f));
        layout.add(RetroTouchControl.button("aim_button", "aim", UiText.t("APUNTAR", "AIM"), 0.1833f, 0.4352f, 0.1370f));
        layout.add(RetroTouchControl.button("prone_button", "prone", UiText.t("TUMBARSE", "PRONE"), 0.3021f, 0.9120f, 0.1185f));
        layout.add(RetroTouchControl.button("objectives_button", "objectives", UiText.t("OBJE-\nTIVOS", "OBJEC-\nTIVES"), 0.6708f, 0.1065f, 0.1185f));
        layout.add(RetroTouchControl.button("grenade_button", "grenade", UiText.t("GRANADA", "GRENADE"), 0.7625f, 0.1065f, 0.1185f));
        layout.add(RetroTouchControl.button("use_button", "use", UiText.t("USAR", "USE"), 0.8833f, 0.3194f, 0.1185f));
        layout.add(RetroTouchControl.button("melee_button", "melee", UiText.t("GOLPE", "MELEE"), 0.9625f, 0.3194f, 0.1185f));
        layout.add(RetroTouchControl.button("lean_right_button", "lean_right", UiText.t("INCL.\nDER.", "LEAN\nRIGHT"), 0.9625f, 0.5278f, 0.1185f));
        layout.add(RetroTouchControl.button("reload_button", "reload", UiText.t("RECARGA", "RELOAD"), 0.7979f, 0.5185f, 0.1185f));
        layout.add(RetroTouchControl.button("jump_button", "jump", UiText.t("SALTAR", "JUMP"), 0.7667f, 0.7130f, 0.1185f));
        layout.add(RetroTouchControl.button("fire_button", "fire", UiText.t("DISPARO", "FIRE"), 0.8958f, 0.7685f, 0.2315f));
        layout.add(RetroTouchControl.button("crouch_button", "crouch", UiText.t("AGACHAR", "CROUCH"), 0.7854f, 0.9259f, 0.1185f));
        // Only United Offensive can sprint: its own layout, saved apart from CoD 1's.
        boolean uo = LauncherActivity.game(context) == Game.UO;
        if (uo) layout.add(RetroTouchControl.button("sprint_button", "sprint", UiText.t("CORRER", "SPRINT"), 0.3021f, 0.6600f, 0.1185f));
        retro.setGameplayLayout(new RetroTouchLayout(uo ? "callofrecomp_uo_v1" : "callofrecomp_sp_training_v1", layout));
        retro.setLookWhileHoldingAction("fire", true);
        retro.setAutoHideOnController(false);
        retro.setEditButtonVisible(false);  // the in-game gear (GameActivity) opens the editor
        retro.setListener(new RetroTouchAdapter() {
            @Override public void onAction(String action, boolean pressed) {
                if (action.equals("menu") && pressed) {
                    input.action("menu", true); input.action("menu", false);
                    // Let RetroTouch finish its pointer callback before resetting
                    // its pointer collection and switching to touch pass-through.
                    post(() -> { showControls(false); hideForMenu(); });
                } else input.action(action, pressed);
            }
            @Override public void onMove(float x, float y) { input.move(x, y); }
            @Override public void onLook(float x, float y) { input.look(x, y); }
            @Override public void onEditorStateChanged(boolean editing) {
                if (editing) input.releaseAll();
                applyOpacity();
            }
        });
        applyOpacity();
        showControls(false);
        // Main menu first; the controls appear as soon as it closes when the
        // player wants them: their last explicit choice wins, otherwise they
        // are on unless a gamepad is connected.
        android.content.SharedPreferences prefs = context.getSharedPreferences("display", Context.MODE_PRIVATE);
        boolean wanted = prefs.contains("touch") ? prefs.getBoolean("touch", true) : !gamepadConnected();
        if (wanted) hideForMenu();
    }
    private void showControls(boolean show) {
        releaseAll(); visible = show;
        if (!show) retro.setEditing(false);
        retro.setMode(show ? RetroTouchMode.GAMEPLAY : RetroTouchMode.OFF);
        menu.setVisibility(show ? View.GONE : View.VISIBLE);
    }
    /** Hidden because a menu opened; shown again when the menu closes. */
    private boolean hiddenForMenu;
    private long hiddenAt;
    private void hideForMenu() { hiddenForMenu = true; hiddenAt = android.os.SystemClock.uptimeMillis(); }
    boolean touchVisible() { return visible; }
    static boolean gamepadConnected() {
        for (int id : android.view.InputDevice.getDeviceIds()) {
            android.view.InputDevice device = android.view.InputDevice.getDevice(id);
            if (device != null && !device.isVirtual() && GamepadInput.fromGamepad(device.getSources())) return true;
        }
        return false;
    }
    /** Called periodically with the engine's menu state (cls.keyCatchers). */
    /**
     * Menus and loading screens hide the controls; they come back only after
     * 600 ms with neither, so the gap between the end of a load and the
     * "click to start the mission" screen does not flash them.
     */
    void menuState(boolean menuOpen) {
        if (menuOpen && visible && !retro.isEditing()) { showControls(false); hideForMenu(); }
        else if (menuOpen && hiddenForMenu) hiddenAt = android.os.SystemClock.uptimeMillis();
        else if (!menuOpen && hiddenForMenu
                 && android.os.SystemClock.uptimeMillis() - hiddenAt > 600) {
            hiddenForMenu = false; showControls(true);
        }
    }
    /** The player's last choice survives restarts: shown again after the main menu. */
    private void rememberChoice(boolean show) {
        getContext().getSharedPreferences("display", Context.MODE_PRIVATE).edit().putBoolean("touch", show).apply();
    }
    void setTouchVisible(boolean show) { hiddenForMenu = false; showControls(show); rememberChoice(show); }
    /** The player's opacity; alpha 0 still receives touches. Always solid while editing. */
    void applyOpacity() { retro.setAlpha(retro.isEditing() ? 1f : ControlSettings.touchOpacity(getContext())); }
    boolean editing() { return retro.isEditing(); }
    void editLayout(boolean edit) {
        if (edit) { showControls(true); retro.setEditing(true); }
        else { retro.setEditing(false); retro.saveLayout(); }
        applyOpacity();
    }
    void resetLayout() { retro.resetToDefault(); retro.saveLayout(); }
    void releaseAll() {
        retro.resetInputState(); input.releaseAll(); menu.cancel();
    }
    private static final class MenuPointer extends View {
        private int pointer = -1, x, y;
        MenuPointer(Context context) { super(context); setFocusable(false); }
        void cancel() { pointer = -1; GameActivity.nativeInput(4, 1, 0, 0); }
        private void position(float px, float py) {
            x = Math.max(0, Math.min(65535, Math.round(px * 65535 / Math.max(1, getWidth()))));
            y = Math.max(0, Math.min(65535, Math.round(py * 65535 / Math.max(1, getHeight()))));
            GameActivity.nativeInput(0, 0, x, y);
        }
        @Override public boolean onTouchEvent(MotionEvent e) {
            int action = e.getActionMasked(), index = e.getActionIndex();
            if (action == MotionEvent.ACTION_CANCEL) { cancel(); return true; }
            if (action == MotionEvent.ACTION_DOWN) {
                pointer = e.getPointerId(index); position(e.getX(index), e.getY(index));
            } else if (action == MotionEvent.ACTION_MOVE && pointer != -1) {
                int p = e.findPointerIndex(pointer);
                if (p >= 0) position(e.getX(p), e.getY(p));
            } else if ((action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_POINTER_UP)
                    && e.getPointerId(index) == pointer) {
                position(e.getX(index), e.getY(index));
                GameActivity.nativeInput(4, 0, x, y); pointer = -1;
            }
            return true;
        }
        @Override public boolean onGenericMotionEvent(MotionEvent e) {
            if (e.isFromSource(InputDevice.SOURCE_MOUSE) && e.getActionMasked() == MotionEvent.ACTION_HOVER_MOVE) {
                position(e.getX(), e.getY()); return true;
            }
            return super.onGenericMotionEvent(e);
        }
    }
}
