package org.callofrecomp;

public final class GyroInputTest {
    private static final float QUARTER = (float)Math.PI / 2;  // rad/s: 90 degrees in one second
    private static void near(float[] turn, double right, double down, String what) {
        if (Math.abs(turn[0] - right) > .05 || Math.abs(turn[1] - down) > .05)
            throw new AssertionError(what + ": " + turn[0] + ", " + turn[1]);
    }
    /** One second of an even turn, in 200 readings. */
    private static float[] second(GyroMotion m, float x, float y, float z, int rotation) {
        float[] all = new float[2];
        for (int i = 0; i < 200; i++) {
            float[] t = m.gyroscope(x, y, z, .005f, rotation);
            all[0] += t[0]; all[1] += t[1];
        }
        return all;
    }
    public static void main(String[] args) {
        // Landscape as the game runs (top of the phone at the left): the phone's
        // +x points up on the screen and its +y to the player's left.
        GyroMotion m = new GyroMotion();
        near(second(m, QUARTER, 0, 0, 1), -90, 0, "Turning left must look left");
        near(second(m, -QUARTER, 0, 0, 1), 90, 0, "Turning right must look right");
        near(second(m, 0, -QUARTER, 0, 1), 0, -90, "The top edge towards the player must look up");
        near(second(m, -QUARTER, 0, 0, 3), -90, 0, "Left, landscape the other way round");
        near(second(m, 0, QUARTER, 0, 3), 0, -90, "Up, landscape the other way round");
        near(second(m, 0, QUARTER, 0, 0), -90, 0, "Left, natural position");
        near(second(m, QUARTER, 0, 0, 0), 0, -90, "Up, natural position");
        near(second(m, 0, -QUARTER, 0, 2), -90, 0, "Left, natural position upside down");

        // Noise fades out; a slow deliberate turn keeps its size.
        if (Math.abs(second(m, .002f, 0, 0, 1)[0]) > .04) throw new AssertionError("Noise must fade out");
        near(second(new GyroMotion(), -.04f, 0, 0, 1), Math.toDegrees(.04), 0, "A slow turn must not be lost");

        // A sensor that reads a turn while still: learned after a second at rest.
        m = new GyroMotion();
        for (int i = 0; i < 3; i++) second(m, .02f, -.01f, .005f, 1);
        near(second(m, .02f, -.01f, .005f, 1), 0, 0, "The error at rest must be learned");
        near(second(m, .02f, -QUARTER - .01f, .005f, 1), 0, -90, "With the error learned a tilt is not a diagonal");
        // Held by hands it never rests, and a big error is not learned by itself.
        m = new GyroMotion();
        for (int i = 0; i < 600; i++) m.gyroscope(.02f + (i % 2) * .05f, 0, 0, .005f, 1);
        if (m.error[0] != 0) throw new AssertionError("A moving phone must not be calibrated");
        for (int i = 0; i < 600; i++) m.gyroscope(.1f, 0, 0, .005f, 1);
        if (m.error[0] != 0) throw new AssertionError("A slow even turn must not be taken for an error");

        // Held 20 degrees crooked, tilting towards the ceiling goes straight up...
        double crooked = Math.toRadians(20);
        float gx = (float)(9.81 * Math.cos(crooked)), gy = (float)(-9.81 * Math.sin(crooked));
        m = new GyroMotion(); m.accelerometer(gx, gy, 0);
        // The real horizontal axis, seen from the phone (screen right = -y, screen up = +x).
        float ax = (float)(-Math.sin(crooked) * .01), ay = (float)(-Math.cos(crooked) * .01);
        float[] t = m.gyroscope(ax * 100, ay * 100, 0, .005f, 1);
        near(t, 0, -Math.toDegrees(.005), "A crooked phone must still look straight up");
        // ...but lying on a side, with the screen straight for the player, nothing is corrected.
        m = new GyroMotion(); m.accelerometer(0, 9.81f, 0);
        near(m.gyroscope(0, -1, 0, .005f, 1), 0, -Math.toDegrees(.005), "On a side the screen rules");
        // Nor with the phone flat, where the screen has no up.
        m = new GyroMotion(); m.accelerometer(.5f, .9f, 9.7f);
        near(m.gyroscope(0, -1, 0, .005f, 1), 0, -Math.toDegrees(.005), "Flat the screen rules");
        // Gravity is followed through a turn without the accelerometer: from
        // upright to flat (90 degrees back), then crooked readings do not appear.
        m = new GyroMotion(); m.accelerometer(9.81f, 0, 0);
        near(second(m, 0, -QUARTER, 0, 1), 0, -90, "Tilting all the way back stays straight");

        // The calibration button: two seconds, told apart from a moving phone.
        GyroMotion.Rest rest = new GyroMotion.Rest(2f, .06f);
        boolean still = false;
        for (int i = 0; i < 401 && !still; i++) still = rest.add(.1f, .2f, -.3f, .005f);
        float[] error = new float[3]; rest.copy(error);
        if (!still || Math.abs(error[0] - .1f) > 1e-4 || Math.abs(error[2] + .3f) > 1e-4) throw new AssertionError("Calibration at rest");
        rest = new GyroMotion.Rest(2f, .06f); still = false;
        for (int i = 0; i < 401; i++) still |= rest.add(i == 50 ? .3f : .1f, 0, 0, .005f);
        if (still) throw new AssertionError("Calibration must notice a move");
        System.out.println("Gyroscope axes, noise, own error, crooked phone and calibration passed");
    }
}
