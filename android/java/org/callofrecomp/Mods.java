package org.callofrecomp;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Mods of each game: {@code <mods>/<game id>/<name>/}, beside the installation, which
 * never changes. The engine gets the name as fs_game and keeps the mod's saves and
 * settings in a folder of that name inside the game's profile.
 */
final class Mods {
    private static final Pattern MAP = Pattern.compile("maps/([A-Za-z0-9_-]+)\\.bsp", Pattern.CASE_INSENSITIVE);
    /** PC shortcuts of a mod start its missions with one of these. */
    private static final Pattern START = Pattern.compile("\\+\\s*(?:spmap|map|spdevmap|devmap)\\s+([A-Za-z0-9_-]+)", Pattern.CASE_INSENSITIVE);

    static List<String> installed(File folder) {
        List<String> names = new ArrayList<>();
        File[] dirs = folder.listFiles(File::isDirectory);
        if (dirs != null) for (File dir : dirs) if (name(dir.getName()).equals(dir.getName())) names.add(dir.getName());
        names.sort(String.CASE_INSENSITIVE_ORDER);
        return names;
    }
    /** Folder name that the engine accepts as fs_game: one word, and never a folder of the game. */
    static String name(String shown) {
        String clean = shown == null ? "" : shown.trim().replaceAll("[^A-Za-z0-9_-]+", "_").replaceAll("^_+|_+$", "");
        if (clean.length() > 40) clean = clean.substring(0, 40);
        String lower = clean.toLowerCase(Locale.ROOT);
        return clean.isEmpty() || Game.packFolder(lower) || lower.equals("save") ? "mod_" + clean : clean;
    }
    /** What a mod's own folder has at its top level. */
    static boolean content(String name, boolean folder) {
        String lower = name.toLowerCase(Locale.ROOT);
        return folder ? lower.equals("maps") || lower.equals("scripts") || lower.equals("animscripts") : lower.endsWith(".pk3");
    }
    /** PC programs cannot run here and Windows thumbnails are useless; the rest is copied. */
    static boolean copied(String name) {
        return !name.toLowerCase(Locale.ROOT).matches(".*\\.(exe|dll|db|ini)");
    }
    /**
     * Single-player maps of a mod. Those that its PC shortcuts start come first: the
     * others may be tests that its author left behind.
     */
    static List<String> missions(File mod) {
        TreeSet<String> maps = new TreeSet<>(), named = new TreeSet<>();
        File[] files = mod.listFiles();
        if (files != null) for (File file : files) {
            if (!file.getName().toLowerCase(Locale.ROOT).endsWith(".pk3")) continue;
            try { for (String entry : MissionIntro.entries(file)) add(maps, entry); }
            catch (IOException damaged) { }  // the game skips it too
        }
        String[] loose = new File(mod, "maps").list();
        if (loose != null) for (String file : loose) add(maps, "maps/" + file);
        shortcuts(mod, 2, named);
        named.retainAll(maps);
        maps.removeAll(named);
        List<String> all = new ArrayList<>(named);
        all.addAll(maps);
        return all;
    }
    private static void add(TreeSet<String> maps, String entry) {
        Matcher m = MAP.matcher(entry.replace('\\', '/'));
        if (m.matches()) maps.add(m.group(1).toLowerCase(Locale.ROOT));
    }
    private static void shortcuts(File dir, int depth, TreeSet<String> named) {
        File[] files = dir.listFiles();
        if (files == null) return;
        for (File file : files) {
            if (file.isDirectory()) { if (depth > 0) shortcuts(file, depth - 1, named); continue; }
            if (!file.getName().toLowerCase(Locale.ROOT).matches(".*\\.(lnk|bat|cmd)") || file.length() > 65536) continue;
            try {
                // .lnk arguments are UTF-16: without its zero bytes it reads like the rest
                String text = new String(Files.readAllBytes(file.toPath()), StandardCharsets.ISO_8859_1).replace("\0", "");
                for (Matcher m = START.matcher(text); m.find(); ) named.add(m.group(1).toLowerCase(Locale.ROOT));
            } catch (IOException unreadable) { }
        }
    }
    /** For the log: {@code .pk3} files of a folder that are not the game's own, one line. */
    static String extraPacks(File dir) {
        String[] names = dir.list((d, n) -> n.toLowerCase(Locale.ROOT).endsWith(".pk3")
            && !n.toLowerCase(Locale.ROOT).matches("(localized_[a-z]+_)?pak(uo)?[0-9ab]{1,2}\\.pk3"));
        if (names == null || names.length == 0) return "none";
        Arrays.sort(names);
        return String.join(" ", names);
    }
    private Mods() { }
}
