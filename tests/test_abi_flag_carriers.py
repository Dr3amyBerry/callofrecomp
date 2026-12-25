"""abi_flags_check --carriers: functions whose status flags cross a CALL or RET."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
import abi_flags_check  # noqa: E402

ZF, EAX, ESP = ('r', 0x206, 1), ('r', 0, 4), ('r', 0x10, 4)
TMP = ('u', 0x100, 4)


def cmp(a):
    return (a, 1, [('INT_EQUAL', ZF, [EAX, ('c', 5, 4)])])


def call(a, t):
    return (a, 1, [('CALL', None, [('m', t, 4)])])


def je(a, t):
    return (a, 1, [('CBRANCH', None, [('m', t, 4), ZF])])


def ret(a):
    return (a, 1, [('LOAD', TMP, [('c', 0, 4), ESP]), ('RETURN', None, [TMP])])


def nop(a):
    return (a, 1, [('COPY', EAX, [EAX])])


def carriers(*functions):
    insns = sorted(x for f in functions for x in f)
    return set(abi_flags_check.flag_carriers(insns, [f[0][0] for f in functions], {}))


class CarrierTests(unittest.TestCase):
    def test_ordinary_calls_carry_nothing(self):
        self.assertEqual(carriers([call(0x100, 0x200), cmp(0x101), je(0x102, 0x103), ret(0x103)],
                                  [cmp(0x200), je(0x201, 0x202), ret(0x202)]), set())

    def test_flag_returned_to_the_caller(self):
        self.assertEqual(carriers([call(0x100, 0x200), je(0x101, 0x102), ret(0x102)],
                                  [cmp(0x200), ret(0x201)], [cmp(0x300), ret(0x301)]), {0x100, 0x200})

    def test_flag_read_after_a_branch(self):
        """Beyond the straight-line scan of check(): the read is behind a jump."""
        jump = (0x101, 1, [('BRANCH', None, [('m', 0x103, 4)])])
        self.assertEqual(carriers([call(0x100, 0x200), jump, nop(0x102), je(0x103, 0x104), ret(0x104)],
                                  [cmp(0x200), ret(0x201)]), {0x100, 0x200})

    def test_flag_handed_from_one_callee_to_the_next(self):
        """CoDSP sqrt: call 52f8e8 (ZF out), call 52e62d (ZF in); every function passes alone."""
        self.assertEqual(carriers([call(0x100, 0x200), call(0x101, 0x300), ret(0x102)],
                                  [cmp(0x200), ret(0x201)], [je(0x300, 0x301), ret(0x301)]), {0x100, 0x200, 0x300})

    def test_flag_through_a_callee_that_keeps_it(self):
        self.assertEqual(carriers([cmp(0x100), call(0x101, 0x200), je(0x102, 0x103), ret(0x103)],
                                  [nop(0x200), ret(0x201)]), {0x100, 0x200})


if __name__ == "__main__":
    unittest.main()
