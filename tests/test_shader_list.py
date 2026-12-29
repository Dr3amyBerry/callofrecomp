import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/recomp'))
import shader_list as sl


def state(**bits):
    s = bytearray(sl.SIZE)
    for at, value in bits.values():
        s[at] = value
    return bytes(s)


class ShaderListTest(unittest.TestCase):
    def test_shipped_list_is_a_fixed_point(self):
        shipped = sl.raw_states(sl.LIST.read_bytes())
        self.assertEqual(len(set(shipped)), len(shipped))
        self.assertEqual(sl.build(shipped, []), shipped)
        # every lit material can be drawn with any mix of 1..8 lights
        have = set(shipped)
        for s in shipped:
            if sl.is_lit(s):
                for n in range(1, 9):
                    self.assertIn(sl.generic(s, n), have)

    def test_new_mix_adds_no_exact_state(self):
        lit = state(a=(sl.FLAGS, sl.LIT), b=(sl.LIGHTS, 3))
        mix = state(a=(sl.FLAGS, sl.LIT), b=(sl.LIGHTS, 7), c=(sl.SPOT, 5))
        first = sl.build([lit], [])
        self.assertEqual(len(first), 1 + 8)
        self.assertEqual(sl.build(first, [mix]), first)

    def test_archive(self):
        a, b = state(a=(0, 2)), state(a=(0, 34))
        body = b''.join(s + struct.pack('<ii', 7, len(p)) + p for s, p in ((a, b'xy'), (b, b'z')))
        data = sl.SIGN + bytes(39 - len(sl.SIGN)) + struct.pack('<i', 2) + body
        self.assertEqual(sl.states(data), [a, b])
        self.assertRaises(ValueError, sl.states, data + b'?')


if __name__ == '__main__':
    unittest.main()
