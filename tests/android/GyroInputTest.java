package org.callofrecomp;
import java.util.ArrayList;
import java.util.List;

public final class GyroInputTest {
    private static void near(float[] turn, float right, float down, String what) {
        if (Math.abs(turn[0] - right) > .01f || Math.abs(turn[1] - down) > .01f)
            throw new AssertionError(what + ": " + turn[0] + ", " + turn[1]);
    }
    public static void main(String[] args) {
        float quarter = (float)Math.PI / 2;  // rad/s: 90 degrees in one second
        // Landscape as the game runs (top of the phone at the left). Turning
        // it to the left is counterclockwise around the phone's own +x axis, which
        // points up on the screen.
        near(GyroInput.turn(quarter, 0, 1, 1), -90, 0, "Turning left must look left");
        near(GyroInput.turn(-quarter, 0, 1, 1), 90, 0, "Turning right must look right");
        // The phone's +y points to the player's left: the screen's top edge
        // coming towards the player is clockwise around it, and the view goes up.
        near(GyroInput.turn(0, -quarter, 1, 1), 0, -90, "Tilting the top edge towards the player must look up");
        // The same movements with the phone upside down and in the other positions.
        near(GyroInput.turn(-quarter, 0, 3, 1), -90, 0, "Left, landscape the other way round");
        near(GyroInput.turn(0, quarter, 3, 1), 0, -90, "Up, landscape the other way round");
        near(GyroInput.turn(0, quarter, 0, 1), -90, 0, "Left, natural position");
        near(GyroInput.turn(quarter, 0, 0, 1), 0, -90, "Up, natural position");
        near(GyroInput.turn(0, -quarter, 2, 1), -90, 0, "Left, natural position upside down");
        // A hand's tremor fades out; a slow deliberate turn keeps its size.
        if (Math.abs(GyroInput.turn(.003f, 0, 1, 1)[0]) > .02f)
            throw new AssertionError("Tremor must fade out");
        near(GyroInput.turn(-.05f, 0, 1, 1), (float)Math.toDegrees(.05), 0, "A slow turn must not be lost");
        // 200 readings a second of a slow turn add up to whole mouse counts.
        List<Integer> moved = new ArrayList<>();
        TouchInput input = new TouchInput((kind, code, x, y) -> { if (kind == 3) moved.add(x); });
        for (int i = 0; i < 200; i++) input.mouse(GyroInput.turn(-quarter / 9, 0, 1, .005f)[0] / .11, 0);
        int total = 0;
        for (int x : moved) total += x;
        if (Math.abs(total - 91) > 1) throw new AssertionError("10 degrees at 0.11 per count must be 91 counts: " + total);
        System.out.println("Gyroscope axes, tremor and slow turns passed");
    }
}
