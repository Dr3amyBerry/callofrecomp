package org.callofrecomp;

import android.view.Surface;

/**
 * From the phone's raw motion to the turn its player means. Three ideas come
 * from Jibb Smart's GamepadMotionHelpers (MIT, github.com/JibbSmart): learning
 * the gyroscope's own error whenever the phone is still, following gravity with
 * the gyroscope and correcting it with the accelerometer, and using gravity to
 * tell up from sideways.
 */
final class GyroMotion {
    /** Turns slower than this (rad/s) fade out: the noise of a good sensor at rest. */
    private static final float NOISE = 0.008f;
    private static final float GRAVITY = 9.81f;
    /** What the gyroscope reads when nothing turns (rad/s). */
    final float[] error = new float[3];
    private final float[] up = new float[3];
    private boolean upKnown;
    private final Rest rest = new Rest(1f, 0.02f);

    /**
     * Look up and down by the tilt of the phone against gravity, not by its
     * gyroscope. A phone without one computes its turns with the compass, and a
     * compass out of tune bends them; gravity does not depend on it.
     */
    boolean tiltOnly;
    private double tilt, tiltSpeed, tilted;  // degrees: smoothed tilt, its speed, and what is still to be delivered
    private boolean tiltKnown;

    void accelerometer(float x, float y, float z, float seconds, int rotation) {
        float part = upKnown ? Math.min(1, seconds) : 1;  // shakes average out in about a second
        up[0] += (x - up[0]) * part; up[1] += (y - up[1]) * part; up[2] += (z - up[2]) * part;
        upKnown = true;
        if (!tiltOnly || seconds <= 0) return;
        float[] held = onScreen(up[0], up[1], rotation), now = onScreen(x, y, rotation);
        double level = levelling(held[0], held[1]);
        double top = now[1] * Math.cos(level) + now[0] * Math.sin(level);
        boolean sure = Math.hypot(top, z) > GRAVITY / 2;  // lying on a side this axis does not see gravity
        double angle = Math.toDegrees(Math.atan2(-z, top));
        if (!sure || !tiltKnown) { tilt = angle; tiltSpeed = 0; tiltKnown = sure; return; }
        // One-euro filter (Casiez et al.): steady while still, quick while moving.
        double step = turnBetween(tilt, angle);
        tiltSpeed += (step / seconds - tiltSpeed) * share(1, seconds);
        double moved = step * share(1 + 0.15 * Math.abs(tiltSpeed), seconds);
        tilt = turnBetween(0, tilt + moved);
        tilted += moved;
    }
    private static double turnBetween(double from, double to) { return Math.IEEEremainder(to - from, 360); }
    /** Part of a change a low-pass filter of that frequency lets through in one reading. */
    private static double share(double hertz, double seconds) {
        double t = 2 * Math.PI * hertz * seconds;
        return t / (1 + t);
    }

    /**
     * Degrees turned {right, down} as the player sees the phone. x, y and z are
     * rad/s around its own axes (held upright, x points right, y up and z at the
     * player; counterclockwise is positive), rotation is the screen's.
     */
    float[] gyroscope(float x, float y, float z, float seconds, int rotation) {
        // A still phone shows its error. One bigger than 2 degrees/s is left to
        // the calibration button: it could be a slow, very even turn.
        if (rest.add(x, y, z, seconds) && rest.near(error, 0.035f)) rest.copy(error);
        x -= error[0]; y -= error[1]; z -= error[2];
        float ux = up[0], uy = up[1], uz = up[2];  // gravity stays put while the phone turns
        up[0] += (uy * z - uz * y) * seconds;
        up[1] += (uz * x - ux * z) * seconds;
        up[2] += (ux * y - uy * x) * seconds;
        float[] turn = onScreen(x, y, rotation), gravity = onScreen(up[0], up[1], rotation);
        double level = levelling(gravity[0], gravity[1]), sin = Math.sin(level), cos = Math.cos(level);
        double left = turn[0] * sin + turn[1] * cos, top = turn[0] * cos - turn[1] * sin;
        double degrees = Math.toDegrees(seconds) * Math.min(1, Math.hypot(left, top) / NOISE);
        double rise = top * degrees;
        if (tiltOnly && tiltKnown) { rise = tilted; tilted = 0; }
        return new float[]{(float)(-left * degrees), (float)-rise};
    }

    /** The phone's x and y axes as {right, up} of the screen being looked at. */
    private static float[] onScreen(float x, float y, int rotation) {
        switch (rotation) {
            case Surface.ROTATION_90: return new float[]{-y, x};
            case Surface.ROTATION_180: return new float[]{-x, -y};
            case Surface.ROTATION_270: return new float[]{y, -x};
            default: return new float[]{x, y};
        }
    }

    /**
     * Angle from the screen's top to the real up. A phone held a little
     * crooked would turn a tilt towards the ceiling into a diagonal. Fades out
     * with the phone flat (no up on the screen) and past 35 degrees: then the
     * player is lying on a side and sees the screen straight.
     */
    private static double levelling(float right, float top) {
        double angle = Math.atan2(right, top);
        double upright = Math.hypot(right, top) / GRAVITY;
        double sure = clamp((upright - 0.25) / 0.25) * clamp((Math.toRadians(60) - Math.abs(angle)) / Math.toRadians(25));
        return angle * sure;
    }
    private static double clamp(double v) { return Math.max(0, Math.min(1, v)); }

    /** Average of the gyroscope over a time in which it hardly changed. */
    static final class Rest {
        private final float length, spread;
        private final float[] least = new float[3], most = new float[3];
        private final double[] sum = new double[3];
        private final float[] average = new float[3];
        private float time;
        private int count;
        Rest(float length, float spread) { this.length = length; this.spread = spread; }
        /** True when a whole window has just been still; a move only spoils its own window. */
        boolean add(float x, float y, float z, float seconds) {
            float[] v = {x, y, z};
            boolean still = true;
            for (int i = 0; i < 3; i++) {
                least[i] = count == 0 ? v[i] : Math.min(least[i], v[i]);
                most[i] = count == 0 ? v[i] : Math.max(most[i], v[i]);
                sum[i] = (count == 0 ? 0 : sum[i]) + v[i];
                still &= most[i] - least[i] <= spread;
            }
            count++; time += seconds;
            if (time < length) return false;
            for (int i = 0; i < 3; i++) average[i] = (float)(sum[i] / count);
            time = 0; count = 0;
            return still;
        }
        boolean finished() { return count == 0; }
        boolean near(float[] other, float distance) {
            for (int i = 0; i < 3; i++) if (Math.abs(average[i] - other[i]) > distance) return false;
            return true;
        }
        void copy(float[] to) { System.arraycopy(average, 0, to, 0, 3); }
    }
}
