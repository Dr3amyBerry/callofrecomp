package org.callofrecomp;

import android.app.Activity;
import android.content.Context;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;

/**
 * Aiming by turning the phone, on top of whatever the touch look and the
 * controller do. At sensitivity 1.0 the view turns as many degrees as the
 * phone. GyroMotion understands the readings; the runtime adds them to the view
 * at each frame (window.c, turn_view).
 */
final class GyroInput implements SensorEventListener {
    static final int OFF = 0, ALWAYS = 1, AIMING = 2;
    /** Microseconds between readings; 200 a second is the most allowed without a permission. */
    private static final int GYROSCOPE = 5000, ACCELEROMETER = 20000;
    private final Activity activity;
    private final BooleanSupplier playing;
    private GyroMotion motion;  // null while not listening
    private int mode;
    private float right, down;  // sensitivity with the sign of each axis
    private long last;          // time of the previous reading, 0 = none

    GyroInput(Activity activity, BooleanSupplier playing) { this.activity = activity; this.playing = playing; }

    private static SensorManager sensors(Context c) { return c.getSystemService(SensorManager.class); }
    static boolean available(Context c) { return sensors(c).getDefaultSensor(Sensor.TYPE_GYROSCOPE) != null; }

    /** Listens with the current settings; the sensors stay off when the option is off. */
    void start() {
        stop();
        mode = ControlSettings.gyroMode(activity);
        float sensitivity = ControlSettings.gyroSensitivity(activity);
        right = ControlSettings.gyroInvertX(activity) ? -sensitivity : sensitivity;
        down = ControlSettings.gyroInvertY(activity) ? -sensitivity : sensitivity;
        if (mode == OFF || !available(activity)) return;
        motion = new GyroMotion();
        ControlSettings.gyroError(activity, motion.error);
        SensorManager sensors = sensors(activity);
        sensors.registerListener(this, sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE), GYROSCOPE);
        Sensor accelerometer = sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
        if (accelerometer != null) sensors.registerListener(this, accelerometer, ACCELEROMETER);
    }
    void stop() {
        if (motion == null) return;
        sensors(activity).unregisterListener(this);
        ControlSettings.setGyroError(activity, motion.error);
        motion = null; last = 0;
    }

    @Override public void onSensorChanged(SensorEvent e) {
        if (motion == null) return;
        if (e.sensor.getType() == Sensor.TYPE_ACCELEROMETER) {
            motion.accelerometer(e.values[0], e.values[1], e.values[2]);
            return;
        }
        float seconds = last == 0 ? 0 : (e.timestamp - last) / 1e9f;
        last = e.timestamp;
        if (seconds <= 0 || seconds > 0.1f) return;
        float[] turn = motion.gyroscope(e.values[0], e.values[1], e.values[2], seconds,
            activity.getWindowManager().getDefaultDisplay().getRotation());
        if (playing.getAsBoolean() && (mode == ALWAYS || GameActivity.nativeAiming()))
            GameActivity.nativeTurn(e.timestamp, turn[0] * right, turn[1] * down);
    }
    @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }

    /** Measures the gyroscope's error with the phone at rest and keeps it; done gets whether it stayed still. */
    static void calibrate(Context c, Consumer<Boolean> done) {
        SensorManager sensors = sensors(c);
        GyroMotion.Rest rest = new GyroMotion.Rest(2f, 0.06f);
        sensors.registerListener(new SensorEventListener() {
            private long first, last;
            @Override public void onSensorChanged(SensorEvent e) {
                if (first == 0) first = e.timestamp;
                float seconds = (e.timestamp - last) / 1e9f;
                last = e.timestamp;
                if (e.timestamp - first < 700000000L) return;  // the tap itself shakes the phone
                boolean still = rest.add(e.values[0], e.values[1], e.values[2], seconds);
                if (!rest.finished()) return;
                sensors.unregisterListener(this);
                if (still) {
                    float[] error = new float[3];
                    rest.copy(error);
                    ControlSettings.setGyroError(c, error);
                }
                done.accept(still);
            }
            @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }
        }, sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE), GYROSCOPE);
    }
}
