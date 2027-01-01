package org.callofrecomp;
import com.ast.retrotouch.RetroTouchControl;
import java.util.List;

public final class TouchLayoutsTest {
    private static RetroTouchControl find(List<RetroTouchControl> all, String id) {
        for (RetroTouchControl c : all) if (c.getId().equals(id)) return c;
        return null;
    }
    public static void main(String[] args) {
        List<RetroTouchControl> cod = TouchLayouts.original(Game.COD1).getControls(), uo = TouchLayouts.original(Game.UO).getControls();
        if (find(cod, "sprint_button") != null || find(uo, "sprint_button") == null)
            throw new AssertionError("Only United Offensive sprints");
        java.util.ArrayList<RetroTouchControl> mine = new java.util.ArrayList<>(cod);
        mine.removeIf(c -> c.getId().equals("fire_button") || c.getId().equals("lean_left_button"));
        mine.add(RetroTouchControl.button("fire_button", "fire", "FIRE", .5f, .4f, .3f));
        List<RetroTouchControl> result = TouchLayouts.translated(mine, uo, Game.UO);
        if (find(result, "fire_button").getX() != .5f || find(result, "lean_left_button") != null)
            throw new AssertionError("Moved and removed buttons must be copied");
        if (find(result, "sprint_button") == null || result.size() != mine.size() + 1)
            throw new AssertionError("United Offensive must keep its sprint button");
        result = TouchLayouts.translated(result, cod, Game.COD1);
        if (find(result, "sprint_button") != null || result.size() != mine.size())
            throw new AssertionError("CoD 1 must not get the sprint button");
        System.out.println("Touch layouts between games passed");
    }
}
