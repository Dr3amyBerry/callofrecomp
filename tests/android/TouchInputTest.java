package org.callofrecomp;
import java.util.ArrayList;
import java.util.List;

public final class TouchInputTest {
    public static void main(String[] args) {
        List<String> events = new ArrayList<>();
        TouchInput input = new TouchInput((kind, code, x, y) -> events.add(kind+":"+code+":"+x+":"+y));
        input.action("fire", true);
        input.move(-1, -1);
        input.action("reload", true);
        input.releaseAll();
        if (!events.contains("2:1:0:0") || !events.contains("1:4:0:0")
                || !events.contains("1:26:0:0") || !events.contains("1:21:0:0"))
            throw new AssertionError("Hiding controls must release fire, movement and reload together");
        events.clear();
        input.move(1, 0);
        input.move(-1, 0);
        if (!events.equals(java.util.Arrays.asList("1:7:1:0", "1:7:0:0", "1:4:1:0")))
            throw new AssertionError("Changing stick direction must release the previous direction before pressing the next");
        input.releaseAll(); events.clear();
        input.action("aim", true); input.action("aim", true);
        input.action("aim", false); input.action("aim", false);
        if (!events.equals(java.util.Arrays.asList("2:3:1:0", "2:3:0:0")))
            throw new AssertionError("Duplicate action notifications must not leave aiming held");
        // AIM sends MOUSE2. CoD 1.5 has no "toggleads" command anywhere in
        // CoDSP.exe or its DLLs; its original MOUSE2 default is "toggle cl_run".
        if (!TouchInput.BINDINGS.contains("bind MOUSE2 \"toggle cl_run\"\n")
                || TouchInput.BINDINGS.contains("toggleads"))
            throw new AssertionError("AIM must use the CoD 1.5 aim-down-the-sight command");
        events.clear(); input.action("unknown", true);
        if (!events.isEmpty()) throw new AssertionError("Unregistered actions must not inject keys");
        for (int i = 0; i < 100; i++) input.look(.25f / 720, -.25f / 720);
        int totalX = 0, totalY = 0;
        for (String event : events) {
            String[] fields = event.split(":");
            totalX += Integer.parseInt(fields[2]); totalY += Integer.parseInt(fields[3]);
        }
        if (totalX != 25 || totalY != -25)
            throw new AssertionError("Slow look must accumulate subpixel movement without losing distance");
        events.clear(); input.look(.25f / 720, .25f / 720); input.releaseAll();
        events.clear(); input.look(.25f / 720, .25f / 720);
        if (!events.isEmpty()) throw new AssertionError("Hiding controls must discard fractional look remainder");
        input.action("prone", true); input.action("lean_left", true);
        input.action("lean_right", true); input.action("objectives", true);
        input.releaseAll();
        for (int code : new int[]{224, 20, 8, 43}) {
            if (!events.contains("1:"+code+":1:0") || !events.contains("1:"+code+":0:0"))
                throw new AssertionError("Training stance, lean and objectives must be usable and cancellable");
        }
        events.clear();
        input.action("fire_small", true); input.action("fire", true); input.action("fire_small", false);
        if (!events.equals(java.util.Arrays.asList("2:1:1:0"))) throw new AssertionError("One fire button must not release the other");
        input.action("fire", false); input.action("fire_small", true); input.releaseAll();
        input.action("fire", true); input.action("fire", false);
        if (!events.equals(java.util.Arrays.asList("2:1:1:0", "2:1:0:0", "2:1:1:0", "2:1:0:0", "4:1:0:0", "2:1:1:0", "2:1:0:0")))
            throw new AssertionError("Both fire buttons must fire on their own and leave nothing held");
        input.setStanceModes(1, 2); events.clear();
        input.action("crouch", true); input.action("crouch", false);
        input.action("prone", true); input.releaseAll();
        if (!events.subList(0, 4).equals(java.util.Arrays.asList("1:58:1:0", "1:58:0:0", "1:61:1:0", "1:61:0:0"))
                || !TouchInput.BINDINGS.contains("bind F1 \"togglecrouch\"") || !TouchInput.BINDINGS.contains("bind F4 \"+prone\""))
            throw new AssertionError("Stance modes must use the keys of their commands");
        System.out.println("Touch action cancellation and stick transitions passed");
    }
}
