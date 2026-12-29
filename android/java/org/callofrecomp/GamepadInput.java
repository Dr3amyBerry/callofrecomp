package org.callofrecomp;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import java.util.Map;
import java.util.function.BooleanSupplier;

/**
 * XInput-style gamepads (Android's standard gamepad layout) mapped onto the
 * same keys and mouse events as the touch controls.
 *
 * Left stick moves, right stick looks (and moves the menu cursor). Buttons,
 * analog triggers (as BUTTON_L2/R2) and the D-pad hat (as DPAD_*) go through
 * the player's mapping (ControlSettings); defaults: RT fire, LT aim, A jump,
 * B crouch, X reload, Y next weapon, LB use, RB grenade, LS/D-down prone,
 * RS melee, D-left/right lean, D-up/Select objectives, Start menu.
 */
final class GamepadInput {
    /** Look speed at full deflection and sensitivity 1.0, in touch-look units per second. */
    static final float LOOK_RATE = 2.2f;
    static final float STICK_DEAD = 0.15f, TRIGGER_ON = 0.5f, TRIGGER_OFF = 0.35f;
    private final TouchInput input;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private Map<Integer, String> mapping = ControlSettings.defaultMapping();
    private float sensitivity = 1f, signX = 1f, signY = 1f;
    private float lookX, lookY;
    private boolean lt, rt, hatLeft, hatRight, hatUp, hatDown;
    private long lastTick;
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            long now = SystemClock.uptimeMillis();
            float dt = Math.min(0.05f, (now - lastTick) / 1000f);
            lastTick = now;
            if (lookX == 0 && lookY == 0) return;
            float rate = LOOK_RATE * sensitivity * dt;
            input.look(signX * lookX * rate, signY * lookY * rate);
            handler.postDelayed(this, 8);
        }
    };

    /** SDL scancodes used while a menu is open. */
    static final int SC_RIGHT = 79, SC_LEFT = 80, SC_DOWN = 81, SC_UP = 82, SC_ENTER = 40, SC_ESCAPE = 41;
    private final BooleanSupplier menu;
    private boolean inMenu;
    private int menuDir;  // held direction scancode in menus (stick or D-pad), 0 = none
    private final Runnable repeat = new Runnable() {
        @Override public void run() {
            if (menuDir == 0) return;
            input.rawKey(menuDir, false); input.rawKey(menuDir, true);
            handler.postDelayed(this, 110);
        }
    };

    GamepadInput(TouchInput input, BooleanSupplier menu) { this.input = input; this.menu = menu; }

    /** Menus are navigated like a keyboard; switching mode releases everything held. */
    private boolean menuMode() {
        boolean now = menu.getAsBoolean();
        if (now != inMenu) { releaseAll(); inMenu = now; }
        return now;
    }

    private void menuDirection(int code) {
        if (code == menuDir) return;
        handler.removeCallbacks(repeat);
        if (menuDir != 0) input.rawKey(menuDir, false);
        menuDir = code;
        if (code != 0) { input.rawKey(code, true); handler.postDelayed(repeat, 400); }
    }

    private static int menuKey(int keyCode) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_DPAD_UP: return SC_UP;
            case KeyEvent.KEYCODE_DPAD_DOWN: return SC_DOWN;
            case KeyEvent.KEYCODE_DPAD_LEFT: return SC_LEFT;
            case KeyEvent.KEYCODE_DPAD_RIGHT: return SC_RIGHT;
            case KeyEvent.KEYCODE_BUTTON_A: return SC_ENTER;
            case KeyEvent.KEYCODE_BUTTON_B: case KeyEvent.KEYCODE_BUTTON_START: return SC_ESCAPE;
            default: return 0;
        }
    }

    /** Re-reads mapping, sensitivity and inversion from the saved settings. */
    void reload(Context context) {
        releaseAll();
        mapping = ControlSettings.mapping(context);
        input.setStanceModes(ControlSettings.stance(context, "crouch"), ControlSettings.stance(context, "prone"));
        sensitivity = ControlSettings.sensitivity(context);
        signX = ControlSettings.invertX(context) ? -1f : 1f;
        signY = ControlSettings.invertY(context) ? -1f : 1f;
    }

    static boolean fromGamepad(int source) {
        return (source & InputDevice.SOURCE_GAMEPAD) == InputDevice.SOURCE_GAMEPAD
            || (source & InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK;
    }

    static boolean isPadKey(KeyEvent e) {
        return KeyEvent.isGamepadButton(e.getKeyCode())
            || (fromGamepad(e.getSource()) && action(e.getKeyCode()) != null);
    }

    /** Default action of a button (also the factory mapping). */
    static String action(int keyCode) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_BUTTON_A: return "jump";
            case KeyEvent.KEYCODE_BUTTON_B: return "crouch";
            case KeyEvent.KEYCODE_BUTTON_X: return "reload";
            case KeyEvent.KEYCODE_BUTTON_Y: return "weapon_next";
            case KeyEvent.KEYCODE_BUTTON_L1: return "use";
            case KeyEvent.KEYCODE_BUTTON_R1: return "grenade";
            case KeyEvent.KEYCODE_BUTTON_L2: return "aim";
            case KeyEvent.KEYCODE_BUTTON_R2: return "fire";
            case KeyEvent.KEYCODE_BUTTON_THUMBL: return "prone";
            case KeyEvent.KEYCODE_BUTTON_THUMBR: return "melee";
            case KeyEvent.KEYCODE_DPAD_LEFT: return "lean_left";
            case KeyEvent.KEYCODE_DPAD_RIGHT: return "lean_right";
            case KeyEvent.KEYCODE_DPAD_UP: return "objectives";
            case KeyEvent.KEYCODE_DPAD_DOWN: return "prone";
            case KeyEvent.KEYCODE_BUTTON_START: return "menu";
            case KeyEvent.KEYCODE_BUTTON_SELECT: return "objectives";
            default: return null;
        }
    }

    /** Returns true when the event came from a gamepad and was consumed. */
    boolean key(KeyEvent e) {
        if (!isPadKey(e)) return false;
        int code = e.getKeyCode();
        boolean down = e.getAction() == KeyEvent.ACTION_DOWN;
        // Pads with analog triggers (DualShock 4, Xbox, GameSir) also send digital
        // L2/R2: the axes own those buttons, or every pull would act twice.
        boolean digitalTrigger = (code == KeyEvent.KEYCODE_BUTTON_L2 || code == KeyEvent.KEYCODE_BUTTON_R2)
            && hasAnalogTriggers(e.getDevice());
        if (digitalTrigger) return true;
        if (menuMode()) {
            int sc = menuKey(code);
            if (sc != 0 && (e.getRepeatCount() == 0 || !down)) input.rawKey(sc, down);
            return true;
        }
        if (e.getRepeatCount() == 0 || !down) send(code, down);
        return true;
    }

    /** Returns true when the event came from a gamepad and was consumed. */
    boolean motion(MotionEvent e) {
        if (!fromGamepad(e.getSource()) || e.getAction() != MotionEvent.ACTION_MOVE) return false;
        float rtv = Math.max(e.getAxisValue(MotionEvent.AXIS_RTRIGGER), e.getAxisValue(MotionEvent.AXIS_GAS));
        float ltv = Math.max(e.getAxisValue(MotionEvent.AXIS_LTRIGGER), e.getAxisValue(MotionEvent.AXIS_BRAKE));
        float hx = e.getAxisValue(MotionEvent.AXIS_HAT_X), hy = e.getAxisValue(MotionEvent.AXIS_HAT_Y);
        if (menuMode()) {
            float mx = e.getAxisValue(MotionEvent.AXIS_X) + hx, my = e.getAxisValue(MotionEvent.AXIS_Y) + hy;
            int dir = Math.abs(my) >= Math.abs(mx)
                ? (my < -0.5f ? SC_UP : my > 0.5f ? SC_DOWN : 0)
                : (mx < -0.5f ? SC_LEFT : mx > 0.5f ? SC_RIGHT : 0);
            menuDirection(dir);
        } else input.move(axis(e, MotionEvent.AXIS_X), axis(e, MotionEvent.AXIS_Y));
        float x = curve(axis(e, MotionEvent.AXIS_Z)), y = curve(axis(e, MotionEvent.AXIS_RZ));
        boolean wasIdle = lookX == 0 && lookY == 0;
        lookX = x; lookY = y;
        if (wasIdle && (x != 0 || y != 0)) { lastTick = SystemClock.uptimeMillis(); handler.post(tick); }
        rt = edge(KeyEvent.KEYCODE_BUTTON_R2, rt, rt ? rtv > TRIGGER_OFF : rtv > TRIGGER_ON);
        lt = edge(KeyEvent.KEYCODE_BUTTON_L2, lt, lt ? ltv > TRIGGER_OFF : ltv > TRIGGER_ON);
        if (!inMenu) {
            hatLeft = edge(KeyEvent.KEYCODE_DPAD_LEFT, hatLeft, hx < -0.5f);
            hatRight = edge(KeyEvent.KEYCODE_DPAD_RIGHT, hatRight, hx > 0.5f);
            hatUp = edge(KeyEvent.KEYCODE_DPAD_UP, hatUp, hy < -0.5f);
            hatDown = edge(KeyEvent.KEYCODE_DPAD_DOWN, hatDown, hy > 0.5f);
        }
        return true;
    }

    void releaseAll() {
        lookX = lookY = 0; handler.removeCallbacks(tick);
        handler.removeCallbacks(repeat); menuDir = 0;
        lt = rt = hatLeft = hatRight = hatUp = hatDown = false;
        input.releaseAll();
    }

    private void send(int code, boolean down) {
        String action = mapping.get(code);
        if (action != null) input.action(action, down);
    }

    private boolean edge(int code, boolean held, boolean now) {
        if (now != held) send(code, now);
        return now;
    }

    private static boolean hasAnalogTriggers(InputDevice device) {
        if (device == null) return false;
        for (int axis : new int[]{MotionEvent.AXIS_LTRIGGER, MotionEvent.AXIS_RTRIGGER,
                                  MotionEvent.AXIS_BRAKE, MotionEvent.AXIS_GAS})
            if (device.getMotionRange(axis) != null) return true;
        return false;
    }

    private static float axis(MotionEvent e, int axis) {
        float v = e.getAxisValue(axis);
        InputDevice device = e.getDevice();
        InputDevice.MotionRange range = device == null ? null : device.getMotionRange(axis, e.getSource());
        float dead = range == null ? STICK_DEAD : Math.max(STICK_DEAD, range.getFlat());
        return Math.abs(v) < dead ? 0 : v;
    }

    /** Dead zone rescaled to 0..1, then squared for fine aiming near the center. */
    static float curve(float v) {
        float a = Math.abs(v);
        if (a < STICK_DEAD) return 0;
        float t = Math.min(1f, (a - STICK_DEAD) / (1f - STICK_DEAD));
        return Math.copySign(t * t, v);
    }
}
