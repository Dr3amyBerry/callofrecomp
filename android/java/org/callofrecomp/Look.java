package org.callofrecomp;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.widget.Button;
import android.widget.TextView;
import java.util.Locale;

/** Colours and shapes shared by the launcher and the settings panel. */
final class Look {
    static final int SAND = Color.rgb(232, 217, 168), MUTED = Color.rgb(160, 164, 140),
        ACCENT = Color.rgb(217, 100, 58), PANEL = Color.rgb(58, 67, 46), CARD = Color.rgb(42, 49, 32),
        EDGE = Color.rgb(62, 72, 48), INK = Color.rgb(34, 40, 26), GOOD = Color.rgb(120, 200, 90),
        WARNING = Color.rgb(230, 170, 60);

    static int dp(Context c, float v) { return Math.round(v * c.getResources().getDisplayMetrics().density); }
    static GradientDrawable rounded(int fill, int radius, int stroke) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill); d.setCornerRadius(radius);
        if (stroke != 0) d.setStroke(2, stroke);
        return d;
    }
    static GradientDrawable background() {
        return new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
            new int[]{Color.rgb(36, 43, 28), Color.rgb(22, 26, 18)});
    }
    /** The same shape, lighting up when it is touched or focused by a controller. */
    static Drawable touchable(Drawable shape) {
        return new RippleDrawable(ColorStateList.valueOf(Color.argb(70, 255, 255, 255)), shape, null);
    }
    static Button button(Context c, String text) {
        Button b = new Button(c);
        b.setText(text); b.setTextColor(Color.WHITE); b.setTextSize(14); b.setAllCaps(false);
        b.setBackground(touchable(rounded(PANEL, dp(c, 12), 0)));
        b.setStateListAnimator(null);
        b.setMinWidth(0); b.setMinimumWidth(0); b.setMinHeight(0); b.setMinimumHeight(0);
        b.setPadding(dp(c, 12), dp(c, 6), dp(c, 12), dp(c, 6));
        return b;
    }
    /** One of several options side by side. */
    static void option(Button b, boolean selected) {
        b.setBackground(touchable(rounded(selected ? SAND : PANEL, dp(b.getContext(), 12), 0)));
        b.setTextColor(selected ? INK : Color.WHITE);
        b.setTypeface(selected ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
    }
    static TextView section(Context c, String text) {
        TextView t = new TextView(c);
        t.setText(text.toUpperCase(Locale.ROOT)); t.setTextColor(SAND); t.setTextSize(12);
        t.setTypeface(Typeface.DEFAULT_BOLD); t.setLetterSpacing(.12f);
        return t;
    }
    private Look() { }
}
