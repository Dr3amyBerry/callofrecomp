package org.callofrecomp;

import java.io.File;
import java.util.Locale;

/**
 * The games of the app. Both live in one PC installation folder and share its
 * main/ packs; each one has its own native engine library and its own profile
 * (saves, settings, log).
 */
enum Game {
    COD1("cod1", "Call of Duty", "main", "main", "profile", new String[][]{
        {"CoDSP.exe", "c755c7da411c87039ade462a2299402c3c4ca5c4fc4f1ae5cea6e25b05c69f47"},
        {"gamex86.dll", "27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577"},
        {"cgamex86.dll", "6e51c61f3780654cbaecdef149810ccf3ab665aaeafa5ae75a13f714abc0f29b"},
        {"uix86.dll", "dd0738043c287a923357afe53bf2084fda8dd121ece20fcd57828bf5d8c68a4e"}}),
    UO("uo", "United Offensive", "mainuo", "uo", "profile-uo", new String[][]{
        {"CoDUOSP.exe", "c17e57c060f08ef65d7cddea738cced61ab7ccb6d98df95fe185b1ab8aa7e325"},
        {"uo_gamex86.dll", "9fd3665ba2b67426bfd76df673d7e6575e237224bd5e86c4b979a4287bbeb32e"},
        {"uo_cgamex86.dll", "38f65a0dfb63b69b2029524c8a7445256bf6281bd338213c4cedff17b30e4e9b"},
        {"uo_uix86.dll", "dd1c36329c30a89baea4c119a8f19f0d58d52fdc81bc45df2b429d5530959513"}});

    /** Stable id (preferences, intents). */
    final String id;
    final String title;
    /** Native library (lib*.so) with this game's engine. */
    final String library;
    /** Folder of its own .pk3 files. The expansion also needs main/. */
    final String packs;
    /** Profile folder inside the app's private files. */
    final String profile;
    /** {file name, SHA-256} of the supported binaries. */
    final String[][] binaries;

    Game(String id, String title, String library, String packs, String profile, String[][] binaries) {
        this.id = id; this.title = title; this.library = library; this.packs = packs;
        this.profile = profile; this.binaries = binaries;
    }

    /** Text of a touch button; other recompilations built on these classes rename some. */
    String label(String action, String normal) { return normal; }

    static Game of(String id) {
        for (Game g : values()) if (g.id.equals(id)) return g;
        return COD1;
    }

    /** Canonical name of a supported binary, or null (PC file names ignore case). */
    static String binary(String name) {
        for (Game g : values()) for (String[] b : g.binaries) if (b[0].equalsIgnoreCase(name)) return b[0];
        return null;
    }

    /** True for "main" and "uo", the only folders that are imported. */
    static boolean packFolder(String name) {
        for (Game g : values()) if (g.packs.equals(name.toLowerCase(Locale.ROOT))) return true;
        return false;
    }

    /** All its files are in {@code dir} (names only; Installation.valid checks the hashes). */
    boolean present(File dir) {
        for (String[] b : binaries) if (!new File(dir, b[0]).isFile()) return false;
        return Installation.hasPacks(new File(dir, packs)) && Installation.hasPacks(new File(dir, "main"));
    }
}
