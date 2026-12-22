"""pcode2c --entry-hook: a runtime C call at every entry of one instruction."""
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
sys.path.insert(0, str(ROOT / "tests"))
import pcode2c  # noqa: E402
from test_module_flag_liveness import build_program, find_cc  # noqa: E402

PE = SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=0x400000,
                     size_of_image=0x400000, entry_rva=0)
HOOK = "hk_entry"
CALL = f"{HOOK}(R, MEM);"


def reg(off):
    return ("r", off, 4)


def m(addr, size=4):
    return ("m", addr, size)


# 0x300 calls 0x304 (other chunk) with r10 = 7; the hook stores 3 * r10 at
# guest 0x100, the callee loads it into r18, and the caller copies r18 to
# r14 and leaves the module. Entering at 0x304 directly is a dispatcher entry.
PROGRAM = [
    (0x300, 1, [("COPY", reg(0x10), [("c", 7, 4)]), ("COPY", reg(0x44), [("c", 0x301, 4)]),
                ("CALL", None, [m(0x304)])]),
    (0x301, 1, [("COPY", reg(0x14), [reg(0x18)])]),
    (0x302, 1, [("BRANCH", None, [m(0x7000)])]),
    (0x303, 1, [("COPY", reg(0x1c), [("c", 1, 4)])]),
    (0x304, 1, [("COPY", reg(0x18), [m(0x100)]), ("RETURN", None, [reg(0x44)])]),
]

OPTION_SETS = [
    {},
    {"fast_entry_chunks": "all", "function_entries": [0x300, 0x304]},
    {"fast_entry_chunks": "all", "function_entries": [0x300, 0x304], "fast_direct_calls": True},
    {"fast_entry_chunks": "all", "function_entries": [0x300, 0x304], "fast_direct_calls": True,
     "fast_entry_locals": True},
    {"fast_entry_chunks": "all", "function_entries": [0x300, 0x304], "fast_direct_calls": True,
     "fast_entry_locals": True, "x87_virtual_stack": True, "x87_value_cache": True},
    {"shared_spaces": True},
]


def generate(insns, ident, hooks, options):
    options = dict(options)
    separate = not options.pop("shared_spaces", False)
    parts, _, unsupported = pcode2c.generate(insns, {}, PE, "T.exe", ident, separate_spaces=separate,
                                             entry_hooks=hooks, **options)
    return parts[0], unsupported


class EntryHookTextTests(unittest.TestCase):
    def setUp(self):
        self.saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4

    def tearDown(self):
        pcode2c.CHUNK = self.saved

    def test_no_hooks_is_byte_identical(self):
        rng = random.Random(3)
        programs = [PROGRAM] + [build_program(rng) for _ in range(4)]
        for insns in programs:
            for options in OPTION_SETS:
                if "function_entries" in options:
                    options = dict(options, function_entries=[insns[0][0]])
                base, _ = generate(insns, "t", None, options)
                empty, _ = generate(insns, "t", {}, options)
                self.assertEqual(base, empty)
                self.assertNotIn(HOOK, base)

    def test_hook_follows_the_label_in_every_translation(self):
        for options in OPTION_SETS:
            src, _ = generate(PROGRAM, "t", {0x304: HOOK}, options)
            lines = src.splitlines()
            labels = [i for i, l in enumerate(lines) if l == "L_304:"]
            self.assertTrue(labels, options)
            for i in labels:
                self.assertIn(CALL, lines[i + 1], options)
            self.assertEqual(src.count(CALL), len(labels), options)
            fast = "fast_entry_chunks" in options
            self.assertEqual(len(labels), 2 if fast else 1, options)
            if options.get("shared_spaces"):
                self.assertNotIn("__asm__", lines[labels[0] + 1])
            else:
                self.assertIn(pcode2c.BARRIER + f" {CALL} " + pcode2c.BARRIER, lines[labels[0] + 1])
            if options.get("fast_entry_locals"):
                tail = src[src.index("t_chunk_1_fast_spaces("):]
                hook_line = next(l for l in tail.splitlines() if CALL in l)
                before, after = hook_line.split(CALL)
                self.assertIn("Lr", src[src.index("t_chunk_1_fast_spaces("):])
                self.assertNotIn("/*@", hook_line)
                # registers kept in locals are written back first, reloaded after
                self.assertIn("memcpy(guest_regs+0x18,Lr+0x18,", before)
                self.assertIn("memcpy(Lr+0x18,guest_regs+0x18,", after)

    def test_locals_promotion_still_happens_with_a_hook(self):
        options = dict(OPTION_SETS[3])
        stats_plain, stats_hook = {}, {}
        pcode2c.generate(PROGRAM, {}, PE, "T.exe", "t", stats=stats_plain, **options)
        pcode2c.generate(PROGRAM, {}, PE, "T.exe", "t", stats=stats_hook,
                         entry_hooks={0x304: HOOK}, **options)
        self.assertEqual(stats_plain["fast_locals"], stats_hook["fast_locals"])
        self.assertEqual(stats_plain["direct_calls"], stats_hook["direct_calls"])

    def test_bad_specs_are_refused(self):
        self.assertEqual(pcode2c.parse_entry_hooks(["0x4cd300=a_b", "4cd540=c"]),
                         {0x4cd300: "a_b", 0x4cd540: "c"})
        for bad in (["4cd300"], ["4cd300=1x"], ["zz=f"], ["4cd300=f", "0x4cd300=g"]):
            with self.assertRaises(ValueError):
                pcode2c.parse_entry_hooks(bad)
        with self.assertRaises(ValueError):
            pcode2c.generate(PROGRAM, {}, PE, "T.exe", "t", entry_hooks={0x305: HOOK})


DRIVER = r"""
#include "recomp_rt.h"
#include <stdio.h>
#include <stdlib.h>
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss; int recomp_depth;
static int hits; static uint32_t seen;
void hk_entry(uint8_t *regs, uint8_t *mem) {
  uint32_t v; memcpy(&v, regs + 0x10, 4); seen = v; hits++;
  v *= 3; memcpy(mem + 0x100, &v, 4);
}
void t_chunk_0(void); void t_chunk_1(void);
static void run(uint32_t pc) {
  PC = pc;
  for (int step = 0; step < 100; step++) {
    recomp_miss = 0;
    if (PC >= 0x300 && PC < 0x304) t_chunk_0();
    else if (PC >= 0x304 && PC < 0x305) t_chunk_1();
    else return;
  }
}
int main(void) {
  MEM = calloc(1, 1u << 16);
  run(0x300);
  uint32_t r14; memcpy(&r14, R + 0x14, 4);
  if (hits != 1 || seen != 7 || r14 != 21) { printf("call: hits=%d seen=%u r14=%u\n", hits, seen, r14); return 1; }
  memset(R, 0, sizeof R); memset(MEM, 0, 1u << 16);
  uint32_t v = 5; memcpy(R + 0x10, &v, 4); v = 0x7000; memcpy(R + 0x44, &v, 4);
  run(0x304);
  uint32_t r18; memcpy(&r18, R + 0x18, 4);
  if (hits != 2 || seen != 5 || r18 != 15) { printf("entry: hits=%d seen=%u r18=%u\n", hits, seen, r18); return 1; }
  puts("ok");
  return 0;
}
"""


class EntryHookCompiledTests(unittest.TestCase):
    def test_hook_runs_once_per_entry_and_sees_current_state(self):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4
        try:
            with tempfile.TemporaryDirectory() as directory:
                for k, options in enumerate(OPTION_SETS):
                    src, unsupported = generate(PROGRAM, "t", {0x304: HOOK}, options)
                    self.assertFalse(unsupported)
                    source = Path(directory) / f"h{k}.c"
                    source.write_text(src + DRIVER)
                    exe = Path(directory) / f"h{k}.exe"
                    for opt in ("-O0", "-O2"):
                        p = subprocess.run([cc, opt, "-I" + str(ROOT / "tools/recomp"), str(source),
                                            "-lm", "-o", str(exe)], capture_output=True, text=True,
                                           timeout=120)
                        self.assertEqual(p.returncode, 0, p.stderr[:2000])
                        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
                        self.assertEqual(q.returncode, 0, f"{options} {opt}: {q.stdout} {q.stderr[:500]}")
        finally:
            pcode2c.CHUNK = saved


if __name__ == "__main__":
    unittest.main()
