package org.callofrecomp;

import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;

/**
 * XInput-style gamepads (Android's standard gamepad layout) mapped onto the
 * same keys and mouse events as the touch controls.
 *
 * Left stick moves, right stick looks (and moves the menu cursor), RT fires
 * (and clicks in menus), LT aims. A jump, B crouch, X reload, Y next weapon,
 * LB use, RB grenade, L3 prone, R3 melee, D-pad left/right lean, up
 * objectives, down prone, Start menu, Select objectives.
 */
final class GamepadInput {
    /** Look speed at full deflection, in touch-look units per second (see TouchInput.look). */
    static final float LOOK_RATE = 2.2f;
    static final float STICK_DEAD = 0.15f, TRIGGER_ON = 0.5f, TRIGGER_OFF = 0.35f;
    private final TouchInput input;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private float lookX, lookY;
    private boolean fire, aim, hatLeft, hatRight, hatUp, hatDown;
    private long lastTick;
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            long now = SystemClock.uptimeMillis();
            float dt = Math.min(0.05f, (now - lastTick) / 1000f);
            lastTick = now;
            if (lookX == 0 && lookY == 0) return;
            input.look(lookX * LOOK_RATE * dt, lookY * LOOK_RATE * dt);
            handler.postDelayed(this, 8);
        }
    };

    GamepadInput(TouchInput input) { this.input = input; }

    static boolean fromGamepad(int source) {
        return (source & InputDevice.SOURCE_GAMEPAD) == InputDevice.SOURCE_GAMEPAD
            || (source & InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK;
    }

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
        if (!fromGamepad(e.getSource()) && !KeyEvent.isGamepadButton(e.getKeyCode())) return false;
        String action = action(e.getKeyCode());
        if (action == null) return false;
        if (e.getAction() == KeyEvent.ACTION_DOWN && e.getRepeatCount() == 0) input.action(action, true);
        else if (e.getAction() == KeyEvent.ACTION_UP) input.action(action, false);
        return true;
    }

    /** Returns true when the event came from a gamepad and was consumed. */
    boolean motion(MotionEvent e) {
        if (!fromGamepad(e.getSource()) || e.getAction() != MotionEvent.ACTION_MOVE) return false;
        input.move(axis(e, MotionEvent.AXIS_X), axis(e, MotionEvent.AXIS_Y));
        float x = curve(axis(e, MotionEvent.AXIS_Z)), y = curve(axis(e, MotionEvent.AXIS_RZ));
        boolean wasIdle = lookX == 0 && lookY == 0;
        lookX = x; lookY = y;
        if (wasIdle && (x != 0 || y != 0)) { lastTick = SystemClock.uptimeMillis(); handler.post(tick); }
        float rt = Math.max(e.getAxisValue(MotionEvent.AXIS_RTRIGGER), e.getAxisValue(MotionEvent.AXIS_GAS));
        float lt = Math.max(e.getAxisValue(MotionEvent.AXIS_LTRIGGER), e.getAxisValue(MotionEvent.AXIS_BRAKE));
        fire = trigger("fire", fire, rt);
        aim = trigger("aim", aim, lt);
        float hx = e.getAxisValue(MotionEvent.AXIS_HAT_X), hy = e.getAxisValue(MotionEvent.AXIS_HAT_Y);
        hatLeft = hat("lean_left", hatLeft, hx < -0.5f);
        hatRight = hat("lean_right", hatRight, hx > 0.5f);
        hatUp = hat("objectives", hatUp, hy < -0.5f);
        hatDown = hat("prone", hatDown, hy > 0.5f);
        return true;
    }

    void releaseAll() {
        lookX = lookY = 0; handler.removeCallbacks(tick);
        fire = aim = hatLeft = hatRight = hatUp = hatDown = false;
        input.releaseAll();
    }

    private boolean trigger(String action, boolean held, float value) {
        boolean now = held ? value > TRIGGER_OFF : value > TRIGGER_ON;
        if (now != held) input.action(action, now);
        return now;
    }

    private boolean hat(String action, boolean held, boolean now) {
        if (now != held) input.action(action, now);
        return now;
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
