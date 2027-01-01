package org.callofrecomp;

import android.app.Activity;
import android.content.Context;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.view.Surface;
import java.util.function.BooleanSupplier;

/**
 * Aiming by turning the phone: its gyroscope moves the view like a mouse, on
 * top of whatever the touch look and the controller do. At sensitivity 1.0 the
 * view turns as many degrees as the phone.
 */
final class GyroInput implements SensorEventListener {
    static final int OFF = 0, ALWAYS = 1, AIMING = 2;
    /** Fastest rate allowed without a permission (200 Hz), in microseconds. */
    private static final int PERIOD = 5000;
    /** Turns slower than this (rad/s) fade out, so a still hand leaves the view still. */
    private static final float TREMOR = 0.03f;
    private final Activity activity;
    private final TouchInput input;
    private final BooleanSupplier playing;
    private int mode;
    private float right, down;  // sensitivity with the sign of each axis
    private long last;          // time of the previous reading, 0 = none

    GyroInput(Activity activity, TouchInput input, BooleanSupplier playing) {
        this.activity = activity; this.input = input; this.playing = playing;
    }

    static Sensor sensor(Context c) {
        SensorManager sensors = (SensorManager)c.getSystemService(Context.SENSOR_SERVICE);
        return sensors == null ? null : sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE);
    }

    /** Listens with the current settings; the sensor stays off when the option is off. */
    void start() {
        stop();
        mode = ControlSettings.gyroMode(activity);
        float sensitivity = ControlSettings.gyroSensitivity(activity);
        right = ControlSettings.gyroInvertX(activity) ? -sensitivity : sensitivity;
        down = ControlSettings.gyroInvertY(activity) ? -sensitivity : sensitivity;
        Sensor gyro = mode == OFF ? null : sensor(activity);
        if (gyro != null) activity.getSystemService(SensorManager.class).registerListener(this, gyro, PERIOD);
    }
    void stop() {
        activity.getSystemService(SensorManager.class).unregisterListener(this);
        last = 0;
    }

    @Override public void onSensorChanged(SensorEvent e) {
        float seconds = last == 0 ? 0 : (e.timestamp - last) / 1e9f;
        last = e.timestamp;
        if (seconds <= 0 || seconds > 0.1f || !playing.getAsBoolean()) return;
        if (mode == AIMING && !GameActivity.nativeAiming()) return;
        float perCountX = GameActivity.nativeLookDegrees(false), perCountY = GameActivity.nativeLookDegrees(true);
        if (perCountX == 0 || perCountY == 0) return;
        float[] turn = turn(e.values[0], e.values[1], activity.getWindowManager().getDefaultDisplay().getRotation(), seconds);
        input.mouse(turn[0] * right / perCountX, turn[1] * down / perCountY);
    }
    @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }

    /**
     * Degrees the phone turned {right, down} as its player sees it. x and y are
     * the gyroscope's rad/s around the phone's own axes (held upright, x points
     * right and y up; counterclockwise is positive), rotation is the screen's.
     */
    static float[] turn(float x, float y, int rotation, float seconds) {
        float across = x, up = y;  // the same axes as the screen is being held
        if (rotation == Surface.ROTATION_90) { across = -y; up = x; }
        else if (rotation == Surface.ROTATION_180) { across = -x; up = -y; }
        else if (rotation == Surface.ROTATION_270) { across = y; up = -x; }
        float speed = (float)Math.hypot(across, up);
        float degrees = (float)Math.toDegrees(seconds) * Math.min(1, speed / TREMOR);
        return new float[]{-up * degrees, -across * degrees};
    }
}
