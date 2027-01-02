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
    private static final int GYROSCOPE = 5000, ACCELEROMETER = 20000, COMPASS = 200000;
    private static final long REMIND = 120000;  // ms between two reminders about the compass
    private final Activity activity;
    private final BooleanSupplier playing;
    private GyroMotion motion;  // null while not listening
    private int mode;
    private float right, down;  // sensitivity with the sign of each axis
    private long last, lastTilt;  // time of the previous reading of each sensor, 0 = none
    private boolean computed;     // the gyroscope is computed with the compass
    private int compass;          // how well tuned the phone says it is, -1 = not said
    private long since;           // when this stretch of play began, 0 = not playing
    private int rotation;         // of the screen
    private long rotationRead;    // when it was last asked, 0 = not yet
    private static long reminded; // when the player was last told to tune it

    GyroInput(Activity activity, BooleanSupplier playing) { this.activity = activity; this.playing = playing; }

    private static SensorManager sensors(Context c) { return c.getSystemService(SensorManager.class); }
    static boolean available(Context c) { return sensors(c).getDefaultSensor(Sensor.TYPE_GYROSCOPE) != null; }
    static boolean canTilt(Context c) { return sensors(c).getDefaultSensor(Sensor.TYPE_ACCELEROMETER) != null; }
    /**
     * Cheap phones have no gyroscope and compute one with the accelerometer and
     * the compass. Android does not say so, but those cannot offer the chip's
     * uncorrected readings, or carry it in the name.
     */
    static boolean real(Context c) {
        Sensor gyroscope = sensors(c).getDefaultSensor(Sensor.TYPE_GYROSCOPE);
        return gyroscope != null && real(gyroscope.getName(), sensors(c).getDefaultSensor(Sensor.TYPE_GYROSCOPE_UNCALIBRATED) != null);
    }
    static boolean real(String name, boolean uncorrected) {
        String n = name.toLowerCase(java.util.Locale.ROOT);
        return uncorrected && !n.contains("virtual") && !n.contains("pseudo") && !n.contains("vgyro");
    }
    static String computedTitle() { return UiText.t("Sin giroscopio real", "No real gyroscope"); }
    static String computedAdvice() {
        return UiText.t("Este teléfono parece calcularlo con la brújula y el acelerómetro: es menos preciso.\n"
            + "Si la vista sale torcida, mueve el teléfono en forma de 8 unos segundos, lejos de imanes y altavoces.",
            "This phone seems to compute it with the compass and the accelerometer: it is less precise.\n"
            + "If the view goes askew, move the phone in a figure 8 for a few seconds, away from magnets and speakers.");
    }

    /** Listens with the current settings; the sensors stay off when the option is off. */
    void start() {
        stop();
        mode = ControlSettings.gyroMode(activity);
        float sensitivity = ControlSettings.gyroSensitivity(activity);
        right = ControlSettings.gyroInvertX(activity) ? -sensitivity : sensitivity;
        down = ControlSettings.gyroInvertY(activity) ? -sensitivity : sensitivity;
        if (mode == OFF || !available(activity)) return;
        motion = new GyroMotion();
        computed = !real(activity); compass = -1;
        ControlSettings.gyroError(activity, motion.error);
        SensorManager sensors = sensors(activity);
        sensors.registerListener(this, sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE), GYROSCOPE);
        Sensor accelerometer = sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
        motion.tiltOnly = accelerometer != null && ControlSettings.gyroTiltOnly(activity);
        if (accelerometer != null) sensors.registerListener(this, accelerometer, motion.tiltOnly ? GYROSCOPE : ACCELEROMETER);
        Sensor magnetic = computed ? sensors.getDefaultSensor(Sensor.TYPE_MAGNETIC_FIELD) : null;
        if (magnetic != null) sensors.registerListener(this, magnetic, COMPASS);
    }
    void stop() {
        if (motion == null) return;
        sensors(activity).unregisterListener(this);
        ControlSettings.setGyroError(activity, motion.error);
        motion = null; last = lastTilt = rotationRead = 0;
    }

    @Override public void onSensorChanged(SensorEvent e) {
        if (motion == null) return;
        int type = e.sensor.getType();
        if (type == Sensor.TYPE_MAGNETIC_FIELD) { compass = e.accuracy; remind(); return; }
        // Asking costs more than all the rest and 250 readings arrive each second.
        if (rotationRead == 0 || e.timestamp - rotationRead > 250000000L) {
            rotation = activity.getWindowManager().getDefaultDisplay().getRotation();
            rotationRead = e.timestamp;
        }
        if (type == Sensor.TYPE_ACCELEROMETER) {
            motion.accelerometer(e.values[0], e.values[1], e.values[2],
                lastTilt == 0 ? 0 : Math.min(0.1f, (e.timestamp - lastTilt) / 1e9f), rotation);
            lastTilt = e.timestamp;
            return;
        }
        float seconds = last == 0 ? 0 : (e.timestamp - last) / 1e9f;
        last = e.timestamp;
        if (seconds <= 0 || seconds > 0.1f) return;
        float[] turn = motion.gyroscope(e.values[0], e.values[1], e.values[2], seconds, rotation);
        if (playing.getAsBoolean() && (mode == ALWAYS || GameActivity.nativeAiming()))
            GameActivity.nativeTurn(e.timestamp, turn[0] * right, turn[1] * down);
    }
    @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }
    /** Told once soon after playing starts, and again whenever the phone says that its compass is out of tune. */
    private void remind() {
        long now = android.os.SystemClock.elapsedRealtime();
        if (!playing.getAsBoolean()) { since = 0; return; }
        if (since == 0) since = now;
        // Not in the moment between the end of a load and the mission.
        if (now - since < 2500 || reminded != 0 && (compass > SensorManager.SENSOR_STATUS_ACCURACY_LOW || now - reminded < REMIND)) return;
        reminded = now;
        android.widget.Toast.makeText(activity, UiText.t("Giroscopio calculado con la brújula: si la vista se tuerce, mueve el teléfono en forma de 8",
            "Gyroscope computed with the compass: if the view goes askew, move the phone in a figure 8"), android.widget.Toast.LENGTH_LONG).show();
    }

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
