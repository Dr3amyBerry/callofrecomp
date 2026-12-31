package org.callofrecomp;
import java.io.*;
import java.nio.file.*;

public final class InstallationTest {
    static void put(Path dir, String... names) throws IOException {
        for (String n : names) { Files.createDirectories(dir.resolve(n).getParent()); Files.write(dir.resolve(n), n.getBytes("UTF-8")); }
    }
    static void check(boolean ok, String what) { if (!ok) throw new AssertionError(what); }
    /** Importing the expansion alone keeps CoD 1, and a new main/ replaces the old one whole. */
    static void merge() throws Exception {
        Path root = Files.createTempDirectory("cod-merge");
        try {
            Path now = root.resolve("now"), in = root.resolve("in");
            put(now, "CoDSP.exe", "gamex86.dll", "cgamex86.dll", "uix86.dll", "main/pak0.pk3", "main/localized_english_pak0.pk3");
            Files.createDirectories(in.resolve("main"));
            check(Installation.empty(in.toFile()), "a folder without game files imports nothing");
            put(in, "uo/pakuo00.pk3");
            check(!Installation.empty(in.toFile()) && !Installation.empty(now.toFile()), "packs or binaries are something");
            put(in, "CoDUOSP.exe", "uo_gamex86.dll", "uo_cgamex86.dll", "uo_uix86.dll", "uo/pakuo00.pk3");
            java.util.List<String> kept = Installation.adopt(now.toFile(), in.toFile());
            check(Game.COD1.present(in.toFile()) && Game.UO.present(in.toFile()), "both games after importing the expansion");
            Installation.giveBack(now.toFile(), in.toFile(), kept);
            check(Game.COD1.present(now.toFile()) && !Game.COD1.present(in.toFile()), "a failed import restores the installation");
            put(in, "main/pak0.pk3", "main/localized_spanish_pak0.pk3");
            Installation.adopt(now.toFile(), in.toFile());
            check(Game.COD1.present(in.toFile()), "CoD 1 binaries kept");
            check(!Files.exists(in.resolve("main/localized_english_pak0.pk3")), "packs of two languages must not mix");
        } finally {
            try (java.util.stream.Stream<Path> paths = Files.walk(root)) {
                for (Path p : (Iterable<Path>)paths.sorted(java.util.Comparator.reverseOrder())::iterator) Files.delete(p);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        Path dir = Files.createTempDirectory("cod-install-check");
        try {
            for (String name : new String[]{"CoDSP.exe", "gamex86.dll", "cgamex86.dll", "uix86.dll"})
                Files.write(dir.resolve(name), new byte[]{1, 2, 3});
            Files.createDirectory(dir.resolve("main"));
            Files.write(dir.resolve("main/pak0.pk3"), new byte[]{4});
            if (Installation.valid(dir.toFile(), Game.COD1)) throw new AssertionError("An incompatible installation must not enable Play");
            if (!Installation.language(dir.toFile()).equals("0")) throw new AssertionError("Unlocalized packs use English index 0");
            Files.write(dir.resolve("main/localized_spanish_pak0.pk3"), new byte[]{4});
            if (!Installation.language(dir.toFile()).equals("4")) throw new AssertionError("Spanish resources need cl_language index 4");
            if (args.length == 1 && !Installation.valid(new File(args[0]), Game.COD1)) throw new AssertionError("The verified local baseline must be accepted");
            if (args.length == 1 && new File(args[0], "CoDUOSP.exe").isFile() && !Installation.valid(new File(args[0]), Game.UO))
                throw new AssertionError("The verified local expansion must be accepted");
            merge();
            System.out.println("Android installation validation passed");
        } finally {
            try (java.util.stream.Stream<Path> paths = Files.walk(dir)) {
                paths.sorted(java.util.Comparator.reverseOrder()).forEach(p -> { try { Files.delete(p); } catch (IOException e) { throw new UncheckedIOException(e); } });
            }
        }
    }
}
