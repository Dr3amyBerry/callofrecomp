"""Untranslated code finder (tools/recomp/code_gaps.py) on synthetic .text bytes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/recomp"))
import code_gaps  # noqa: E402

LO = 0x401000


class CodeGapsTests(unittest.TestCase):
    def setUp(self):
        text = bytearray(b"\xcc" * 0x100)
        text[0x00:0x07] = b"\xff\x24\x8d" + (LO + 0x20).to_bytes(4, "little")   # jmp [ecx*4+table]
        text[0x10] = text[0x18] = 0xc3                                          # the two cases
        text[0x20:0x28] = (LO + 0x10).to_bytes(4, "little") + (LO + 0x18).to_bytes(4, "little")
        text[0x40] = text[0x60] = 0xc3                                          # functions reached through pointers
        text[0x50:0x55] = b"\x68" + (LO + 0x60).to_bytes(4, "little")           # push offset
        self.text = bytes(text)

    def test_only_untranslated_cases_are_reported(self):
        self.assertEqual(code_gaps.missing_cases(self.text, LO, {LO: 7}), {LO + 0x10, LO + 0x18})
        self.assertEqual(code_gaps.missing_cases(self.text, LO, {LO: 7, LO + 0x10: 1}), {LO + 0x18})

    def test_jump_outside_the_export_is_ignored(self):
        self.assertEqual(code_gaps.missing_cases(self.text, LO, {LO + 0x10: 1}), set())

    def test_pointers_from_data_and_from_exported_code(self):
        data = [(LO + 0x40).to_bytes(4, "little") + (LO + 0x41).to_bytes(4, "little")]
        insns = {LO + 0x50: 5}
        self.assertEqual(code_gaps.missing_pointer_targets(self.text, LO, insns, data), {LO + 0x40, LO + 0x60})
        self.assertEqual(code_gaps.missing_pointer_targets(self.text, LO, {}, data), {LO + 0x40})
        table = {LO: 7}  # the jump table at LO + 0x20 is data, although it follows padding
        self.assertEqual(code_gaps.missing_pointer_targets(self.text, LO, table, []), set())
        insns.update({LO + 0x40: 1, LO + 0x60: 1})
        self.assertEqual(code_gaps.missing_pointer_targets(self.text, LO, insns, data), set())


if __name__ == "__main__":
    unittest.main()
