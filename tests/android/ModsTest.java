package org.callofrecomp;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.zip.*;

public final class ModsTest {
    static void check(boolean ok, String what) { if (!ok) throw new AssertionError(what); }
    static void pack(Path file, String... entries) throws IOException {
        try (ZipOutputStream zip = new ZipOutputStream(Files.newOutputStream(file))) {
            for (String e : entries) { zip.putNextEntry(new ZipEntry(e)); zip.write(7); zip.closeEntry(); }
        }
    }
    public static void main(String[] args) throws Exception {
        check(Mods.name("Sand Storm (final)").equals("Sand_Storm_final"), "a mod name is one word");
        check(Mods.name("main").equals("mod_main") && Mods.name("UO").equals("mod_UO") && Mods.name(null).equals("mod_"), "never a folder of the game");
        check(!Mods.name("../x").contains(".") && Mods.name("../x").equals("x"), "no way out of the folder");
        check(Mods.content("a.PK3", false) && Mods.content("maps", true) && !Mods.content("maps", false) && !Mods.content("Manual", true), "mod content");
        check(!Mods.copied("gamex86.DLL") && !Mods.copied("Thumbs.db") && Mods.copied("a.lnk") && Mods.copied("x.gsc"), "copied files");
        Path root = Files.createTempDirectory("cod-mods");
        try {
            Path mod = Files.createDirectories(root.resolve("Storm"));
            Files.createDirectories(mod.resolve("maps/mp"));
            Files.createDirectories(mod.resolve("Call of Duty"));
            pack(mod.resolve("a.pk3"), "maps/glass.bsp", "maps/Sand2.bsp", "maps/mp/mp_x.bsp", "sound/maps/no.bsp", "maps/sand2.gsc");
            Files.write(mod.resolve("broken.pk3"), new byte[]{'P', 'K', 1, 2, 3});
            Files.write(mod.resolve("maps/sand1.bsp"), new byte[1]);
            Files.write(mod.resolve("Call of Duty/Level 2.lnk"), "\1\2CoDSP.exe +set fs_game Storm +spmap sand2\0".getBytes(StandardCharsets.UTF_16LE));
            check(Mods.missions(mod.toFile()).equals(Arrays.asList("sand2", "glass", "sand1")), "missions " + Mods.missions(mod.toFile()));
            check(Mods.installed(root.toFile()).equals(Arrays.asList("Storm")) && Mods.installed(new File(root.toFile(), "none")).isEmpty(), "installed");
            pack(mod.resolve("pak0.pk3"), "x"); pack(mod.resolve("localized_english_pak0.pk3"), "x");
            check(Mods.extraPacks(mod.toFile()).equals("a.pk3 broken.pk3"), "extra packs " + Mods.extraPacks(mod.toFile()));
        } finally {
            try (java.util.stream.Stream<Path> paths = Files.walk(root)) {
                for (Path p : (Iterable<Path>)paths.sorted(Comparator.reverseOrder())::iterator) Files.delete(p);
            }
        }
        if (args.length == 1) System.out.println(Mods.missions(new File(args[0])) + " | " + Mods.extraPacks(new File(args[0])));
        System.out.println("mods passed");
    }
}
