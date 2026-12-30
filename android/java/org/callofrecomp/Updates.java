package org.callofrecomp;

import android.content.Context;
import android.content.SharedPreferences;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Tells when GitHub has a newer release. At most once a day the launcher asks where
 * "releases/latest" points and reads the version from that address; nothing about the player or
 * the phone is sent, nothing is downloaded, and the settings have a switch to turn it off.
 */
final class Updates {
    private Updates() { }
    static final String LATEST = LauncherActivity.PROJECT_URL + "/releases/latest";
    private static final String HOST = "https://github.com/";
    private static final Pattern RELEASE =
        Pattern.compile("https://github\\.com/[^/?#]+/[^/?#]+/releases/tag/v(\\d{1,6}(?:\\.\\d{1,6}){1,3})");
    private static final long DAY = 24L * 60 * 60 * 1000;

    private static SharedPreferences prefs(Context c) { return c.getSharedPreferences("launcher", Context.MODE_PRIVATE); }
    static boolean enabled(Context c) { return prefs(c).getBoolean("updates", true); }
    static void setEnabled(Context c, boolean on) { prefs(c).edit().putBoolean("updates", on).apply(); }
    static boolean due(Context c) { return enabled(c) && due(prefs(c).getLong("updates_checked", 0), System.currentTimeMillis()); }
    static void checked(Context c) { prefs(c).edit().putLong("updates_checked", System.currentTimeMillis()).apply(); }

    /** A clock that went backwards must not silence the check. */
    static boolean due(long last, long now) { return now < last || now - last >= DAY; }

    /** Version of the latest release, or null if it could not be read. Blocks: never on the UI thread. */
    static String latest() {
        String url = LATEST;
        try {
            for (int hop = 0; hop < 3; hop++) {  // a renamed repository answers with one more step
                HttpURLConnection connection = (HttpURLConnection)new URL(url).openConnection();
                try {
                    connection.setRequestMethod("HEAD");
                    connection.setInstanceFollowRedirects(false);
                    connection.setConnectTimeout(8000); connection.setReadTimeout(8000);
                    connection.setRequestProperty("User-Agent", "CallofRecomp");  // the default one names the phone
                    url = connection.getHeaderField("Location");
                } finally { connection.disconnect(); }
                String version = version(url);
                if (version != null) return version;
                if (url == null || !url.startsWith(HOST)) return null;
            }
        } catch (Exception offline) { }
        return null;
    }
    static String version(String releaseUrl) {
        Matcher m = releaseUrl == null ? null : RELEASE.matcher(releaseUrl);
        return m != null && m.matches() ? m.group(1) : null;
    }
    /** Compares by numbers: 0.3.10 is newer than 0.3.9. Anything unreadable is not newer. */
    static boolean newer(String latest, String installed) {
        try {
            String[] a = latest.split("\\."), b = installed.split("\\.");
            for (int i = 0; i < Math.max(a.length, b.length); i++) {
                int x = i < a.length ? Integer.parseInt(a[i]) : 0, y = i < b.length ? Integer.parseInt(b[i]) : 0;
                if (x != y) return x > y;
            }
        } catch (RuntimeException unreadable) { }
        return false;
    }
}
