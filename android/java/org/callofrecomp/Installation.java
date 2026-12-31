package org.callofrecomp;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

final class Installation {
    static String language(File dir) {
        File main = new File(dir, "main");
        String preferred = Locale.getDefault().getLanguage();
        // cl_language takes numeric indices from the verified original table:
        // analysis/localization_searchpath.md (VA 0x00564B08), not language names.
        String[][] languages = {{"es", "spanish", "4"}, {"fr", "french", "1"}, {"de", "german", "2"},
            {"it", "italian", "3"}, {"en", "english", "0"}};
        for (String[] entry : languages)
            if (entry[0].equals(preferred) && new File(main, "localized_" + entry[1] + "_pak0.pk3").isFile()) return entry[2];
        for (String[] entry : languages)
            if (new File(main, "localized_" + entry[1] + "_pak0.pk3").isFile()) return entry[2];
        return "0";
    }
    static boolean hasPacks(File dir) {
        File[] packs = dir.listFiles((f, n) -> n.toLowerCase(Locale.ROOT).endsWith(".pk3"));
        return packs != null && packs.length > 0;
    }
    /** The exact supported binaries of {@code game} and its .pk3 folders are in {@code dir}. */
    static boolean valid(File dir, Game game) {
        if (!game.present(dir)) return false;
        for (String[] entry : game.binaries) {
            try (FileInputStream in = new FileInputStream(new File(dir, entry[0]))) {
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                byte[] buffer = new byte[65536]; int count;
                while ((count = in.read(buffer)) != -1) digest.update(buffer, 0, count);
                StringBuilder hash = new StringBuilder();
                for (byte b : digest.digest()) hash.append(String.format(Locale.ROOT, "%02x", b & 255));
                if (!hash.toString().equals(entry[1])) return false;
            } catch (Exception e) { return false; }
        }
        return true;
    }
    /**
     * Completes an import with what it does not bring: the binaries or .pk3
     * folder of a game that {@code stage} lacks move there from the current
     * installation, so importing only the expansion keeps CoD 1 and the other way
     * round. A folder that the import brings replaces the old one whole (packs of
     * another language never mix). Returns what was moved, for {@link #giveBack}.
     */
    static List<String> adopt(File current, File stage) throws IOException {
        List<String> moved = new ArrayList<>();
        for (Game game : Game.values()) {
            boolean own = false;
            for (String[] b : game.binaries) own |= new File(stage, b[0]).exists();
            if (!own) for (String[] b : game.binaries) move(current, stage, b[0], moved);
            if (!hasPacks(new File(stage, game.packs))) move(current, stage, game.packs, moved);
        }
        return moved;
    }
    static void giveBack(File current, File stage, List<String> moved) {
        for (String name : moved) new File(stage, name).renameTo(new File(current, name));
    }
    private static void move(File from, File to, String name, List<String> moved) throws IOException {
        File source = new File(from, name), target = new File(to, name);
        if (!source.exists()) return;
        if (target.isDirectory()) target.delete();  // empty folder of the import
        if (!source.renameTo(target)) {
            giveBack(from, to, moved);
            throw new IOException(name);
        }
        moved.add(name);
    }
    /** Nothing of any game was imported: without this, {@link #adopt} would pass the current files off as new. */
    static boolean empty(File stage) {
        for (Game game : Game.values()) {
            for (String[] b : game.binaries) if (new File(stage, b[0]).exists()) return false;
            if (hasPacks(new File(stage, game.packs))) return false;
        }
        return true;
    }
    /** That site republishes the game files in a folder that carries its name. */
    static boolean fromApkVision(String... names) {
        for (String name : names) if (name != null && name.toLowerCase(Locale.ROOT).contains("apkvision")) return true;
        return false;
    }
}
