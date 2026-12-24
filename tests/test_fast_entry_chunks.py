"""Fast entry chunks: same instruction text, dispatch only at real entries."""
import random
import re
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
from test_module_flag_liveness import HARNESS, build_program, find_cc  # noqa: E402

PE = SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=0x400000,
                     size_of_image=0x400000, entry_rva=0)
CASE = re.compile(r"^  case 0x([0-9a-f]+)u:", re.M)


def m(addr):
    return ("m", addr, 4)


def reg(off):
    return ("r", off, 4)


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        self.saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4

    def tearDown(self):
        pcode2c.CHUNK = self.saved

    def test_only_externally_reachable_addresses_are_entries(self):
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [
            (0x100, 1, plain),                              # function entry
            (0x101, 1, [("CALL", None, [m(0x106)])]),        # call into next chunk
            (0x102, 1, plain),                              # return site
            (0x103, 1, [("BRANCH", None, [m(0x101)])]),      # intra-chunk jump
            (0x104, 1, plain),                              # leader after JMP: indirect target
            (0x105, 1, plain),                              # straight-line body
            (0x106, 1, plain),                              # cross-chunk call target
            (0x107, 1, [("RETURN", None, [reg(0x44)])]),
        ]
        entries = pcode2c.entry_points(insns, function_entries=[0x100])
        self.assertEqual(entries, {0x100, 0x102, 0x104, 0x106})

    def test_jump_table_cases_reached_by_fallthrough_are_entries(self):
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [
            (0x300, 1, [("BRANCHIND", None, [reg(0x0)])]),   # switch dispatch
            (0x301, 1, [("CBRANCH", None, [m(0x303), reg(0x20a)])]),  # case 0
            (0x302, 1, plain),                               # case 1, also fallthrough
            (0x303, 1, [("RETURN", None, [reg(0x44)])]),     # case 2, also a branch target
        ]
        without = pcode2c.entry_points(insns)
        self.assertNotIn(0x302, without)
        self.assertNotIn(0x303, without)
        entries = pcode2c.entry_points(insns, function_entries=[0x300])
        self.assertTrue({0x301, 0x302, 0x303} <= entries)

    @staticmethod
    def switch_module():
        """Two switches `jmp [reg*4 + table]` with back-to-back tables in a fake PE image."""
        import struct

        def switch(table):
            return [("INT_MULT", ("u", 0x100, 4), [reg(0x0), ("c", 4, 4)]),
                    ("INT_ADD", ("u", 0x200, 4), [("c", table, 4), ("u", 0x100, 4)]),
                    ("LOAD", ("u", 0x300, 4), [("c", 0x1a1, 4), ("u", 0x200, 4)]),
                    ("BRANCHIND", None, [("u", 0x300, 4)])]
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [
            (0x1000, 7, switch(0x2000)),
            (0x1007, 1, plain),                                       # case 0
            (0x1008, 1, plain),                                       # case 1: only fallthrough
            (0x1009, 1, [("CBRANCH", None, [m(0x100b), reg(0x20a)])]),
            (0x100a, 1, plain),                                       # leader, not a case
            (0x100b, 1, [("RETURN", None, [reg(0x44)])]),             # case 2
            (0x100c, 7, switch(0x200c)),
            (0x1013, 1, [("RETURN", None, [reg(0x44)])]),
        ]
        image = bytearray(0x3000)
        struct.pack_into("<3I", image, 0x2000, 0x1007, 0x1008, 0x100b)
        struct.pack_into("<2I", image, 0x200c, 0x100b, 0x90909090)

        def rva_to_offset(rva):
            if rva >= len(image):
                raise ValueError(rva)
            return rva
        pe = SimpleNamespace(data=bytes(image), image_base=0, size_of_image=len(image), rva_to_offset=rva_to_offset,
                             imports=lambda: [], exports=lambda: [], entry_rva=0x1000)
        return insns, pe

    def test_jump_tables_read_from_the_image(self):
        insns, pe = self.switch_module()
        # the first table ends where the second starts, the second at a non-instruction
        self.assertEqual(pcode2c.jump_tables(insns, pe), {0x1000: [0x1007, 0x1008, 0x100b], 0x100c: [0x100b]})
        self.assertEqual(pcode2c.jump_tables(insns, PE), {})   # no image bytes

    def test_case_reached_only_by_fallthrough_is_an_entry_with_the_table(self):
        pcode2c.CHUNK = 1500
        insns, pe = self.switch_module()
        without = pcode2c.entry_points(insns, function_entries=[0x1000])
        self.assertNotIn(0x1008, without)          # no p-code rule sees it
        self.assertIn(0x100a, without)             # leader rule
        entries = pcode2c.entry_points(insns, function_entries=[0x1000], pe=pe)
        self.assertEqual(entries, {0x1000, 0x1007, 0x1008, 0x100b, 0x100c, 0x1013})   # no leader 0x100a
        insns[6] = (0x100c, 7, [("BRANCHIND", None, [reg(0x0)])])   # unknown target: leader rule again
        entries = pcode2c.entry_points(insns, function_entries=[0x1000], pe=pe)
        self.assertEqual(entries, {0x1000, 0x1007, 0x1008, 0x100b, 0x100c, 0x1013, 0x100a})

    def test_fast_chunk_dispatches_fallthrough_case(self):
        pcode2c.CHUNK = 1500
        insns, pe = self.switch_module()
        parts, _, _ = pcode2c.generate(insns, {}, pe, "T.exe", "t", fast_entry_chunks="all",
                                       function_entries=[0x1000])
        fast = parts[0].split("static void t_chunk_0_fast_spaces(")[1]
        self.assertIn("case 0x1008u:", fast)

    def test_fallthrough_across_chunk_boundary_is_an_entry(self):
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [(0x200 + k, 1, plain) for k in range(6)]
        self.assertEqual(pcode2c.entry_points(insns), {0x200, 0x204})

    def test_fast_copy_keeps_slow_chunk_and_routes_unknown_pcs_to_it(self):
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [(0x300 + k, 1, plain) for k in range(4)]
        stats = {}
        parts, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "t", fast_entry_chunks="all",
                                       function_entries=[0x300], stats=stats)
        src = parts[0]
        self.assertIn("static void t_chunk_0_spaces(", src)
        self.assertIn("static void t_chunk_0_fast_spaces(", src)
        self.assertIn("default: t_chunk_0_spaces(guest_regs, guest_mem); return;", src)
        self.assertIn("void t_chunk_0(void) { t_chunk_0_fast_spaces(R, MEM); }", src)
        self.assertEqual(src.count("void t_chunk_0(void)"), 1)
        fast = src[src.index("t_chunk_0_fast_spaces("):]
        self.assertEqual(CASE.findall(fast), ["300"])
        self.assertEqual(stats, {"fast_chunks": 1, "fast_entries": 1, "fast_instructions": 4})

    def test_locals_copy_in_touched_and_flush_written_bytes(self):
        insns = [
            (0x300, 1, [("COPY", reg(0x10), [reg(0x14)])]),
            (0x301, 1, [("COPY", ("r", 0x200, 1), [("c", 1, 1)])]),
            (0x302, 1, [("BRANCH", None, [m(0x500)])]),
        ]
        stats = {}
        parts, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "t", fast_entry_chunks="all",
                                       function_entries=[0x300], stats=stats, fast_entry_locals=True)
        fast = parts[0][parts[0].index("t_chunk_0_fast_spaces("):]
        self.assertEqual(stats["fast_locals"], 1)
        self.assertIn("uint8_t Lr[513];", fast)
        self.assertIn("memcpy(Lr+0x10,guest_regs+0x10,8);", fast)   # EAX..: 0x10-0x17 read/written
        self.assertIn("memcpy(Lr+0x200,guest_regs+0x200,1);", fast)
        self.assertIn("L_fast_exit: memcpy(guest_regs+0x10,Lr+0x10,4); memcpy(guest_regs+0x200,Lr+0x200,1); return;", fast)
        self.assertIn("default: goto L_fast_slow;", fast)
        self.assertNotIn("(guest_regs+0x", fast.split("L_fast_exit:")[0].split("memcpy(Lr+0x200")[1])

    def test_locals_limit_keeps_higher_offsets_in_memory(self):
        insns = [
            (0x300, 1, [("COPY", reg(0x10), [reg(0x14)])]),
            (0x301, 1, [("COPY", ("r", 0x200, 1), [("c", 1, 1)])]),
            (0x302, 1, [("BRANCH", None, [m(0x500)])]),
        ]
        parts, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "t", fast_entry_chunks="all",
                                       function_entries=[0x300], fast_entry_locals=True,
                                       fast_entry_locals_max=0x100)
        fast = parts[0][parts[0].index("t_chunk_0_fast_spaces("):]
        self.assertIn("uint8_t Lr[24];", fast)
        self.assertIn("wr(Lr+0x10,4,rd(Lr+0x14,4));", fast)
        self.assertIn("wr(guest_regs+0x200,1,", fast)
        self.assertIn("L_fast_exit: memcpy(guest_regs+0x10,Lr+0x10,4); return;", fast)

    def test_direct_call_continues_at_return_address(self):
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [
            (0x300, 1, [("CALL", None, [m(0x304)])]),   # call into chunk 1
            (0x301, 1, plain),                          # return site in chunk 0
            (0x302, 1, [("RETURN", None, [reg(0x44)])]),
            (0x303, 1, plain),
            (0x304, 1, [("RETURN", None, [reg(0x44)])]),
        ]
        stats = {}
        parts, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "t", fast_entry_chunks="all",
                                       function_entries=[0x300, 0x304], stats=stats,
                                       fast_direct_calls=True)
        src = parts[0]
        fast = src[src.index("t_chunk_0_fast_spaces("):]
        self.assertEqual(stats["direct_calls"], 1)
        self.assertIn("extern void t_chunk_1(void); recomp_depth++; recomp_miss = 0; /*@flush*/ " + pcode2c.BARRIER + " t_chunk_1(); " + pcode2c.BARRIER + " "
                      "/*@reload*/ recomp_depth--; if (PC == 0x301u) { recomp_miss = 0; goto L_301; } "
                      "recomp_miss = 0; } return;", fast)
        slow = src[src.index("t_chunk_0_spaces("):src.index("t_chunk_0_fast_spaces(")]
        self.assertNotIn("t_chunk_1();", slow)

    def test_chunk_with_unsupported_op_is_wrapped_only_with_fast_entries(self):
        plain = [("COPY", reg(0x10), [("c", 1, 4)])]
        insns = [(0x300, 1, plain), (0x301, 1, [("CALLOTHER", None, [("c", 0, 4)])]),
                 (0x302, 1, plain), (0x303, 1, plain)]
        default, _, unsupported = pcode2c.generate(insns, {0: "swi"}, PE, "T.exe", "t")
        self.assertTrue(unsupported)
        self.assertNotIn("t_chunk_0_spaces(", default[0])
        fast, _, _ = pcode2c.generate(insns, {0: "swi"}, PE, "T.exe", "t", fast_entry_chunks="all",
                                      function_entries=[0x300])
        self.assertIn("static void t_chunk_0_fast_spaces(", fast[0])
        self.assertIn('unsupported("swi");', fast[0])

    def test_default_output_is_unchanged(self):
        rng = random.Random(7)
        insns = build_program(rng)
        base, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "b")
        again, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "b", fast_entry_chunks=None)
        self.assertEqual(base, again)
        self.assertNotIn("_fast_spaces", base[0])


class CompiledDifferentialTests(unittest.TestCase):
    def test_random_programs_match_complete_dispatch(self):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4
        pruned = total = 0
        try:
            with tempfile.TemporaryDirectory() as directory:
                for seed in range(8):
                    rng = random.Random(1000 + seed)
                    insns = build_program(rng)
                    sources = []
                    for ident, fast in (("bas", None), ("can", "all")):
                        parts, _, unsupported = pcode2c.generate(
                            insns, {}, PE, "T.exe", ident, parts=1, fast_entry_chunks=fast,
                            function_entries=[insns[0][0]],
                            fast_entry_locals=fast is not None and seed % 2 == 1)
                        self.assertFalse(unsupported)
                        sources.append(parts[0])
                    fast_src = sources[1]
                    if seed % 2 == 1:
                        self.assertIn(" uint8_t Lr[", fast_src)
                    fast_cases = sum(len(CASE.findall(chunk.split("_fast_spaces(", 1)[1].split("#undef GR")[0]))
                                     for chunk in fast_src.split("static void can_chunk_")[1:]
                                     if "_fast_spaces(" in chunk.split("\n", 1)[0])
                    pruned += len(insns) - fast_cases
                    total += len(insns)
                    count = len(insns)
                    n = (count + 3) // 4
                    decls = "".join(f"void {i}_chunk_{k}(void);" for i in ("bas", "can") for k in range(n))
                    starts = [insns[k * 4][0] for k in range(n)]
                    ends = [insns[min(k * 4 + 3, count - 1)][0] + 1 for k in range(n)]
                    harness = HARNESS % dict(
                        decls=decls, n=n, count=count, first=insns[0][0], trials=1500,
                        base=",".join(f"bas_chunk_{k}" for k in range(n)),
                        cand=",".join(f"can_chunk_{k}" for k in range(n)),
                        starts=",".join(f"{s}u" for s in starts),
                        ends=",".join(f"{e}u" for e in ends))
                    source = Path(directory) / f"f{seed}.c"
                    source.write_text("\n".join(sources) + harness)
                    exe = Path(directory) / f"f{seed}.exe"
                    for opt in ("-O0", "-O2"):
                        p = subprocess.run([cc, opt, "-I" + str(ROOT / "tools/recomp"), str(source),
                                            "-lm", "-o", str(exe)], capture_output=True, text=True,
                                           timeout=120)
                        self.assertEqual(p.returncode, 0, p.stderr[:2000])
                        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
                        self.assertEqual(q.returncode, 0, f"seed {seed} {opt}: {q.stderr[:500]}")
        finally:
            pcode2c.CHUNK = saved
        self.assertGreater(pruned, total // 5, "random programs never pruned dispatch entries")

    def test_combines_with_x87_virtual_stack_and_value_cache(self):
        import test_x87_virtual_stack as x87
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 8
        try:
            with tempfile.TemporaryDirectory() as directory:
                for seed in range(8):
                    insns = x87.build_program(random.Random(seed))
                    sources = []
                    for ident, fast in (("bas", None), ("can", "all")):
                        parts, _, unsupported = pcode2c.generate(
                            insns, {}, PE, "T.exe", ident, parts=1, x87_virtual_stack=True,
                            x87_value_cache=True, fast_entry_chunks=fast,
                            function_entries=[insns[0][0]],
                            fast_entry_locals=fast is not None and seed % 2 == 1,
                            fast_entry_locals_max=0x300 if seed % 4 == 3 else None)
                        self.assertFalse(unsupported)
                        sources.append(parts[0])
                    self.assertIn("_fast_spaces(", sources[1])
                    if seed % 2 == 1:
                        self.assertIn(" uint8_t Lr[", sources[1])
                    count = len(insns)
                    n = (count + 7) // 8
                    decls = "".join(f"void {i}_chunk_{k}(void);" for i in ("bas", "can") for k in range(n))
                    starts = [insns[k * 8][0] for k in range(n)]
                    ends = [insns[min(k * 8 + 7, count - 1)][0] + 1 for k in range(n)]
                    harness = x87.HARNESS % dict(
                        decls=decls, n=n, count=count, first=insns[0][0], trials=2000,
                        base=",".join(f"bas_chunk_{k}" for k in range(n)),
                        cand=",".join(f"can_chunk_{k}" for k in range(n)),
                        starts=",".join(f"{s}u" for s in starts),
                        ends=",".join(f"{e}u" for e in ends))
                    source = Path(directory) / f"v{seed}.c"
                    source.write_text("\n".join(sources) + harness)
                    exe = Path(directory) / f"v{seed}.exe"
                    for opt, strict in (("-O0", ["-DSTRICT"]), ("-O2", [])):
                        p = subprocess.run([cc, opt, *strict, "-I" + str(ROOT / "tools/recomp"), str(source),
                                            "-lm", "-o", str(exe)], capture_output=True, text=True,
                                           timeout=120)
                        self.assertEqual(p.returncode, 0, p.stderr[:2000])
                        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
                        self.assertEqual(q.returncode, 0, f"seed {seed} {opt}: {q.stdout} {q.stderr[:500]}")
        finally:
            pcode2c.CHUNK = saved

    def test_direct_calls_match_dispatched_calls(self):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        harness = HARNESS.replace("uint32_t PC; int recomp_miss;", "uint32_t PC; int recomp_miss; int recomp_depth;")
        harness = harness.replace("return mismatched || compared < trials / 4 ? 1 : 0;",
                                  "return mismatched || compared < 40 ? 1 : 0;")
        harness = harness.replace("if (recomp_miss) return 0;",
                                  "if (recomp_miss && PC >= starts[found] && PC < ends[found]) return 0;")
        harness = harness.replace("      memcpy(R, init, sizeof R);",
                                  "      if (which && cap0) { capped++; continue; }\n      memcpy(R, init, sizeof R);")
        harness = harness.replace("int hit = run(which ? cand_fn : base_fn, 60);",
                                  "int hit = run(which ? cand_fn : base_fn, which ? 1000000 : 3000);")
        self.assertNotEqual(harness, HARNESS)
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4
        made = 0
        try:
            with tempfile.TemporaryDirectory() as directory:
                for seed in range(8):
                    insns = [(addr, length, [o for op in ops for o in (
                        ([("COPY", reg(0x44), [("c", addr + length, 4)])] if op[0] == "CALL" else []) + [op])])
                        for addr, length, ops in build_program(random.Random(1000 + seed))]
                    stats = {}
                    sources = []
                    for ident, fast in (("bas", None), ("can", "all")):
                        parts, _, unsupported = pcode2c.generate(
                            insns, {}, PE, "T.exe", ident, parts=1, fast_entry_chunks=fast,
                            function_entries=[insns[0][0]], stats=stats,
                            fast_direct_calls=fast is not None,
                            fast_entry_locals=fast is not None and seed % 2 == 1,
                            fast_entry_locals_max=0x30 if seed % 4 == 3 else None)
                        self.assertFalse(unsupported)
                        sources.append(parts[0])
                    made += stats.get("direct_calls", 0)
                    count = len(insns)
                    n = (count + 3) // 4
                    decls = "".join(f"void {i}_chunk_{k}(void);" for i in ("bas", "can") for k in range(n))
                    starts = [insns[k * 4][0] for k in range(n)]
                    ends = [insns[min(k * 4 + 3, count - 1)][0] + 1 for k in range(n)]
                    text = harness % dict(
                        decls=decls, n=n, count=count, first=insns[0][0], trials=1500,
                        base=",".join(f"bas_chunk_{k}" for k in range(n)),
                        cand=",".join(f"can_chunk_{k}" for k in range(n)),
                        starts=",".join(f"{s}u" for s in starts),
                        ends=",".join(f"{e}u" for e in ends))
                    source = Path(directory) / f"c{seed}.c"
                    source.write_text("\n".join(sources) + text)
                    exe = Path(directory) / f"c{seed}.exe"
                    for opt in ("-O0", "-O2"):
                        p = subprocess.run([cc, opt, "-I" + str(ROOT / "tools/recomp"), str(source),
                                            "-lm", "-o", str(exe)], capture_output=True, text=True,
                                           timeout=120)
                        self.assertEqual(p.returncode, 0, p.stderr[:2000])
                        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
                        self.assertEqual(q.returncode, 0, f"seed {seed} {opt}: {q.stdout} {q.stderr[:500]}")
        finally:
            pcode2c.CHUNK = saved
        self.assertGreater(made, 4, "random programs produced too few direct calls")

    def test_locals_flush_before_and_reload_after_a_direct_call(self):
        insns = [
            (0x300, 1, [("COPY", reg(0x10), [("c", 7, 4)]), ("CALL", None, [m(0x304)])]),
            (0x301, 1, [("COPY", reg(0x14), [reg(0x10)])]),
            (0x302, 1, [("RETURN", None, [reg(0x44)])]),
            (0x303, 1, [("COPY", reg(0x18), [("c", 1, 4)])]),
            (0x304, 1, [("RETURN", None, [reg(0x44)])]),
        ]
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4
        try:
            parts, _, _ = pcode2c.generate(insns, {}, PE, "T.exe", "t", fast_entry_chunks="all",
                                           function_entries=[0x300, 0x304], fast_direct_calls=True,
                                           fast_entry_locals=True)
        finally:
            pcode2c.CHUNK = saved
        fast = parts[0][parts[0].index("t_chunk_0_fast_spaces("):]
        call = fast[fast.index("recomp_miss = 0;"):fast.index("recomp_depth--;")]
        self.assertIn("memcpy(guest_regs+0x10,Lr+0x10,", call.split("t_chunk_1();")[0])
        self.assertIn("memcpy(Lr+0x10,guest_regs+0x10,", call.split("t_chunk_1();")[1])
        self.assertNotIn("/*@", fast)

    def test_direct_calls_return_to_caller_like_the_dispatcher(self):
        """Structured call/return programs: every CALL comes back (one to an unexpected PC)."""
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        harness = HARNESS.replace("uint32_t PC; int recomp_miss;", "uint32_t PC; int recomp_miss; int recomp_depth;")
        harness = harness.replace("if (recomp_miss) return 0;",
                                  "if (recomp_miss && PC >= starts[found] && PC < ends[found]) return 0;")

        def program(rng):
            regs = [0x10, 0x18, 0x20, 0x28]
            alu = lambda: [("INT_ADD", reg(rng.choice(regs)), [reg(rng.choice(regs)), ("c", rng.randint(1, 9), 4)])]
            funcs = [0x1100 + 0x10 * j for j in range(3)]
            main, addr = [], 0x1000
            for k in range(6):
                target = rng.choice(funcs)
                main.append((addr, 1, [("COPY", reg(0x44), [("c", addr + 1, 4)]), ("CALL", None, [m(target)])]))
                main.append((addr + 1, 1, alu()))
                addr += 2
            while len(main) % 4 != 3:
                main.append((addr, 1, alu())); addr += 1
            main.append((addr, 1, [("BRANCH", None, [m(0x7000)])]))
            body = []
            for j, f in enumerate(funcs):
                body += [(f, 1, alu()), (f + 1, 1, alu()), (f + 2, 1, alu())]
                if j == 2:   # returns one instruction past the expected address
                    body.append((f + 3, 1, [("INT_ADD", reg(0x44), [reg(0x44), ("c", 1, 4)]),
                                            ("RETURN", None, [reg(0x44)])]))
                else:
                    body.append((f + 3, 1, [("RETURN", None, [reg(0x44)])]))
            return main + body
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 4
        try:
            with tempfile.TemporaryDirectory() as directory:
                for seed in range(6):
                    insns = program(random.Random(seed))
                    stats, sources = {}, []
                    for ident, fast in (("bas", None), ("can", "all")):
                        parts, _, unsupported = pcode2c.generate(
                            insns, {}, PE, "T.exe", ident, parts=1, fast_entry_chunks=fast,
                            function_entries=[insns[0][0], 0x1100, 0x1110, 0x1120], stats=stats,
                            fast_direct_calls=fast is not None,
                            fast_entry_locals=fast is not None and seed % 2 == 1)
                        self.assertFalse(unsupported)
                        sources.append(parts[0])
                    self.assertGreaterEqual(stats["direct_calls"], 6)
                    count = len(insns)
                    n = (count + 3) // 4
                    decls = "".join(f"void {i}_chunk_{k}(void);" for i in ("bas", "can") for k in range(n))
                    starts = [insns[k * 4][0] for k in range(n)]
                    ends = [insns[min(k * 4 + 3, count - 1)][0] + 1 for k in range(n)]
                    text = harness % dict(
                        decls=decls, n=n, count=count, first=insns[0][0], trials=600,
                        base=",".join(f"bas_chunk_{k}" for k in range(n)),
                        cand=",".join(f"can_chunk_{k}" for k in range(n)),
                        starts=",".join(f"{s}u" for s in starts),
                        ends=",".join(f"{e}u" for e in ends))
                    text = text.replace("unsigned entry = %d + (rng() %% %d);" % (insns[0][0], count),
                                        "unsigned entry = (t & 1) ? %du : %du + (rng() %% %d);" % (insns[0][0], insns[0][0], count))
                    source = Path(directory) / f"s{seed}.c"
                    source.write_text(chr(10).join(sources) + text)
                    exe = Path(directory) / f"s{seed}.exe"
                    for opt in ("-O0", "-O2"):
                        p = subprocess.run([cc, opt, "-I" + str(ROOT / "tools/recomp"), str(source),
                                            "-lm", "-o", str(exe)], capture_output=True, text=True,
                                           timeout=120)
                        self.assertEqual(p.returncode, 0, p.stderr[:2000])
                        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
                        self.assertEqual(q.returncode, 0, f"seed {seed} {opt}: {q.stdout} {q.stderr[:500]}")
        finally:
            pcode2c.CHUNK = saved


if __name__ == "__main__":
    unittest.main()
