package org.callofrecomp;

import java.io.File;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Place and date of a mission for the loading screen, read from the player's
 * own installation (localizedstrings/LANG/introscreen.str inside the
 * localized_LANG_pak*.pk3 files, the text the game shows when a mission
 * starts), so it is the official wording in the installed language. Maps
 * without an intro text (continuations, intros, credits) return null. No game
 * text is packaged in the app.
 */
final class MissionIntro {
    private MissionIntro() { }

    private static final Pattern TOKEN = Pattern.compile("(REFERENCE|LANG_[A-Z]+)\\s+(?:\"([^\"]*)\"|(\\S+))");
    private static final String[] ENTRIES = {"introscreen.str", "gmi_introscreen.str", "gmi_introscreen_foy.str"};
    private static Map<String, String> strings;  // KEY -> text, loaded once per process

    /** {place, date} for {@code map}, or null. Blocking (reads the .pk3s): call off the UI thread. */
    static synchronized String[] placeAndDate(File originals, String languageIndex, String map) {
        if (map == null || map.isEmpty()) return null;
        if (strings == null) strings = load(originals, languageName(languageIndex));
        String key = map.toUpperCase(Locale.ROOT);
        String place = strings.get(key + "_PLACE"), date = strings.get(key + "_DATE");
        android.util.Log.i("CallofRecompIntro", map + ": " + strings.size() + " strings, place=" + place);
        return place == null ? null : new String[]{place, date};
    }

    private static String languageName(String index) {
        switch (index == null ? "0" : index) {
            case "1": return "french";
            case "2": return "german";
            case "3": return "italian";
            case "4": return "spanish";
            default: return "english";
        }
    }

    private static Map<String, String> load(File originals, String language) {
        Map<String, String> out = new HashMap<>();
        List<File> paks = new ArrayList<>();
        for (Game game : Game.values()) {  // map names are unique across the games
            File[] files = new File(originals, game.packs).listFiles((dir, name) ->
                name.startsWith("localized_" + language + "_pak") && name.endsWith(".pk3"));
            if (files == null) continue;
            java.util.Arrays.sort(files);  // later paks override earlier ones, as in the game's search path
            Collections.addAll(paks, files);
        }
        if (paks.isEmpty()) {
            android.util.Log.w("CallofRecompIntro", "no localized paks for " + language + " in " + originals);
            return out;
        }
        String langToken = "LANG_" + language.toUpperCase(Locale.ROOT);
        Charset cp1252 = Charset.isSupported("windows-1252") ? Charset.forName("windows-1252")
                                                              : Charset.forName("ISO-8859-1");
        for (File pak : paks) {
            try {
                for (String file : ENTRIES) {
                    byte[] data = readEntry(pak, "localizedstrings/" + language + "/" + file);
                    if (data != null) parse(new String(data, cp1252), langToken, out);
                }
            } catch (Exception e) {
                android.util.Log.w("CallofRecompIntro", "cannot read " + pak + ": " + e);
            }
        }
        return out;
    }

    private static void parse(String text, String langToken, Map<String, String> out) {
        Matcher m = TOKEN.matcher(text);
        String key = null, english = null, local = null;
        while (m.find()) {
            String tag = m.group(1), value = m.group(2) != null ? m.group(2) : m.group(3);
            if (tag.equals("REFERENCE")) {
                store(out, key, english, local);
                key = value; english = local = null;
            } else if (tag.equals("LANG_ENGLISH")) english = value;
            else if (tag.equals(langToken)) local = value;
        }
        store(out, key, english, local);
    }

    private static void store(Map<String, String> out, String key, String english, String local) {
        if (key == null) return;
        String text = local != null && !local.equals("#same") ? local : english;
        if (text != null && !text.isEmpty()) out.put(key, text);
    }

    /**
     * One entry of a .pk3 (zip). java.util.zip.ZipFile is not used: recent
     * Android rejects zips with duplicate entry names, and the game's .pk3s
     * have them (repeated directory entries). Reads the central directory,
     * then the local header, and inflates raw deflate (or copies stored data).
     */
    static byte[] readEntry(File pak, String name) throws java.io.IOException, java.util.zip.DataFormatException {
        try (java.io.RandomAccessFile f = new java.io.RandomAccessFile(pak, "r")) {
            byte[] cd = directory(f);
            if (cd == null) return null;
            byte[] wanted = name.getBytes(java.nio.charset.StandardCharsets.ISO_8859_1);
            int at = 0;
            while (at + 46 <= cd.length) {
                if (le32(cd, at) != 0x02014b50) return null;
                int method = le16(cd, at + 10);
                long compSize = le32(cd, at + 20) & 0xffffffffL, size = le32(cd, at + 24) & 0xffffffffL;
                int nameLen = le16(cd, at + 28), extraLen = le16(cd, at + 30), commentLen = le16(cd, at + 32);
                long local = le32(cd, at + 42) & 0xffffffffL;
                if (nameLen == wanted.length && regionMatches(cd, at + 46, wanted)) {
                    if (size > 16 << 20 || compSize > 16 << 20) return null;
                    byte[] header = new byte[30];
                    f.seek(local);
                    f.readFully(header);
                    if (le32(header, 0) != 0x04034b50) return null;
                    f.seek(local + 30 + le16(header, 26) + le16(header, 28));
                    byte[] raw = new byte[(int) compSize];
                    f.readFully(raw);
                    if (method == 0) return raw;
                    if (method != 8) return null;
                    java.util.zip.Inflater inflater = new java.util.zip.Inflater(true);
                    try {
                        inflater.setInput(raw);
                        byte[] plain = new byte[(int) size];
                        int done = 0;
                        while (done < plain.length && !inflater.finished()) {
                            int n = inflater.inflate(plain, done, plain.length - done);
                            if (n == 0 && (inflater.needsInput() || inflater.needsDictionary())) break;
                            done += n;
                        }
                        return done == plain.length ? plain : null;
                    } finally {
                        inflater.end();
                    }
                }
                at += 46 + nameLen + extraLen + commentLen;
            }
            return null;
        }
    }

    /** The central directory of a .pk3, or null if it is damaged. */
    private static byte[] directory(java.io.RandomAccessFile f) throws java.io.IOException {
        long length = f.length();
        int tailSize = (int) Math.min(length, 65536 + 22);
        byte[] tail = new byte[tailSize];
        f.seek(length - tailSize);
        f.readFully(tail);
        int eocd = -1;
        for (int i = tailSize - 22; i >= 0; i--)
            if (le32(tail, i) == 0x06054b50) { eocd = i; break; }
        if (eocd < 0) return null;
        long cdSize = le32(tail, eocd + 12) & 0xffffffffL, cdOffset = le32(tail, eocd + 16) & 0xffffffffL;
        if (cdSize > 64L << 20 || cdOffset + cdSize > length) return null;
        byte[] cd = new byte[(int) cdSize];
        f.seek(cdOffset);
        f.readFully(cd);
        return cd;
    }

    /** Names of everything in a .pk3; empty if it is damaged. */
    static List<String> entries(File pak) throws java.io.IOException {
        List<String> names = new ArrayList<>();
        try (java.io.RandomAccessFile f = new java.io.RandomAccessFile(pak, "r")) {
            byte[] cd = directory(f);
            for (int at = 0; cd != null && at + 46 <= cd.length && le32(cd, at) == 0x02014b50; ) {
                int nameLen = le16(cd, at + 28);
                if (at + 46 + nameLen > cd.length) break;
                names.add(new String(cd, at + 46, nameLen, java.nio.charset.StandardCharsets.ISO_8859_1));
                at += 46 + nameLen + le16(cd, at + 30) + le16(cd, at + 32);
            }
        }
        return names;
    }

    private static boolean regionMatches(byte[] data, int offset, byte[] wanted) {
        for (int i = 0; i < wanted.length; i++)
            if (Character.toLowerCase((char) (data[offset + i] & 0xff)) != Character.toLowerCase((char) (wanted[i] & 0xff)))
                return false;
        return true;
    }

    private static int le16(byte[] b, int i) { return (b[i] & 0xff) | (b[i + 1] & 0xff) << 8; }

    private static int le32(byte[] b, int i) { return le16(b, i) | le16(b, i + 2) << 16; }
}
