package org.callofrecomp;

import android.content.Context;
import android.content.SharedPreferences;
import com.ast.retrotouch.RetroTouchControl;
import com.ast.retrotouch.RetroTouchLayout;
import java.util.ArrayList;
import java.util.List;

/** The touch buttons of each game: where they start, where they are kept and how to copy them. */
final class TouchLayouts {
    /** United Offensive can sprint and has its own layout, saved apart from CoD 1's. */
    static String id(Game game) { return game == Game.UO ? "callofrecomp_uo_v1" : "callofrecomp_sp_training_v1"; }

    /**
     * The layout before the player moves anything (MW-style, from issue #2):
     * left thumb moves and aims, right thumb fires with stance/jump/reload
     * around FIRE; rare actions at the top. x/y are fractions of the screen,
     * sizes (diameters) fractions of the short edge.
     */
    static RetroTouchLayout original(Game game) {
        List<RetroTouchControl> layout = new ArrayList<>();
        layout.add(RetroTouchControl.lookZone("look", .72f, .48f, .56f, .96f));
        layout.add(RetroTouchControl.moveStick("move", 0.1875f, 0.7130f, 0.3704f));
        layout.add(RetroTouchControl.button("menu_button", "menu", UiText.t("MENÚ", "MENU"), 0.0583f, 0.1296f, 0.1185f));
        layout.add(RetroTouchControl.button("weapon_button", "weapon_next", UiText.t("SIG.\nARMA", "NEXT\nWEAPON"), 0.0583f, 0.3194f, 0.1185f));
        layout.add(RetroTouchControl.button("lean_left_button", "lean_left", UiText.t("INCL.\nIZQ.", "LEAN\nLEFT"), 0.0583f, 0.5093f, 0.1185f));
        // Second FIRE for the other hand, as in most mobile shooters: it never moves the camera.
        layout.add(RetroTouchControl.button("fire_small_button", "fire_small", UiText.t("DISPARO\n2", "FIRE\n2"), 0.1833f, 0.2200f, 0.1185f));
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
        if (game == Game.UO) layout.add(RetroTouchControl.button("sprint_button", "sprint", UiText.t("CORRER", "SPRINT"), 0.3021f, 0.6600f, 0.1185f));
        return new RetroTouchLayout(id(game), layout);
    }

    private static boolean onlyInUo(RetroTouchControl control) { return control.getActionId().equals("sprint"); }
    /**
     * The player's layout of one game for the other: everything as it is there,
     * except the buttons that only United Offensive has, which stay as they
     * were in it and never reach CoD 1.
     */
    static List<RetroTouchControl> translated(List<RetroTouchControl> from, List<RetroTouchControl> current, Game to) {
        List<RetroTouchControl> result = new ArrayList<>();
        for (RetroTouchControl control : from) if (!onlyInUo(control)) result.add(control);
        if (to == Game.UO) for (RetroTouchControl control : current) if (onlyInUo(control)) result.add(control);
        return result;
    }

    private static SharedPreferences saved(Context c) {  // RetroTouchView's own file
        return c.getSharedPreferences("retrotouch_layouts", Context.MODE_PRIVATE);
    }
    /** The saved layout of a game, or null when the player never changed it. */
    private static RetroTouchLayout saved(Context c, Game game) {
        String text = saved(c).getString("layout_" + id(game), null);
        if (text == null) return null;
        try { return RetroTouchLayout.fromJson(text); }
        catch (org.json.JSONException | IllegalArgumentException e) { return null; }
    }
    /** Gives `to` the buttons of `from`; false, changing nothing, when there are none to copy. */
    static boolean copy(Context c, Game from, Game to) {
        RetroTouchLayout source = saved(c, from), current = saved(c, to);
        if (source == null) return false;
        if (current == null) current = original(to);
        try {
            RetroTouchLayout result = new RetroTouchLayout(id(to), translated(source.getControls(), current.getControls(), to));
            return saved(c).edit().putString("layout_" + id(to), result.toJson()).commit();
        } catch (IllegalArgumentException tooMany) { return false; }
    }
    private TouchLayouts() { }
}
