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
        self.assertEqual(regenerate.MODULES["codsp"][3], 333208)

    def test_export_arguments_come_from_verified_entries(self):
        codsp = regenerate.export_arguments("analysis/recomp_verified_code_entries.json")
        self.assertIn("--discover-data-code-pointers", codsp)
        self.assertEqual(codsp[codsp.index("0x004DC14B") - 1], "--code-entry")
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


if __name__ == "__main__":
    unittest.main()
