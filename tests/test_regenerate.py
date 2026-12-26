"""recomp_out regeneration driver: inputs it derives without running Ghidra."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
import regenerate  # noqa: E402


class RegenerateTests(unittest.TestCase):
    def test_modules_match_published_part_layout(self):
        self.assertEqual({k: v[1] for k, v in regenerate.MODULES.items()},
                         {"codsp": 12, "gamex86": 8, "cgamex86": 4, "uix86": 1})
        self.assertEqual(regenerate.MODULES["codsp"][3], 333220)

    def test_export_arguments_come_from_verified_entries(self):
        codsp = regenerate.export_arguments("analysis/recomp_verified_code_entries.json")
        self.assertIn("--discover-data-code-pointers", codsp)
        self.assertEqual(codsp[codsp.index("0x004DC14B") - 1], "--code-entry")
        self.assertIn("0x0040DDD0", codsp)  # snd_restart
        game = regenerate.export_arguments("analysis/recomp_verified_game_entries.json")
        self.assertEqual(game, ["--discover-data-code-pointers", "--code-entry", "0x20035480"])
        self.assertEqual(regenerate.export_arguments(None), ["--discover-data-code-pointers"])

    def test_pinned_codsp_pcode_hash_is_read_from_pcode2c(self):
        pinned = regenerate.pinned_codsp_pcode_sha()
        self.assertRegex(pinned, r"^[0-9a-f]{64}$")

    def test_binaries_are_found_in_root_or_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp)
            (game / "Main").mkdir()
            (game / "CoDSP.exe").write_bytes(b"x")
            (game / "Main" / "uix86.dll").write_bytes(b"y")
            self.assertEqual(regenerate.find_binary(game, "CoDSP.exe"), game / "CoDSP.exe")
            self.assertEqual(regenerate.find_binary(game, "uix86.dll"), game / "Main" / "uix86.dll")
            with self.assertRaises(SystemExit):
                regenerate.find_binary(game, "gamex86.dll")

    def test_instruction_count_reads_only_instruction_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcode = Path(tmp) / "m.pcode"
            pcode.write_text("U 0 swi\nF 4096\nI 4096 1\nP COPY r:0:4 c:1:4\nI 4097 2\n", encoding="utf-8")
            self.assertEqual(regenerate.instruction_count(pcode), 2)

    def _parse(self, *extra):
        captured = {}

        def stop(args):
            captured.update(vars(args))
            raise SystemExit(0)
        import argparse
        real = argparse.ArgumentParser.parse_args
        argparse.ArgumentParser.parse_args = lambda self, argv=None: stop(real(self, argv))
        try:
            with self.assertRaises(SystemExit):
                regenerate.main(["--game-dir", ".", *extra])
        finally:
            argparse.ArgumentParser.parse_args = real
        return captured

    def test_fnlevel_abi_flags_are_the_default(self):
        self.assertTrue(self._parse()["fnlevel_abi_flags"])
        self.assertTrue(self._parse("--fnlevel-abi-flags")["fnlevel_abi_flags"])
        self.assertFalse(self._parse("--no-fnlevel-abi-flags")["fnlevel_abi_flags"])
        self.assertFalse(self._parse()["fnlevel_all"])

    def test_hle_is_the_default_and_can_be_switched_off(self):
        self.assertTrue(self._parse()["hle"])
        self.assertFalse(self._parse("--no-hle")["hle"])
        self.assertIn(0x5061b0, regenerate.hle_registry("codsp"))
        self.assertEqual(regenerate.hle_registry("uix86"), {})

    def test_rep_string_fast_and_unit_calls_are_the_default(self):
        for module, args in regenerate.DEFAULT_PCODE2C_ARGS.items():
            self.assertIn("--rep-string-fast", args, module)
        self.assertTrue(self._parse()["rep_string_fast"])
        self.assertFalse(self._parse("--no-rep-string-fast")["rep_string_fast"])
        self.assertTrue(self._parse()["fnlevel_unit_calls"])
        self.assertTrue(self._parse("--fnlevel-unit-calls")["fnlevel_unit_calls"])
        self.assertFalse(self._parse("--no-fnlevel-unit-calls")["fnlevel_unit_calls"])

    def test_fnlevel_patch_args(self):
        hooks = [a for a in regenerate.DEFAULT_PCODE2C_ARGS["codsp"] if a.startswith("--entry-hook=")]
        self.assertEqual(len(hooks), 7)  # 5 of the 2D aspect, 2 of the static model cache
        self.assertEqual(regenerate.fnlevel_patch_args(regenerate.DEFAULT_PCODE2C_ARGS["codsp"], True, True, None)[-7:],
                         hooks)  # the hooks reach the units of the hooked functions
        for hook in regenerate.SMC_HOOKS:
            self.assertIn(hook, hooks)
        codsp = [a for a in regenerate.DEFAULT_PCODE2C_ARGS["codsp"] if a not in hooks]
        units = Path("u.txt")
        self.assertEqual(regenerate.fnlevel_patch_args(codsp, True, True, None),
                         ["--x87-double-slots", "--x87-vstack-cfg", "--abi-flags", "--rep-string-fast"])
        self.assertEqual(regenerate.fnlevel_patch_args(codsp, False, False, units),
                         ["--x87-double-slots", "--x87-vstack-cfg", "--no-hle", "--rep-string-fast",
                          "--unit-calls", "@u.txt"])
        cgame = regenerate.DEFAULT_PCODE2C_ARGS["uix86"]
        self.assertEqual(regenerate.fnlevel_patch_args(cgame, True, True, units),   # no direct calls: no unit calls
                         ["--x87-double-slots", "--x87-vstack-cfg", "--abi-flags", "--no-direct-calls",
                          "--rep-string-fast"])
        plain = [a for a in codsp if a != "--rep-string-fast"]
        self.assertNotIn("--rep-string-fast", regenerate.fnlevel_patch_args(plain, True, True, None))
        self.assertEqual(regenerate.fnlevel_patch_args(codsp, True, True, units, True)[-3:],
                         ["--unit-calls", "@u.txt", "--indirect-unit-calls"])
        self.assertNotIn("--indirect-unit-calls", regenerate.fnlevel_patch_args(codsp, True, True, None, True))
        self.assertNotIn("--indirect-unit-calls", regenerate.fnlevel_patch_args(cgame, True, True, units, True))
        self.assertEqual(regenerate.fnlevel_patch_args(codsp, True, True, units, True, True)[-4:],
                         ["--unit-calls", "@u.txt", "--indirect-unit-calls", "--thunk-calls"])
        self.assertEqual(regenerate.fnlevel_patch_args(codsp, True, True, units, True, True, chunks=True)[-5:],
                         ["--unit-calls", "@u.txt", "--indirect-unit-calls", "--thunk-calls", "--chunk-calls"])
        self.assertNotIn("--chunk-calls", regenerate.fnlevel_patch_args(codsp, True, True, units, False, True,
                                                                         chunks=True))
        self.assertNotIn("--thunk-calls", regenerate.fnlevel_patch_args(codsp, True, True, units, False, True))
        self.assertNotIn("--thunk-calls", regenerate.fnlevel_patch_args(cgame, True, True, units, True, True))
        no_cfg = [a for a in codsp if a != "--x87-vstack-cfg"]
        self.assertNotIn("--x87-vstack-cfg", regenerate.fnlevel_patch_args(no_cfg, True, True, None))
        noabi = Path("n.txt")
        self.assertEqual(regenerate.fnlevel_patch_args(codsp, True, True, units, True, True, 24, noabi)[-4:],
                         ["--inline-callees", "24", "--abi-exclude", "@n.txt"])
        for args in ((codsp, True, True, None, True, True, 24, noabi), (cgame, True, True, units, True, True, 24, noabi),
                     (codsp, True, True, units, True, True, 0, noabi)):
            self.assertNotIn("--inline-callees", regenerate.fnlevel_patch_args(*args))

    def test_inline_callees_switch(self):
        self.assertEqual(self._parse()["fnlevel_inline_callees"], regenerate.FNLEVEL_INLINE_CALLEES)
        self.assertEqual(self._parse("--fnlevel-inline-callees", "12")["fnlevel_inline_callees"], 12)
        self.assertEqual(self._parse("--no-fnlevel-inline-callees")["fnlevel_inline_callees"], 0)

    def test_thunk_calls_and_x87_cfg_are_the_default(self):
        self.assertTrue(self._parse()["fnlevel_thunk_calls"])
        self.assertFalse(self._parse("--no-fnlevel-thunk-calls")["fnlevel_thunk_calls"])
        for module, args in regenerate.DEFAULT_PCODE2C_ARGS.items():
            self.assertIn("--x87-vstack-cfg", args, module)
            self.assertIn("--x87-status-liveness", args, module)
        self.assertTrue(self._parse()["x87_vstack_cfg"])
        self.assertFalse(self._parse("--no-x87-vstack-cfg")["x87_vstack_cfg"])
        self.assertTrue(self._parse()["x87_status_liveness"])
        self.assertFalse(self._parse("--no-x87-status-liveness")["x87_status_liveness"])

    def test_game_modules_use_their_main_lists_with_direct_calls(self):
        for module, crt in (("gamex86", 0x200747c0), ("cgamex86", 0x3003d850)):
            listing = regenerate.FNLEVEL_FUNCTIONS[module]
            self.assertEqual(listing.name, f"fnlevel_main_{module}.txt")
            units = regenerate.read_hex_list(listing)
            self.assertGreater(len(units), 500, module)
            self.assertEqual(len(units), len(set(units)), module)
            hot = regenerate.read_hex_list(listing.with_name(f"fnlevel_hot_{module}.txt"))
            self.assertTrue(set(hot) <= set(units), module)
            swept = set(regenerate.read_hex_list(listing.with_name(f"fnlevel_all_{module}.txt")))
            self.assertTrue(set(units) <= swept, module)
            # the statically linked CRT only keeps its hot helpers, and those without ABI flags
            crt_units = {u for u in units if int(u, 16) >= crt}
            self.assertTrue(crt_units, module)
            self.assertTrue(crt_units <= set(regenerate.read_hex_list(regenerate.ABI_EXCLUDE)), module)
            self.assertIn("--fast-direct-calls", regenerate.DEFAULT_PCODE2C_ARGS[module], module)
        self.assertNotIn("--fast-direct-calls", regenerate.DEFAULT_PCODE2C_ARGS["uix86"])
        self.assertTrue(self._parse()["cgamex86_direct_calls"])
        self.assertFalse(self._parse("--no-cgamex86-direct-calls")["cgamex86_direct_calls"])

    def test_fnlevel_indirect_calls_are_the_default(self):
        self.assertTrue(self._parse()["fnlevel_indirect_calls"])
        self.assertFalse(self._parse("--no-fnlevel-indirect-calls")["fnlevel_indirect_calls"])

    def test_fnlevel_batches_honour_the_exclusions(self):
        crt = set(regenerate.read_hex_list(regenerate.ABI_EXCLUDE))
        self.assertTrue(crt)
        # flag carriers of the C math functions (abi_flags_check.py --carriers): the 2026-12-22 save-load crash
        self.assertLessEqual({"52e53d", "52e610", "52e62d", "52f8a5", "52f8e8", "20085798", "3004e8d8", "40028588"}, crt)
        with tempfile.TemporaryDirectory() as tmp:
            listing = Path(tmp) / "fnlevel_all_codsp.txt"
            some = sorted(crt)[0]
            listing.write_text(f"401000,{some},402000\n", encoding="utf-8")
            (Path(tmp) / "fnlevel_all_codsp_noabi.txt").write_text("402000\n", encoding="utf-8")
            units, excluded = regenerate.fnlevel_batches("codsp", listing, True, True)
            self.assertEqual(units, ["401000", some, "402000"])
            self.assertIn(some, excluded)
            self.assertIn("402000", excluded)
            self.assertNotIn("401000", excluded)
            _, hot = regenerate.fnlevel_batches("codsp", listing, True, False)
            self.assertNotIn("402000", hot)   # the noabi list belongs to --fnlevel-all only
            _, off = regenerate.fnlevel_batches("codsp", listing, False, True)
            self.assertEqual(off, set(units))

    def test_crt_units_are_default(self):
        self.assertEqual(self._parse()["fnlevel_crt"], [])
        self.assertIsNone(self._parse("--no-fnlevel-crt")["fnlevel_crt"])
        self.assertEqual(self._parse("--fnlevel-crt")["fnlevel_crt"], [])
        self.assertEqual(self._parse("--fnlevel-crt", "codsp")["fnlevel_crt"], ["codsp"])
        self.assertEqual(regenerate.crt_lists(None), {})
        self.assertEqual(regenerate.crt_lists([]), regenerate.FNLEVEL_CRT)
        self.assertEqual(set(regenerate.crt_lists(["gamex86"])), {"gamex86"})
        # sqrt passes ZF between three functions: with ABI flags it takes the NaN path for ordinary numbers
        expected = {"codsp": (11, {"52e610", "52e62d", "52f8e8"}),
                    "gamex86": (18, {"20084540", "2008455d", "20085798"}),
                    "cgamex86": (27, {"3004d690", "3004d6ad", "3004e8d8"})}
        self.assertEqual(set(regenerate.FNLEVEL_CRT), set(expected))
        for module, (count, carriers) in expected.items():
            main, crt = regenerate.FNLEVEL_FUNCTIONS[module], regenerate.FNLEVEL_CRT[module]
            extra = regenerate.read_hex_list(crt)
            self.assertEqual(len(extra), count)
            units, _ = regenerate.fnlevel_batches(module, main, True, False)
            self.assertFalse(set(extra) & set(units))
            with_crt, excluded = regenerate.fnlevel_batches(module, main, True, False, crt)
            self.assertEqual(with_crt, units + extra)
            self.assertEqual(set(extra) & excluded, carriers)

    def test_self_calls_and_pointer_starts_are_default(self):
        codsp = regenerate.DEFAULT_PCODE2C_ARGS["codsp"]
        self.assertTrue(self._parse()["fnlevel_self_calls"])
        self.assertFalse(self._parse("--no-fnlevel-self-calls")["fnlevel_self_calls"])
        self.assertTrue(self._parse()["fnlevel_starts"])
        self.assertFalse(self._parse("--no-fnlevel-starts")["fnlevel_starts"])
        units, target = Path("u.txt"), regenerate.ENGINE_CALLS["gamex86"]
        default = regenerate.fnlevel_patch_args(codsp, True, True, units, True, True, chunks=True)
        both = regenerate.fnlevel_patch_args(codsp, True, True, units, True, True, chunks=True, self_calls=True,
                                             targets=target)
        self.assertEqual([a for a in both if a not in default], [*target, "--self-calls"])
        self.assertEqual([a for a in both if a in default], default)
        plain = [a for a in codsp if a != "--fast-direct-calls"]  # no unit calls: neither option
        self.assertFalse({*target, "--self-calls"} & set(regenerate.fnlevel_patch_args(
            plain, True, True, units, True, True, chunks=True, self_calls=True, targets=target)))
        self.assertNotIn("codsp", regenerate.ENGINE_CALLS)
        self.assertIn("44f040", regenerate.read_hex_list(regenerate.FNLEVEL_STARTS["codsp"]))
        for module, listing in regenerate.FNLEVEL_STARTS.items():
            starts = regenerate.read_hex_list(listing)
            crt = regenerate.FNLEVEL_CRT[module]
            old, _ = regenerate.fnlevel_batches(module, regenerate.FNLEVEL_FUNCTIONS[module], True, False, crt)
            self.assertFalse(set(starts) & set(old))
            new, excluded = regenerate.fnlevel_batches(module, regenerate.FNLEVEL_FUNCTIONS[module], True, False,
                                                       crt, listing)
            self.assertEqual(new, old + starts)
            self.assertFalse(set(starts) & excluded)

    def test_crt_rounding_is_the_default(self):
        self.assertTrue(self._parse()["crt_rounding"])
        self.assertFalse(self._parse("--no-crt-rounding")["crt_rounding"])
        self.assertEqual(set(regenerate.CRT_ROUNDING), set(regenerate.MODULES))
        # the units must be translated from the same p-code as their module
        option = "--x87-rounding-control=" + regenerate.CRT_ROUNDING["codsp"]
        args = regenerate.fnlevel_patch_args(["--fast-direct-calls", option], True, True, None)
        self.assertIn(option, args)

    def test_united_offensive_has_its_own_lists_and_addresses(self):
        uo = regenerate.GAMES['uo']
        self.assertEqual(list(uo.modules), ['coduosp', 'uo_gamex86', 'uo_cgamex86', 'uo_uix86'])
        self.assertFalse(set(uo.modules) & set(regenerate.MODULES))
        abi_exclude = regenerate.read_hex_list(uo.abi_exclude)
        for module in regenerate.UO_UNITS:
            units, excluded = regenerate.fnlevel_batches(module, uo.functions[module], True, False, uo.crt[module],
                                                         uo.starts[module], uo.abi_exclude)
            self.assertEqual(len(units), len(set(units)))
            self.assertEqual(excluded, set(abi_exclude))
            self.assertIn('--fast-direct-calls', uo.pcode2c_args[module])
        self.assertNotIn('--fast-direct-calls', uo.pcode2c_args['uo_uix86'])
        # an `out` instruction: fnlevel.py cannot build it
        self.assertNotIn('49fcf0', regenerate.read_hex_list(uo.functions['coduosp']))
        # hooks name the runtime functions of CoD 1.5 (its videos need none), never its addresses
        hooks = [a.partition('=')[2].split('=') for a in regenerate.UO_HOOKS]
        cod1 = ' '.join(regenerate.DEFAULT_PCODE2C_ARGS['codsp'])
        for address, function in hooks:
            if function != 'codsp_ui_aspect_video':
                self.assertIn(f'={function}', cod1)
            self.assertNotIn(address, cod1)
        # the crosshair of both cgames uses the same runtime functions at its own addresses
        crosshair = [[a.partition('=')[2].split('=') for a in args if a.startswith('--entry-hook=')]
                     for args in (regenerate.DEFAULT_PCODE2C_ARGS['cgamex86'], uo.pcode2c_args['uo_cgamex86'])]
        self.assertEqual(*[[function for _, function in hooks] for hooks in crosshair])
        self.assertEqual(len({address for hooks in crosshair for address, _ in hooks}), 6)

    def test_drop_code_from_removes_functions_and_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcode = Path(tmp) / 'm.pcode'
            pcode.write_text('H header\nF 16 a\nF 64 b\nI 16 1 x\nP one\nI 64 1 y\nP two\nI 32 1 z\nP three\n',
                             encoding='utf-8', newline='')
            regenerate.drop_code_from(pcode, 64)
            self.assertEqual(pcode.read_text(encoding='utf-8'),
                             'H header\nF 16 a\nI 16 1 x\nP one\nI 32 1 z\nP three\n')


if __name__ == "__main__":
    unittest.main()
