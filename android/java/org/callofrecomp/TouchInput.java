package org.callofrecomp;

/** Game-owned mapping. JNI only queues events; callbacks never run the engine. */
final class TouchInput {
    /**
     * Startup binds for touch actions without a usable original default.
     * CoD 1.5 aims down the sights with "toggle cl_run" (original default.cfg
     * and ui/options_shoot.menu); "+toggleads" only exists in later games and
     * is an unknown command in 1.5. weapnext is a cgame command; +melee is an
     * engine button.
     */
    static final String BINDINGS = "bind MOUSE2 \"toggle cl_run\"\n"
        + "bind n \"weapnext\"\nbind v \"+melee\"\n"
        // Original stance commands without a default key (ControlSettings.stance).
        + "bind F1 \"togglecrouch\"\nbind F2 \"+movedown\"\n"
        + "bind F3 \"toggleprone\"\nbind F4 \"+prone\"\n"
        // Cheats: the game only obeys them when they are allowed in the settings.
        + "bind F7 \"god\"\nbind F8 \"give all\"\nbind F11 \"notarget\"\nbind HOME \"noclip\"\n"
        // The original keeps the console locked behind this menu option.
        + "set monkeytoy 0\n";
    /** Stance keys by mode: original (c / Ctrl), toggle, hold. */
    static final int[] CROUCH_KEYS = {6, 58, 59}, PRONE_KEYS = {224, 60, 61};
    static final int CONSOLE_KEY = 53;
    private int crouchKey = CROUCH_KEYS[0], proneKey = PRONE_KEYS[0];
    void setStanceModes(int crouch, int prone) {
        key(crouchKey, false); key(proneKey, false);
        crouchKey = CROUCH_KEYS[crouch]; proneKey = PRONE_KEYS[prone];
    }
    static int cheatKey(String cheat) {
        switch (cheat) {
            case "god": return 64;       // F7
            case "give": return 65;      // F8
            case "notarget": return 68;  // F11
            default: return 74;          // Home, noclip
        }
    }
    interface Sink { void send(int kind, int code, int x, int y); }
    private final Sink sink;
    private final boolean[] keys = new boolean[512], buttons = new boolean[4];
    private boolean fire, fireSmall;
    private double lookRemainderX, lookRemainderY;
    TouchInput(Sink sink) { this.sink = sink; }
    private void key(int code, boolean pressed) {
        if (keys[code] == pressed) return;
        keys[code] = pressed; sink.send(1, code, pressed ? 1 : 0, 0);
    }
    private void button(int code, boolean pressed) {
        if (buttons[code] == pressed) return;
        buttons[code] = pressed; sink.send(2, code, pressed ? 1 : 0, 0);
    }
    /** Raw SDL scancode (menu navigation from a gamepad). */
    void rawKey(int code, boolean pressed) { key(code, pressed); }
    void action(String action, boolean pressed) {
        switch (action) {
            // Two independent fire buttons: firing stops when both are up.
            case "fire": fire = pressed; button(1, fire || fireSmall); break;
            case "fire_small": fireSmall = pressed; button(1, fire || fireSmall); break;
            case "aim": button(3, pressed); break;
            case "reload": key(21, pressed); break;
            case "use": key(9, pressed); break;
            case "jump": key(44, pressed); break;
            case "crouch": key(crouchKey, pressed); break;
            case "prone": key(proneKey, pressed); break;
            case "lean_left": key(20, pressed); break; // Q
            case "lean_right": key(8, pressed); break; // E
            case "objectives": key(43, pressed); break; // Tab
            case "weapon_next": key(17, pressed); break; // N, bound to weapnext
            case "melee": key(25, pressed); break; // V, bound to +melee
            case "grenade": key(33, pressed); break; // 4, original grenade slot
            case "sprint": key(226, pressed); break; // left Alt, United Offensive +sprint
            case "weapon_1": key(30, pressed); break; // 1-3, original weapon slots
            case "weapon_2": key(31, pressed); break;
            case "weapon_3": key(32, pressed); break;
            case "fire_mode": key(16, pressed); break; // M, original weapalt
            case "console": key(CONSOLE_KEY, pressed); break;
            case "menu": key(41, pressed); break;
            default: break;
        }
    }
    void move(float x, float y) {
        // Release before pressing: opposite directions must never overlap.
        int[] codes = {4, 7, 26, 22};
        boolean[] wanted = {x < -.18f, x > .18f, y < -.18f, y > .18f};
        for (int i = 0; i < codes.length; i++) if (!wanted[i]) key(codes[i], false);
        for (int i = 0; i < codes.length; i++) if (wanted[i]) key(codes[i], true);
    }
    void look(float dx, float dy) { mouse(dx * 720.0, dy * 720.0); }
    /** Relative mouse movement in counts; the fraction left over waits for the next call. */
    void mouse(double dx, double dy) {
        if (!Double.isFinite(dx) || !Double.isFinite(dy)) return;
        double wantedX = Math.max(-32768, Math.min(32767, dx + lookRemainderX));
        double wantedY = Math.max(-32768, Math.min(32767, dy + lookRemainderY));
        int x = (int)Math.round(wantedX), y = (int)Math.round(wantedY);
        lookRemainderX = wantedX - x; lookRemainderY = wantedY - y;
        if (x != 0 || y != 0) sink.send(3, 0, x, y);
    }
    void releaseAll() {
        lookRemainderX = lookRemainderY = 0;
        fire = fireSmall = false;
        for (int i = 1; i < keys.length; i++) if (keys[i]) key(i, false);
        for (int i = 1; i < buttons.length; i++) if (buttons[i]) button(i, false);
        sink.send(4, 1, 0, 0);
    }
}
