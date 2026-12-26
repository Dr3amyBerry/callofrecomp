package org.callofrecomp;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.drawable.ClipDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * The loading screen shown over the game while the engine starts or loads a
 * map: original artwork only (the app's helmet mark), symmetric around the
 * centre. GameActivity sets the phase text, the bar and the percentage.
 */
final class LoadingScreen extends FrameLayout {
    /** Package of the resource table: stays the same when the APK is built with another app id. */
    static final String RESOURCES = "org.callofrecomp";
    static final int ACCENT = Color.rgb(201, 180, 110);      // khaki
    private static final int TEXT = Color.rgb(232, 226, 204);
    private static final int MUTED = Color.rgb(184, 176, 138);

    final TextView title, subtitle, percent;
    final ProgressBar bar;

    LoadingScreen(Context context) {
        super(context);
        DisplayMetrics m = getResources().getDisplayMetrics();
        float dp = m.density;
        setClickable(true);

        // Radial vignette: lighter olive in the middle, near black at the edges.
        GradientDrawable background = new GradientDrawable();
        background.setGradientType(GradientDrawable.RADIAL_GRADIENT);
        background.setColors(new int[]{Color.rgb(46, 52, 36), Color.rgb(24, 27, 19), Color.rgb(9, 10, 7)});
        background.setGradientRadius(0.62f * Math.max(m.widthPixels, m.heightPixels));
        background.setGradientCenter(0.5f, 0.5f);
        setBackground(background);

        LinearLayout column = new LinearLayout(context);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setGravity(Gravity.CENTER_HORIZONTAL);

        int markId = getResources().getIdentifier("ic_launcher_foreground", "drawable", RESOURCES);
        if (markId != 0) {
            ImageView mark = new ImageView(context);
            mark.setImageResource(markId);
            int size = (int) (112 * dp);
            column.addView(mark, new LinearLayout.LayoutParams(size, size));
        }

        column.addView(ornament(context, dp), new LinearLayout.LayoutParams(-2, -2));

        title = new TextView(context);
        title.setTextColor(TEXT);
        title.setTextSize(17);
        title.setAllCaps(true);
        title.setLetterSpacing(0.16f);
        title.setGravity(Gravity.CENTER);
        title.setShadowLayer(6, 0, 2, Color.argb(160, 0, 0, 0));
        LinearLayout.LayoutParams titleParams = new LinearLayout.LayoutParams(-2, -2);
        titleParams.topMargin = (int) (14 * dp);
        column.addView(title, titleParams);

        // Mission place and date (the game's own intro text), empty until known.
        subtitle = new TextView(context);
        subtitle.setTextColor(MUTED);
        subtitle.setTextSize(13);
        subtitle.setLetterSpacing(0.05f);
        subtitle.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams subtitleParams = new LinearLayout.LayoutParams(-2, -2);
        subtitleParams.topMargin = (int) (4 * dp);
        column.addView(subtitle, subtitleParams);

        bar = new ProgressBar(context, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setIndeterminate(true);
        bar.setProgressDrawable(barDrawable(dp));
        bar.setIndeterminateTintList(ColorStateList.valueOf(ACCENT));
        int barWidth = (int) Math.min(360 * dp, 0.5f * Math.max(m.widthPixels, m.heightPixels));
        LinearLayout.LayoutParams barParams = new LinearLayout.LayoutParams(barWidth, (int) (6 * dp));
        barParams.topMargin = (int) (16 * dp);
        column.addView(bar, barParams);

        percent = new TextView(context);
        percent.setTextColor(MUTED);
        percent.setTextSize(14);
        percent.setLetterSpacing(0.08f);
        percent.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams percentParams = new LinearLayout.LayoutParams(barWidth, -2);
        percentParams.topMargin = (int) (8 * dp);
        column.addView(percent, percentParams);

        addView(column, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));

        TextView footer = new TextView(context);
        footer.setText("CallofRecomp");
        footer.setTextColor(Color.argb(110, 232, 226, 204));
        footer.setTextSize(12);
        footer.setLetterSpacing(0.3f);
        footer.setAllCaps(true);
        FrameLayout.LayoutParams footerParams = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        footerParams.bottomMargin = (int) (20 * dp);
        addView(footer, footerParams);
    }

    /** line — star — line, symmetric. */
    private static View ornament(Context context, float dp) {
        LinearLayout row = new LinearLayout(context);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        int lineWidth = (int) (64 * dp), lineHeight = Math.max(1, (int) (1.5f * dp));
        row.addView(line(context, GradientDrawable.Orientation.LEFT_RIGHT), new LinearLayout.LayoutParams(lineWidth, lineHeight));
        TextView star = new TextView(context);
        star.setText("★");
        star.setTextColor(ACCENT);
        star.setTextSize(14);
        star.setPadding((int) (10 * dp), 0, (int) (10 * dp), 0);
        row.addView(star, new LinearLayout.LayoutParams(-2, -2));
        row.addView(line(context, GradientDrawable.Orientation.RIGHT_LEFT), new LinearLayout.LayoutParams(lineWidth, lineHeight));
        return row;
    }

    /** A thin line that fades out away from the star. */
    private static View line(Context context, GradientDrawable.Orientation towardStar) {
        View v = new View(context);
        v.setBackground(new GradientDrawable(towardStar, new int[]{Color.argb(0, 201, 180, 110), ACCENT}));
        return v;
    }

    /** Rounded dark track with a rounded khaki fill. */
    private static Drawable barDrawable(float dp) {
        float radius = 3 * dp;
        GradientDrawable track = new GradientDrawable();
        track.setColor(Color.argb(170, 0, 0, 0));
        track.setStroke(Math.max(1, (int) dp), Color.argb(90, 201, 180, 110));
        track.setCornerRadius(radius);
        GradientDrawable fill = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
            new int[]{Color.rgb(150, 132, 72), ACCENT});
        fill.setCornerRadius(radius);
        LayerDrawable layers = new LayerDrawable(new Drawable[]{track, new ClipDrawable(fill, Gravity.START, ClipDrawable.HORIZONTAL)});
        layers.setId(0, android.R.id.background);
        layers.setId(1, android.R.id.progress);
        return layers;
    }
}
