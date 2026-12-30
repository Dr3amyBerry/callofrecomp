package org.callofrecomp;

public final class UpdatesTest {
    private static void check(boolean ok, String what) { if (!ok) throw new AssertionError(what); }
    public static void main(String[] args) {
        String tag = LauncherActivity.PROJECT_URL + "/releases/tag/";
        check("0.3.2".equals(Updates.version(tag + "v0.3.2")), "release address");
        for (String bad : new String[]{null, "", tag, tag + "v", tag + "v0.3.2/x", tag + "beta", tag + "v1",
                "https://github.com/login", "http://github.com/a/b/releases/tag/v9.9.9",
                "https://github.com.evil.org/a/b/releases/tag/v9.9.9", "https://evil.org/?https://github.com/a/b/releases/tag/v9.9.9"})
            check(Updates.version(bad) == null, "must be ignored: " + bad);
        check(Updates.newer("0.3.2", "0.3.1") && Updates.newer("0.3.10", "0.3.9") && Updates.newer("1.0", "0.9.9")
            && Updates.newer("0.3.1.1", "0.3.1"), "newer");
        check(!Updates.newer("0.3.1", "0.3.1") && !Updates.newer("0.3.0", "0.3.1") && !Updates.newer("0.3", "0.3.0"), "not newer");
        check(!Updates.newer(null, "0.3.1") && !Updates.newer("0.3.2", "?") && !Updates.newer("x", "0.3.1"), "unreadable");
        long day = 24L * 60 * 60 * 1000, now = 1_800_000_000_000L;
        check(Updates.due(0, now) && Updates.due(now - day, now) && !Updates.due(now - day + 1, now) && Updates.due(now + 1, now), "once a day");

        check(Installation.fromApkVision("primary:Download/Call of Duty Deluxe Edition - apkvision.org"), "their folder");
        check(Installation.fromApkVision("primary:Call-of-Duty-APKVision/Call of Duty"), "inside their folder");
        check(Installation.fromApkVision("msd:12", "Call of Duty - ApkVision.org"), "by its shown name");
        check(!Installation.fromApkVision("primary:Games/Call of Duty Deluxe Edition", null, "Call of Duty"), "own copy");
        if (args.length > 0) System.out.println("latest on GitHub: " + Updates.latest());
        System.out.println("UpdatesTest OK");
    }
}
