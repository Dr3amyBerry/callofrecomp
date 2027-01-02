"""United Offensive HLE units: CoD 1.5 bodies with every address moved."""
import dataclasses
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
import hle  # noqa: E402
from hle import codsp, coduosp, cull  # noqa: E402


class MovedBodies(unittest.TestCase):
    def test_no_cod1_address_is_left(self):
        """Every constant inside the image is a kept literal or lies in the unit's code or in UO's data."""
        culls = {u.lo for u in cull.UNITS_UO}  # written for UO: checked by VisibilityBodies
        for lo, unit in hle.registry("coduosp").items():
            for f in () if lo in culls else unit.functions:
                if f.entry - lo >= 0x400:  # also inside another unit: the weighted loop and smodel.py
                    lo = 0x50d150 if f.entry == 0x50d1d7 else f.entry
                self.assertTrue(lo <= f.entry < lo + 0x400, hex(f.entry))
                for a in re.findall(r"\b0x([0-9a-fA-F]+)u?\b", f.body + f.support + f.test_setup):
                    a = int(a, 16)
                    if a in coduosp.IMAGE and a not in (0x1000000, 0x50b826):  # 0x50b826: end of 0x50b790, copied in the loops
                        self.assertTrue(lo <= a < lo + 0x400 or a >= 0x541000, f"{lo:x}: {a:x}")

    def test_an_address_without_translation_is_refused(self):
        with self.assertRaises(KeyError):
            coduosp.moved(codsp.BOX_ON_PLANE_SIDE, 0x429800, 0x42aa90, 0x250, {0x885e40: 0x893480})

    def test_edits_apply_to_the_instructions_that_differ(self):
        units = hle.registry("coduosp")
        skin = units[0x50c670].functions[0]
        self.assertEqual(skin.entry, 0x50c70b)
        self.assertIn("0x54u", skin.body)
        self.assertEqual(skin.body.replace("0x54u", "0x50u"), codsp.SKIN_VERTICES_TAIL.body)
        xform = units[0x50b790].functions[0]
        self.assertIn("HLE_SET(0x8, p)", xform.body)
        self.assertIn("HLE_FPU_IP(0x50b826u)", xform.body)

    def test_bodies_are_units_of_the_translation(self):
        listed = set(re.split(r"[,\s]+", (ROOT / "analysis/fnlevel_main_coduosp.txt").read_text()))
        listed |= set(re.split(r"[,\s]+", (ROOT / "analysis/fnlevel_crt_coduosp.txt").read_text()))
        listed |= set(re.split(r"[,\s]+", (ROOT / "analysis/fnlevel_starts_coduosp.txt").read_text()))
        for lo in hle.registry("coduosp"):
            self.assertIn(f"{lo:x}", listed)
        self.assertTrue(dataclasses.is_dataclass(coduosp.XFORM_POINT_NORMAL))


class VisibilityBodies(unittest.TestCase):
    """cull.py: one body for both games, written with United Offensive's code addresses."""
    CODE = re.compile(r"\b0x([0-9a-f]{6})(?=u?\b)")

    def named(self, units):
        return [int(a, 16) for u in units for f in u.functions for a in self.CODE.findall(f.body)]

    def test_each_game_names_only_its_own_code(self):
        uo, sp = self.named(cull.UNITS_UO), self.named(cull.UNITS_SP)
        self.assertEqual([cull._SP_CODE[a] for a in uo], sp)
        self.assertFalse(set(uo) & set(sp))
        self.assertEqual(len(set(cull._SP_CODE.values())), len(cull._SP_CODE))
        self.assertEqual({u.lo for u in cull.UNITS_SP}, {0x4d8420, 0x4d8280, 0x4d94c0})
        self.assertEqual({u.lo for u in cull.UNITS_UO}, {0x4e3670, 0x4e34d0, 0x4e4720})

    def test_each_game_names_only_its_own_variables(self):
        for units, own, other in (cull.UNITS_UO, cull._UO, cull._SP), (cull.UNITS_SP, cull._SP, cull._UO):
            text = "".join(f.body + f.test_setup for u in units for f in u.functions)
            for name in own:
                self.assertNotIn(other[name], text)
            self.assertNotIn("@", text)


if __name__ == "__main__":
    unittest.main()
