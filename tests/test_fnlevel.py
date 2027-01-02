"""fnlevel: typed function units must match pcode2c's fast chunk at every module exit."""
import os
import random
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
sys.path.insert(0, str(ROOT / "tests"))
import pcode2c  # noqa: E402
import fnlevel  # noqa: E402
import fnlevel_diff  # noqa: E402
import hle  # noqa: E402
from test_module_flag_liveness import find_cc  # noqa: E402
from test_x87_virtual_stack import PUSH, POP, fxch, st  # noqa: E402

FL = (0x200, 0x202, 0x206, 0x207, 0x20b)
GPR = (0x0, 0x4, 0x8, 0xc, 0x14, 0x18, 0x1c)
SP = ('r', 0x10, 4)
LOADSP = ('c', 0x1a1, 8)


def c(v, n=4):
    return ('c', v & ((1 << 8 * min(n, 8)) - 1), n)


def r(off, n=4):
    return ('r', off, n)


def u(off, n=4):
    return ('u', off, n)


def sub(rng, n):
    """A GPR view of n bytes: EAX, AX, AL or AH style."""
    o = rng.choice(GPR)
    if n == 1 and o < 0x10 and rng.random() < 0.3:
        return r(o + 1, 1)
    return r(o, n)


def operand(rng, n):
    return c(rng.choice([0, 1, 2, 7, 0x80, 0x7f, -1, -2, 0x8000, 0x7fffffff, rng.getrandbits(32)]), n) \
        if rng.random() < 0.3 else sub(rng, n)


def push_ret(ret):
    return [('INT_SUB', SP, [SP, c(4)]), ('STORE', None, [LOADSP, SP, c(ret)])]


def ret_ops():
    return [('LOAD', u(0x900), [LOADSP, SP]), ('INT_ADD', SP, [SP, c(4)]), ('RETURN', None, [u(0x900)])]


def flags_of(rng, res, a, b, n, mn):
    ops = []
    if mn in ('INT_ADD', 'INT_SUB'):
        ops.append(('INT_CARRY' if mn == 'INT_ADD' else 'INT_LESS', r(0x200, 1), [a, b]))
        ops.append(('INT_SCARRY' if mn == 'INT_ADD' else 'INT_SBORROW', r(0x20b, 1), [a, b]))
    ops.append((mn, res, [a, b]))
    ops.append(('INT_SLESS', r(0x207, 1), [res, c(0, n)]))
    ops.append(('INT_EQUAL', r(0x206, 1), [res, c(0, n)]))
    if rng.random() < 0.7:  # parity, as Ghidra emits it
        ops += [('INT_ZEXT', u(0x40), [res]) if n < 4 else ('COPY', u(0x40), [res]),
                ('INT_AND', u(0x44), [u(0x40), c(0xff)]),
                ('POPCOUNT', u(0x48, 1), [u(0x44)]),
                ('INT_AND', u(0x49, 1), [u(0x48, 1), c(1, 1)]),
                ('INT_EQUAL', r(0x202, 1), [u(0x49, 1), c(0, 1)])]
    return ops


def build_module(rng, count=40, abi=False):
    """Function at 0x1000 (chunk 0, `count` instructions) and callees at 0x2000 (chunk 1)."""
    base, cbase = 0x1000, 0x2000
    callees = [cbase + 8 * k for k in range(3)]
    insns = []
    for k in range(count - 1):
        addr, nxt = base + k, base + k + 1
        roll = rng.random()
        n = rng.choice((1, 2, 4, 4, 4))
        if roll < 0.20:
            mn = rng.choice(['INT_ADD', 'INT_SUB', 'INT_AND', 'INT_OR', 'INT_XOR', 'INT_MULT'])
            a, b = sub(rng, n), operand(rng, n)
            ops = flags_of(rng, sub(rng, n), a, b, n, mn)
        elif roll < 0.27:   # widening multiply, overlapping temporaries, PIECE/SUBPIECE
            ops = [('INT_ZEXT', u(0x100, 8), [sub(rng, 4)]), ('INT_SEXT', u(0x108, 8), [sub(rng, 4)]),
                   ('INT_MULT', u(0x110, 8), [u(0x100, 8), u(0x108, 8)]),
                   ('SUBPIECE', sub(rng, 4), [u(0x110, 8), c(4)]), ('COPY', sub(rng, 4), [u(0x110, 4)]),
                   ('COPY', sub(rng, 4), [u(0x114, 4)]), ('PIECE', u(0x120, 8), [sub(rng, 4), sub(rng, 4)]),
                   ('INT_NOTEQUAL', r(0x200, 1), [u(0x120, 8), u(0x110, 8)]),
                   ('SUBPIECE', sub(rng, 2), [u(0x120, 8), c(rng.randrange(7))])]
        elif roll < 0.34:   # shifts with any count, including >= width
            mn = rng.choice(['INT_LEFT', 'INT_RIGHT', 'INT_SRIGHT'])
            cnt = c(rng.choice([0, 1, 7, 8, 15, 31, 32, 33, 63, 64, 70, 200]), rng.choice((1, 4))) \
                if rng.random() < 0.6 else sub(rng, 1)
            ops = [(mn, sub(rng, n), [sub(rng, n), cnt]), ('INT_SRIGHT', u(0x30, 8), [u(0x30, 8), cnt])]
            ops = [('INT_SEXT', u(0x30, 8), [sub(rng, n)])] + ops + [('SUBPIECE', sub(rng, 4), [u(0x30, 8), c(0)])]
        elif roll < 0.40:
            mn = rng.choice(['INT_SEXT', 'INT_ZEXT', 'INT_NEGATE', 'INT_2COMP', 'POPCOUNT'])
            if mn in ('INT_SEXT', 'INT_ZEXT'):
                ops = [(mn, sub(rng, 4), [sub(rng, rng.choice((1, 2)))])]
            elif mn == 'POPCOUNT':
                ops = [(mn, sub(rng, 1), [sub(rng, n)])]
            else:
                ops = [(mn, sub(rng, n), [sub(rng, n)])]
            ops.append((rng.choice(['INT_SLESSEQUAL', 'INT_LESSEQUAL', 'INT_LESS', 'INT_SLESS']),
                        r(rng.choice(FL), 1), [sub(rng, n), operand(rng, n)]))
        elif roll < 0.44:   # flag logic and flag consumers (SETcc, ADC)
            f1, f2 = rng.choice(FL), rng.choice(FL)
            ops = [(rng.choice(['BOOL_AND', 'BOOL_OR', 'BOOL_XOR']), r(rng.choice(FL), 1), [r(f1, 1), r(f2, 1)]),
                   ('BOOL_NEGATE', r(rng.choice(FL), 1), [r(f1, 1)]),
                   ('INT_ZEXT', sub(rng, 4), [r(f2, 1)]),
                   ('COPY', sub(rng, 1), [r(f1, 1)])]
        elif roll < 0.47:   # division through pcode2c's own (fallback) emission
            ops = [(rng.choice(['INT_DIV', 'INT_REM', 'INT_SDIV', 'INT_SREM']), sub(rng, 4),
                    [sub(rng, 4), c(rng.choice([3, 7, -5, 1000]))])]
        elif roll < 0.55:   # guest memory, all widths
            m = rng.choice((1, 2, 4, 8))
            ea = [('INT_ADD', u(0x50), [sub(rng, 4), c(rng.randrange(64))])]
            if rng.random() < 0.5:
                ops = ea + [('LOAD', u(0x58, m), [LOADSP, u(0x50)])] + (
                    [('COPY', sub(rng, m), [u(0x58, m)])] if m < 8 else
                    [('COPY', sub(rng, 4), [u(0x5c)]), ('COPY', r(0x1208, 8), [u(0x58, 8)])])
            else:
                ops = ea + [('STORE', None, [LOADSP, u(0x50), sub(rng, m) if m < 8 else r(0x1200, 8)])]
        elif roll < 0.64:   # SSE lanes: movss/movups/movaps/mulps/shufps-like
            x0, x1 = 0x1200, 0x1240
            pick = rng.randrange(6)
            if pick == 0:
                ops = [('LOAD', u(0x60), [LOADSP, sub(rng, 4)]), ('INT_ZEXT', r(x0, 16), [u(0x60)])]
            elif pick == 1:
                ops = [('LOAD', r(rng.choice((x0, x1)), 16), [LOADSP, sub(rng, 4)])]
            elif pick == 2:
                ops = [('STORE', None, [LOADSP, sub(rng, 4), r(rng.choice((x0, x1)), 16)])]
            elif pick == 3:
                ops = [('COPY', r(x1, 16), [r(x0, 16)]), ('COPY', u(0x70), [r(x1 + 4 * rng.randrange(4))]),
                       ('COPY', r(x0 + 4 * rng.randrange(4)), [u(0x70)])]
            elif pick == 4:
                ops = [(rng.choice(['FLOAT_MULT', 'FLOAT_ADD']), r(x0 + 4 * i), [r(x0 + 4 * i), r(x1 + 4 * i)])
                       for i in range(4)]
            else:
                ops = [('COPY', r(x0 + 4 * rng.randrange(4)), [sub(rng, 4)]),
                       ('COPY', sub(rng, 4), [r(x1 + 4 * rng.randrange(4))]),
                       ('FLOAT2FLOAT', r(0x1300, 8), [r(x0)]), ('COPY', r(0x1210, 8), [r(0x1300, 8)])]
        elif roll < 0.70:   # x87 through the virtual stack and value cache
            pick = rng.randrange(5)
            if pick == 0:
                ops = list(PUSH) + [('INT2FLOAT', st(0), [sub(rng, 4)])]
            elif pick == 1:
                ops = [(rng.choice(['FLOAT_ADD', 'FLOAT_MULT']), st(rng.randrange(3)), [st(0), st(1)])]
            elif pick == 2:
                ops = [('FLOAT2FLOAT', r(0x1220), [st(0)])] + list(POP)
            elif pick == 3:
                ops = fxch(rng.randrange(1, 4))
            else:
                ops = list(PUSH) + [('FLOAT2FLOAT', st(0), [r(0x1240)])]
        elif roll < 0.78:   # forward conditional branch / relative skip
            if rng.random() < 0.7:
                ops = [('CBRANCH', None, [('m', base + rng.randrange(k + 1, count), 4), r(rng.choice(FL), 1)])]
            else:
                ops = [('CBRANCH', None, [c(2), r(rng.choice(FL), 1)]), ('COPY', sub(rng, 4), [c(1)]),
                       ('COPY', r(0x206, 1), [c(1, 1)])]
        elif roll < 0.81:
            ops = [('BRANCH', None, [('m', base + rng.randrange(k + 1, count), 4)])]
        elif roll < 0.89:   # direct call into chunk 1
            ops = push_ret(nxt) + [('CALL', None, [('m', rng.choice(callees), 4)])]
        elif roll < 0.93:   # indirect call: through the dispatcher, resumes at a unit entry
            ops = push_ret(nxt) + [('COPY', u(0x80), [c(rng.choice(callees))]), ('CALLIND', None, [u(0x80)])]
        elif roll < 0.95:   # computed jump forward inside the function
            ops = [('COPY', u(0x84), [c(base + rng.randrange(k + 1, count))]), ('BRANCHIND', None, [u(0x84)])]
        elif roll < 0.96:   # jump out of the module
            ops = [('BRANCH', None, [('m', 0x7000, 4)])]
        else:
            ops = [('COPY', r(0x284), [c(addr)]), ('COPY', r(0x10ac), [sub(rng, 4)])]
        insns.append((addr, 1, ops))
    insns.append((base + count - 1, 1, ret_ops()))
    for j, cal in enumerate(callees):
        body = [('COPY', r(f, 1), [c(rng.getrandbits(1), 1)]) for f in FL]
        body += [('INT_ADD', r(0x0), [r(0x0), c(j + 1)]), ('INT_XOR', r(0x4), [r(0x4), r(0x18)]),
                 ('COPY', r(0x1204), [r(0x0)])]
        tail = ret_ops()
        if j == 2 and rng.random() < 0.5:  # returns one instruction past the call site
            tail = tail[:2] + [('INT_ADD', u(0x900), [u(0x900), c(1)])] + tail[2:]
        insns.append((cal, 1, body + tail))
    return insns, count


def run_module(testcase, insns, count, seed, abi, trials=400, opts=None):
    cc = find_cc()
    if not cc:
        testcase.skipTest("C compiler not available")
    srcs, info, n, unit_entries = fnlevel_diff.sources(insns, insns[0][0], count, [insns[0][0]],
                                                       abi_flags=abi)
    fn = insns[:count]
    text = "\n".join(srcs) + fnlevel_diff.harness(insns, count, n, unit_entries,
                                                  fnlevel_diff.return_sites(fn), trials=trials,
                                                  seed=seed, abi_flags=abi)
    with tempfile.TemporaryDirectory() as d:
        opts = opts or fnlevel_diff.bitwise_opts(cc) + (("-O2", []),)  # plus plain -O2, NaN-tolerant
        results = fnlevel_diff.compile_and_run(cc, d, f"s{seed}", text, opts)
    for opt, rc, out in results:
        testcase.assertEqual(rc, 0, f"seed {seed} {opt} abi={abi}: {out[:3000]}")
    return info, results


def stat(out, key):
    return int(out.split(f"{key}=")[1].split()[0].split("/")[0])


class StaticTests(unittest.TestCase):
    def test_sub_registers_share_one_typed_local(self):
        insns = [(0x1000, 1, [('COPY', r(0x0, 1), [c(5, 1)]), ('COPY', r(0x1, 1), [r(0x0, 1)]),
                              ('INT_ADD', r(0x0, 2), [r(0x0, 2), c(1, 2)]), ('COPY', r(0x4), [r(0x0)])]),
                 (0x1001, 1, ret_ops())]
        unit, _, info = fnlevel.build_unit(insns, {0x1000}, {}, 't', {})
        text = "\n".join(unit)
        self.assertIn("uint32_t rc_0 = 0;", text)
        self.assertNotIn("guest_regs+0x1,", text)
        self.assertIn("rc_0=(rc_0&0xffffff00u)|", text)
        self.assertIn("wr(guest_regs+0x0,4,(u128)rc_0);", text)  # flushed at RET

    def test_dead_flags_and_abi_switch(self):
        ops = [('INT_EQUAL', r(0x206, 1), [r(0x0), c(0)]), ('INT_ADD', r(0x0), [r(0x0), c(1)])]
        insns = [(0x1000, 1, ops), (0x1001, 1, [('INT_EQUAL', r(0x206, 1), [r(0x0), c(1)])]),
                 (0x1002, 1, ret_ops())]
        _, _, cons = fnlevel.build_unit(insns, {0x1000}, {}, 't', {})
        _, _, abi = fnlevel.build_unit(insns, {0x1000}, {}, 't', {}, abi_flags=True)
        self.assertEqual(cons["flag_writes_removed"], 1)   # overwritten before any read
        self.assertEqual(abi["flag_writes_removed"], 2)    # the last one dies at RET

    def test_live_registers_reloaded_after_a_direct_call(self):
        insns = [(0x1000, 1, [('COPY', r(0x18), [c(7)])] + push_ret(0x1001)
                  + [('CALL', None, [('m', 0x2000, 4)])]),
                 (0x1001, 1, [('COPY', r(0x4), [r(0x18)])]), (0x1002, 1, ret_ops())]
        unit, entries, info = fnlevel.build_unit(insns, {0x1000, 0x1001}, {0x2000: 1, 0x1000: 0}, 't', {})
        text = "\n".join(unit)
        self.assertEqual(info["direct_calls"], 1)
        call = text[text.index("fnl_call(t_chunk_1)"):]
        self.assertIn("rc_18=(uint32_t)rd(guest_regs+0x18,4);", call.split("goto L_1001;")[0])
        self.assertEqual(entries, [0x1000, 0x1001])

    def switch_unit(self, tables):
        # 0x1000: EAX = 1, ECX = 5; jmp [eax*4 + 0x5000] (MSVC switch shape); cases 0x1001 (EDX = ECX) and 0x1002
        jmp = [('INT_MULT', u(0x100), [r(0x0), c(4)]), ('INT_ADD', u(0x110), [c(0x5000), u(0x100)]),
               ('LOAD', u(0x120), [LOADSP, u(0x110)]), ('BRANCHIND', None, [u(0x120)])]
        insns = [(0x1000, 1, [('COPY', r(0x0), [c(1)]), ('COPY', r(0x4), [c(5)])] + jmp),
                 (0x1001, 1, [('COPY', r(0x8), [r(0x4)])]), (0x1002, 1, ret_ops())]
        return fnlevel.build_unit(insns, {0x1000, 0x1001, 0x1002}, {}, 't', {}, jump_tables=tables)

    def test_switch_goes_straight_to_case_entries(self):
        unit, entries, info = self.switch_unit({0x1000: [0x1001, 0x1002, 0x7777]})
        text = "\n".join(unit)
        self.assertEqual((info["switch_sites"], info["switch_cases"]), (1, 2))  # 0x7777 is no entry
        site = text[text.index("PC=(uint32_t)ut_120_4;"):]
        site = site[:site.index("\n")]
        # written back first, then the cases without any reload; other targets leave
        self.assertLess(site.index("wr(guest_regs+0x4,4,(u128)rc_4);"), site.index("switch (PC - 0x1000u < 3u"))
        self.assertIn("case 2: FNL_SWITCH_HIT(); goto L_1001; case 3: FNL_SWITCH_HIT(); goto L_1002; "
                      "default: return; }", site)
        self.assertNotIn("rd(guest_regs", site)
        plain = "\n".join(self.switch_unit(None)[0])
        self.assertNotIn("FNL_SWITCH_HIT", plain)
        self.assertNotIn("switch_sites", self.switch_unit(None)[2])

    def test_wide_sse_group_is_split_in_lanes(self):
        insns = [(0x1000, 1, [('LOAD', r(0x1200, 16), [LOADSP, r(0x0)]),
                              ('FLOAT_MULT', r(0x1204), [r(0x1204), r(0x1200)]),
                              ('STORE', None, [LOADSP, r(0x4), r(0x1200, 16)])]), (0x1001, 1, ret_ops())]
        text = "\n".join(fnlevel.build_unit(insns, {0x1000}, {}, 't', {})[0])
        for o in (0x1200, 0x1204, 0x1208, 0x120c):
            self.assertIn(f"uint32_t rc_{o:x} = 0;", text)
        self.assertIn("wr(fnl_p+12,4,(u128)rc_120c);", text)

    def test_patch_enters_the_unit_at_every_entry(self):
        insns, count = build_module(random.Random(5))
        srcs, info, n, unit_entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000])
        can = srcs[1]
        self.assertIn("void can_fnl_1000(", can)
        for e in unit_entries:
            self.assertIn(f"case 0x{e:x}u: can_fnl_1000(guest_regs, guest_mem); goto dyn;", can)
        self.assertEqual(info["patched_entries"], len(unit_entries))


    def test_wrapper_enters_units_before_the_chunk_prologue(self):
        insns, count = build_module(random.Random(5))
        srcs, info, n, unit_entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000])
        can = srcs[1]
        self.assertIn("void can_chunk_0_fast_body(", can)
        wrapper = can[can.index("static void can_chunk_0_fast_spaces("):]
        wrapper = wrapper[:wrapper.index(chr(10) + "}" + chr(10))]
        self.assertIn("for (;;) switch (PC) {", wrapper)
        self.assertIn("default: can_chunk_0_fast_body(guest_regs, guest_mem); return;", wrapper)
        for e in unit_entries:
            self.assertIn(f"case 0x{e:x}u: can_fnl_1000(guest_regs, guest_mem); if (PC - 0x", wrapper)
        self.assertIn("recomp_miss = 1; return;", wrapper)

    def test_second_unit_of_a_chunk_joins_the_wrapper(self):
        lines = ["static void t_chunk_0_fast_spaces(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {",
                 " goto dyn;", "dyn:", " switch (PC) {", "  case 0x10u: goto L_10;", "  case 0x20u: goto L_20;",
                 "  default: return;", " }", "}", "#undef GR", "void t_chunk_0(void) { t_chunk_0_fast_spaces(R, MEM); }"]
        a, _ = fnlevel.patch_fast_chunk(lines, 't', 0, ["void t_fnl_10(void);"], [0x10], 0x10,
                                        chunk_range=(0x10, 0x40))
        b, hit = fnlevel.patch_fast_chunk(a, 't', 0, ["void t_fnl_20(void);"], [0x20], 0x20,
                                          chunk_range=(0x10, 0x40))
        text = chr(10).join(b)
        self.assertEqual(hit, [0x20])
        self.assertEqual(text.count("static void t_chunk_0_fast_spaces("), 1)
        self.assertEqual(text.count("t_chunk_0_fast_body("), 2)  # definition + wrapper default
        self.assertIn("case 0x10u: t_fnl_10(", text)
        self.assertIn("case 0x20u: t_fnl_20(", text)
        self.assertLess(text.index("case 0x20u: t_fnl_20(guest_regs, guest_mem); if"), text.index(fnlevel.WRAP_MARK))

    def test_batched_patch_matches_sequential_and_owns_shared_entries(self):
        lines = ["static void t_chunk_0_fast_spaces(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {",
                 " goto dyn;", " L_30: if (x) { goto L_20; }", "dyn:", " switch (PC) {", "  case 0x10u: goto L_10;",
                 "  case 0x20u: goto L_20;", "  case 0x30u: goto L_30;", "  default: return;", " }", "}",
                 "#undef GR", "void t_chunk_0(void) { t_chunk_0_fast_spaces(R, MEM); }"]
        units = [(["void t_fnl_10(void);"], [0x10, 0x20, 0x30], 0x10, None),
                 (["void t_fnl_20(void);"], [0x20], 0x20, None)]
        out, hits = fnlevel.patch_chunk_units(lines, 't', 0, units, chunk_range=(0x10, 0x40))
        self.assertEqual(hits, {0x10: [0x10, 0x30], 0x20: [0x20]})  # 0x20 starts its own unit
        a, _ = fnlevel.patch_fast_chunk(lines, 't', 0, *units[1][:3], chunk_range=(0x10, 0x40))
        text = chr(10).join(out)
        self.assertIn("{ PC=0x20u; t_fnl_20(guest_regs, guest_mem); goto dyn; }", text)
        self.assertEqual(text.count("static void t_chunk_0_fast_spaces("), 1)
        self.assertIn("case 0x30u: t_fnl_10(guest_regs, guest_mem); if", text)
        self.assertEqual(fnlevel.read_functions("10, 20,30"), ["10", "20", "30"])
        self.assertIn("case 0x20u: t_fnl_20(guest_regs, guest_mem); goto dyn;", chr(10).join(a))

    def test_rdtsc_and_cpuid_may_be_part_of_a_unit(self):
        userops = {1: 'rdtsc', 2: 'cpuid_basic_info', 3: 'segment'}
        ok = [(0x1000, 1, [('CALLOTHER', r(0x0, 8), [c(1)]), ('CALLOTHER', r(0x8), [c(2), r(0x0)])]),
              (0x1001, 1, ret_ops())]
        text = chr(10).join(fnlevel.build_unit(ok, {0x1000}, {}, 't', userops)[0])
        self.assertIn("rdtsc_val()", text)
        self.assertIn("cpuid_ptr()", text)
        bad = [(0x1000, 1, [('CALLOTHER', r(0x0), [c(3), r(0x4, 2)])]), (0x1001, 1, ret_ops())]
        with self.assertRaisesRegex(ValueError, "CALLOTHER segment"):
            fnlevel.build_unit(bad, {0x1000}, {}, 't', userops)

    def test_no_direct_calls_leaves_through_the_dispatcher(self):
        insns = [(0x1000, 5, [('INT_SUB', SP, [SP, c(4)]), ('STORE', None, [LOADSP, SP, c(0x1005)]),
                              ('CALL', None, [('i', 0x2000, 4)])]), (0x1005, 1, ret_ops())]
        chunk_of = {0x1000: 0, 0x1005: 0, 0x2000: 1}
        direct = chr(10).join(fnlevel.build_unit(insns, {0x1000}, chunk_of, 't', {})[0])
        plain = chr(10).join(fnlevel.build_unit(insns, {0x1000}, chunk_of, 't', {}, direct_calls=False)[0])
        self.assertIn("fnl_call(t_chunk_1)", direct)
        self.assertNotIn("fnl_call", plain)
        self.assertIn("PC=0x2000u;", plain)

    def test_function_insns_adds_body_ranges_beyond_the_next_entry(self):
        def ins(a):
            return (a, 1, [('COPY', r(0), [c(a)])])
        insns = [ins(a) for a in (0x10, 0x11, 0x20, 0x21, 0x30, 0x31)]
        funcs = [0x10, 0x20, 0x30]
        self.assertEqual([x[0] for x in fnlevel.function_insns(insns, funcs, 0x10)], [0x10, 0x11])
        got = fnlevel.function_insns(insns, funcs, 0x10, {0x10: [(0x10, 0x11), (0x30, 0x31)]})
        self.assertEqual([x[0] for x in got], [0x10, 0x11, 0x30, 0x31])
        got = fnlevel.function_insns(insns, funcs, 0x20, {0x20: [(0x10, 0x21)]})  # below the entry: ignored
        self.assertEqual([x[0] for x in got], [0x20, 0x21])
        with self.assertRaises(ValueError):  # runtime-hooked PC
            fnlevel.function_insns([ins(0x30012260)], [0x30012260], 0x30012260)


CONV_ORACLE = r"""
#include "fnlevel_rt.h"
#include <stdio.h>
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss, recomp_depth;
static uint64_t s = 0x9e3779b97f4a7c15ull;
static uint64_t next(void) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
int main(void) {
  long bad = 0, n = 0;
  static const uint64_t sig[] = {0, 1, 0x7ff, 0x800, 0x400, 0x8000000000000000ull, 0x8000000000000001ull,
    0x80000000000007ffull, 0x8000000000000800ull, 0xc000000000000000ull, 0xffffffffffffffffull,
    0x7fffffffffffffffull, 0x4000000000000000ull, 0xfffffffffffff800ull};
  for (unsigned se = 0; se < 0x10000; se++) {
    for (unsigned k = 0; k < sizeof sig / sizeof *sig + 24; k++) {
      uint64_t m = k < sizeof sig / sizeof *sig ? sig[k] : next();
      if (k >= sizeof sig / sizeof *sig + 12) m = (m | 0x8000000000000000ull) & ~0x7ffull;
      u128 v = ((u128)se << 64) | m;
      double a = f2d(v, 10), b = fnl_f2d(v, 10);
      n++; if (memcmp(&a, &b, 8)) { if (bad++ < 5) printf("f2d %04x %016llx\n", se, (unsigned long long)m); }
    }
  }
  for (long i = 0; i < 4000000; i++) {
    uint64_t bits = next();
    if (i & 1) bits = (bits & 0x800fffffffffffffull) | ((uint64_t)(i % 2048) << 52);
    if (i % 7 == 0) bits &= 0x8000000000000000ull | (i % 3 ? 0 : 0xfull);
    double d; memcpy(&d, &bits, 8);
    u128 a = d2f(d, 10), b = fnl_d2f(d, 10);
    double fa = f2d(a, 10), fb = fnl_f2d(b, 10);
    n++; if (a != b || memcmp(&fa, &fb, 8)) { if (bad++ < 5) printf("d2f %016llx\n", (unsigned long long)bits); }
  }
  printf("%s %ld cases, %ld mismatches\n", bad ? "FAIL" : "PASS", n, bad);
  return bad != 0;
}
"""


class ConversionTests(unittest.TestCase):
    def test_fnl_conversions_are_bit_exact(self):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "conv.c"
            src.write_text(CONV_ORACLE)
            exe = Path(d) / "conv.exe"
            p = subprocess.run([cc, "-O2", "-I" + str(ROOT / "tools/recomp"), str(src), "-lm", "-o", str(exe)],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr[:2000])
            q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=300)
            self.assertEqual(q.returncode, 0, q.stdout)
            self.assertTrue(q.stdout.startswith("PASS"), q.stdout)

    def test_call_depth_matches_pcode2c(self):
        text = (ROOT / "tools/recomp/fnlevel_rt.h").read_text()
        self.assertIn(f"#define FNL_CALL_DEPTH {pcode2c.DIRECT_CALL_DEPTH}", text)


class CompiledDifferentialTests(unittest.TestCase):
    def test_random_functions_match_fast_chunk(self):
        resumed = calls = 0
        for seed in range(10):
            insns, count = build_module(random.Random(seed))
            info, results = run_module(self, insns, count, seed, abi=False)
            calls += info["direct_calls"]
            resumed += stat(results[-1][2], "rounds")
        self.assertGreater(calls, 10)
        self.assertGreater(resumed, 1000)

    def test_random_functions_match_with_abi_flags(self):
        removed = 0
        for seed in range(100, 106):
            insns, count = build_module(random.Random(seed), abi=True)
            info, _ = run_module(self, insns, count, seed, abi=True)
            removed += info["flag_writes_removed"] - info["chunk_level_flag_writes_removed"]
        self.assertGreater(removed, 0)


def hle_module():
    """fld [ecx]; fmul [edx]; fld [ecx+4]; faddp; fstp [eax]; ret at 0x1000, and an integer
    function at 0x1006 (EAX += ECX; ret) that the HLE does not cover."""
    def ip(a):
        return ('COPY', r(0x10ac), [c(a)])
    ld = [('LOAD', u(0xa900), [LOADSP, u(0x6600)])]
    ret = [('LOAD', r(0x284), [LOADSP, SP]), ('INT_ADD', SP, [SP, c(4)]), ('RETURN', None, [r(0x284)])]
    insns = [
        (0x1000, 1, [ip(0x1000)] + list(PUSH) + [('COPY', u(0x6600), [r(0x4)])] + ld
         + [('FLOAT2FLOAT', st(0), [u(0xa900)])]),
        (0x1001, 1, [ip(0x1001), ('COPY', u(0x6600), [r(0x8)])] + ld
         + [('FLOAT2FLOAT', u(0xb100, 10), [u(0xa900)]), ('FLOAT_MULT', st(0), [st(0), u(0xb100, 10)])]),
        (0x1002, 1, [ip(0x1002)] + list(PUSH) + [('INT_ADD', u(0x6600), [r(0x4), c(4)])] + ld
         + [('FLOAT2FLOAT', st(0), [u(0xa900)])]),
        (0x1003, 1, [ip(0x1003), ('FLOAT_ADD', st(1), [st(0), st(1)])] + list(POP)),
        (0x1004, 1, [ip(0x1004), ('FLOAT2FLOAT', u(0xa900), [st(0)]),
                     ('STORE', None, [LOADSP, r(0x0), u(0xa900)])] + list(POP)),
        (0x1005, 1, ret),
        (0x1006, 1, [('INT_ADD', r(0x0), [r(0x0), r(0x4)])]),
        (0x1007, 1, ret),
    ]
    return insns


HLE_BODY = """
const uint32_t pc_ = HLE_REG(0x4), pd = HLE_REG(0x8), po = HLE_REG(0x0);
double a, b;
a = HLE_F(pc_) * HLE_F(pd);
b = HLE_F(pc_ + 4u);
a = b + a;
HLE_STF(po, a);
HLE_FPU_IP(0x1004u);
HLE_RET(0u);
"""


class HleTests(unittest.TestCase):
    def unit(self, body=HLE_BODY, depth=2):
        return hle.HleUnit(0x1000, (hle.HleFunction(0x1000, body, depth, 'test'),))

    def test_apply_keeps_the_name_and_falls_back_for_other_entries(self):
        lines = ['#include "fnlevel_rt.h"',
                 'static __attribute__((noinline)) void can_fnl_1000(uint8_t *restrict guest_regs, '
                 'uint8_t *restrict guest_mem) {', ' body;', '}']
        out, wired = hle.apply(lines, [0x1000, 0x1006], 'can', self.unit())
        self.assertEqual(wired, [0x1000])
        text = '\n'.join(out)
        self.assertIn('void can_fnl_1000_translated(uint8_t', text)
        self.assertIn('static __attribute__((noinline)) void can_fnl_1000(uint8_t', text)
        self.assertIn('case 0x1000u:', text)
        self.assertIn('default: can_fnl_1000_translated(guest_regs, guest_mem); return;', text)
        self.assertIn(hle.GR_DEF, text)   # fnlevel_diff masks guest addresses through this line
        _, none = hle.apply(lines, [0x1006], 'can', self.unit())
        self.assertEqual(none, [])        # an entry the unit is never entered at is not wired

    def test_fallback_in_units_and_call_site_copies(self):
        f = hle.HleFunction(0x1000, 'if (HLE_REG(0x0)) HLE_FALLBACK();\n' + HLE_BODY, 2, 'test')
        lines = ['#include "fnlevel_rt.h"',
                 'static __attribute__((noinline)) void can_fnl_1000(uint8_t *restrict guest_regs, '
                 'uint8_t *restrict guest_mem) {', ' body;', '}']
        out, _ = hle.apply(lines, [0x1000], 'can', hle.HleUnit(0x1000, (f,)))
        self.assertIn('#define HLE_FALLBACK() do { HLE_TRANSLATED(0x1000u); return; } while (0)', '\n'.join(out))
        name, cs = hle.callsite_copy('can', hle.HleUnit(0x1000, (f,)), f)
        # a call-site copy hands the entry state back as an exhausted call depth does
        self.assertIn('#define HLE_FALLBACK() do { PC = 0x1000u; return 0; } while (0)', '\n'.join(cs))
        bad = hle.HleFunction(0x1000, 'HLE_TRANSLATED(0x1000u); return;\n' + HLE_BODY, 2, 'test')
        with self.assertRaises(ValueError):
            hle.callsite_copy('can', hle.HleUnit(0x1000, (bad,)), bad)

    def test_excluded_bytes_are_only_the_slots_left_empty(self):
        self.assertEqual(hle.excluded_reg_bytes(self.unit()), [(0x1160, 0x1168), (0x1170, 0x1178)])
        self.assertEqual(hle.excluded_reg_bytes(self.unit(depth=1), 10), [(0x1170, 0x117a)])

    def test_registry_units_are_well_formed(self):
        units = hle.registry('codsp')
        self.assertIn(0x5061b0, units)
        for lo, unit in units.items():
            self.assertEqual(lo, unit.lo)
            for f in unit.functions:
                self.assertIn('HLE_TRANSLATED(' if f.runtime else 'HLE_RET(', f.body + f.support)  # the body or the out-of-line support it calls
                self.assertTrue(0 <= f.x87_depth <= 8)
        self.assertEqual(hle.registry('nosuchmodule'), {})

    def check(self, unit, dslots, special=30, trials=400):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        saved = fnlevel.DSLOTS
        fnlevel.DSLOTS = dslots
        try:
            insns = hle_module()
            return fnlevel_diff.verify_one(insns, [0x1000, 0x1006], 0x1000, {}, trials=trials, seed=3, cc=cc,
                                           hle_unit=unit, special_fp=special)
        finally:
            fnlevel.DSLOTS = saved

    def test_hle_matches_the_translation(self):
        for dslots in (False, True):
            info, results = self.check(self.unit(), dslots)
            self.assertEqual(info['hle_entries'], ['1000'])
            for opt, rc, out in results:
                self.assertEqual(rc, 0, f"dslots={dslots} {opt}: {out[:3000]}")
                self.assertGreater(stat(out, "returned"), 300, out)

    def test_guarded_fast_path_hands_over_to_the_translation(self):
        """HLE_TRANSLATED runs the translated unit from an entry; HLE_SPAN/hle_apart guard a fast path."""
        lines = ['#include "fnlevel_rt.h"',
                 'FNL_UNIT void can_fnl_1000(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {', '}']
        text = '\n'.join(hle.apply(lines, [0x1000], 'can', self.unit("HLE_TRANSLATED(0x1000u); return;"))[0])
        self.assertIn('FNL_UNIT void can_fnl_1000_translated(uint8_t *restrict guest_regs, '
                      'uint8_t *restrict guest_mem);', text)
        self.assertLess(text.index('#define HLE_TRANSLATED'), text.index('can_fnl_1000_hle_1000('))
        self.assertIn('#undef HLE_TRANSLATED', text)
        guard = ("if (!HLE_SPAN(HLE_REG(0x4), 8u) || !HLE_SPAN(HLE_REG(0x0), 4u)\n"
                 "    || !hle_apart(GR(HLE_REG(0x4)), 8u, GR(HLE_REG(0x0)), 4u)) {\n"
                 "  HLE_TRANSLATED(0x1000u); return; }\nHLE_FAST();\n")
        for body in ("HLE_TRANSLATED(0x1000u); return;", guard + HLE_BODY):
            info, results = self.check(self.unit(body), True)
            for opt, rc, out in results:
                self.assertEqual(rc, 0, f"{opt}: {out[:3000]}")
                self.assertGreater(stat(out, "returned"), 300, out)
        self.assertGreater(stat(out, "hle_fast"), 100, out)

    def call_module(self):
        """0x1000: call 0x3000 (a stub); 0x1001: EAX += ECX; 0x1002: ret. HLE at the return site."""
        ret = [('LOAD', r(0x284), [LOADSP, SP]), ('INT_ADD', SP, [SP, c(4)]), ('RETURN', None, [r(0x284)])]
        insns = [(0x1000, 1, push_ret(0x1001) + [('CALL', None, [('m', 0x3000, 4)])]),
                 (0x1001, 1, [('INT_ADD', r(0x0), [r(0x0), r(0x4)])]),
                 (0x1002, 1, ret)]
        return insns

    def test_hle_at_a_call_return_site_replaces_the_resume(self):
        body = "HLE_SET(0x0, HLE_REG(0x0) + HLE_REG(0x4));\nHLE_RET(0u);"
        unit = hle.HleUnit(0x1000, (hle.HleFunction(0x1001, body, 0, 'after call'),))
        insns = self.call_module()
        mod, size, starts = fnlevel_diff.real_module(None, [0x1000], 0x1000, insns, abi_flags=False)
        chunk_of = {a: i // size for i, (a, _, _) in enumerate(mod)}
        entries = pcode2c.entry_points(mod, starts, [0x400000])
        lines, entries, _ = fnlevel.build_unit(mod[:size], entries, chunk_of, 'can', {})
        out, wired = hle.apply(lines, entries, 'can', unit)
        self.assertEqual(wired, [0x1001])
        resume = [l for l in out if 'fnl_call(' in l]
        self.assertTrue(resume and all('can_fnl_1000_hle_1001(guest_regs, guest_mem); return; }' in l
                                       for l in resume), resume)
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        for body_, ok in ((body, True), (body.replace('+ HLE_REG(0x4)', '- HLE_REG(0x4)'), False)):
            bad = hle.HleUnit(0x1000, (hle.HleFunction(0x1001, body_, 0, 'after call'),))
            info, results = fnlevel_diff.verify_one(insns, [0x1000], 0x1000, {}, trials=300, seed=5, cc=cc,
                                                    hle_unit=bad)
            self.assertEqual(info['hle_entries'], ['1001'])
            for opt, rc, out_ in results:
                self.assertEqual(rc == 0, ok, f"{opt}: {out_[:2000]}")

    def test_wrong_hle_is_caught(self):
        for name, unit in (('fpu ip', self.unit(HLE_BODY.replace('0x1004u', '0x1003u'))),
                           ('operand order', self.unit(HLE_BODY.replace('a = b + a;', 'a = a + b;'))),
                           ('float product', self.unit(HLE_BODY.replace('a = HLE_F(pc_) * HLE_F(pd);',
                                                                          'a = (float)(HLE_F(pc_) * HLE_F(pd));'))),
                           ('live x87 slot', self.unit(depth=0))):
            _, results = self.check(unit, True, special=60)
            self.assertTrue(all(rc != 0 for _, rc, _ in results), f"{name}: {results}")


def run_sources(testcase, insns, count, srcs, n, entries, seed, abi=False, trials=400, starts_at=None,
                opts=None, targets=(), target_pct=0):
    cc = find_cc()
    if not cc:
        testcase.skipTest("C compiler not available")
    text = "\n".join(srcs) + fnlevel_diff.harness(insns, count, n, entries,
                                                  fnlevel_diff.return_sites(insns[:count]), trials=trials,
                                                  seed=seed, abi_flags=abi, starts_at=starts_at,
                                                  targets=targets, target_pct=target_pct)
    with tempfile.TemporaryDirectory() as d:
        results = fnlevel_diff.compile_and_run(cc, d, f"s{seed}", text,
                                               opts or fnlevel_diff.bitwise_opts(cc) + (("-O2", []),))
    for opt, rc, out in results:
        testcase.assertEqual(rc, 0, f"seed {seed} {opt} abi={abi}: {out[:3000]}")
    return results


class UnitCallTests(unittest.TestCase):
    """fnlevel --unit-calls: the callees of build_module are units too and the caller calls them directly."""

    def test_summary_of_leaf_and_open_functions(self):
        leaf = [(0x2000, 1, [('INT_ADD', r(0x0), [r(0x0), r(0x4)])]), (0x2001, 1, ret_ops())]
        reads, writes = fnlevel.unit_summary(leaf, 0x2000, lambda t: None)
        self.assertTrue({0x0, 0x4, 0x10} <= reads and {0x0, 0x10} <= writes)
        self.assertNotIn(0x8, reads | writes)
        calls = [(0x3000, 1, push_ret(0x3001) + [('CALL', None, [('m', 0x2000, 4)])]), (0x3001, 1, ret_ops())]
        self.assertIsNone(fnlevel.unit_summary(calls, 0x3000, lambda t: None))       # unknown callee
        known = fnlevel.unit_summary(calls, 0x3000, lambda t: (reads, writes) if t == 0x2000 else None)
        self.assertTrue({0x0, 0x4} <= known[0])
        jumps = [(0x2000, 1, [('BRANCH', None, [('m', 0x9000, 4)])])]
        self.assertIsNone(fnlevel.unit_summary(jumps, 0x2000, lambda t: None))       # leaves the function
        ind = [(0x2000, 1, [('COPY', u(0x80), [c(0x2000)]), ('BRANCHIND', None, [u(0x80)])])]
        self.assertIsNone(fnlevel.unit_summary(ind, 0x2000, lambda t: None))

    def test_hle_resume_after_a_unit_call_keeps_every_register_flushed(self):
        ret = [('LOAD', r(0x284), [LOADSP, SP]), ('INT_ADD', SP, [SP, c(4)]), ('RETURN', None, [r(0x284)])]
        insns = [(0x1000, 1, [('COPY', r(0x8), [c(7)])] + push_ret(0x1001) + [('CALL', None, [('m', 0x3000, 4)])]),
                 (0x1001, 1, [('INT_ADD', r(0x0), [r(0x0), r(0x4)])]), (0x1002, 1, ret)]
        callee = [(0x3000, 1, ret)]  # touches only ESP: EDX could stay in its local
        calls = fnlevel.unit_callees('can', [0x3000], fnlevel.CallSummaries({0x3000: callee}.__getitem__, [0x3000]))
        chunk_of = {0x1000: 0, 0x1001: 0, 0x1002: 0, 0x3000: 1}
        plain, entries, info = fnlevel.build_unit(insns, {0x1000, 0x1001}, chunk_of, 'can', {}, unit_calls=calls)
        self.assertEqual(info['flushes_deferred'], 1)
        self.assertTrue(plain[1].startswith('FNL_UNIT void can_fnl_1000('))
        lines, entries, info = fnlevel.build_unit(insns, {0x1000, 0x1001}, chunk_of, 'can', {}, unit_calls=calls,
                                                  hle_resume=frozenset({0x1001}))
        self.assertEqual(info['flushes_deferred'], 0)
        unit = hle.HleUnit(0x1000, (hle.HleFunction(0x1001, "HLE_RET(0u);", 0, 'after call'),))
        out, wired = hle.apply(lines, entries, 'can', unit)
        resume = [l for l in out if 'fnl_ucall(can_fnl_3000' in l]
        self.assertTrue(resume and all('can_fnl_1000_hle_1001(guest_regs, guest_mem); return; }' in l
                                       and 'wr(guest_regs+0x8,4' in l.split('fnl_ucall')[0] for l in resume), resume)

    def module_sources(self, rng, abi, inline=None):
        insns, count = build_module(rng, abi=abi)
        callees = [a for a, _, _ in insns[count:]]
        units = [(0x1000, insns[:count])] + [(a, [x]) for x in insns[count:] for a in (x[0],)]
        hle_units = {}
        if inline is not None:  # an HLE body for callee 0 (inlined at its call sites)
            hle_units[callees[0]] = inline
        # Callees without --abi-flags: the random callers read flags a callee set (MSVC code never
        # does, abi_flags_check.py), and an ABI callee leaves them in its locals.
        srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=abi,
                                                      units=units, unit_calls=True, hle_units=hle_units,
                                                      unit_abi=dict.fromkeys(callees, False))
        return insns, count, srcs, info, n, entries

    def test_unit_calls_match_the_translation(self):
        made = deferred = 0
        for seed, abi in [(s, False) for s in range(300, 306)] + [(s, True) for s in range(310, 314)]:
            insns, count, srcs, info, n, entries = self.module_sources(random.Random(seed), abi)
            if info['unit_calls']:
                self.assertIn('fnl_ucall(can_fnl_20', srcs[1])
            made += info['unit_calls']
            deferred += info['flushes_deferred'] + info['reloads_skipped']
            run_sources(self, insns, count, srcs, n, entries, seed, abi)
        self.assertGreater(made, 5)
        self.assertGreater(deferred, 5)

    def test_indirect_unit_calls_match_the_translation(self):
        """--indirect-unit-calls: CALLIND to callees, computed jumps and tail jumps into callees."""
        made = dict.fromkeys(('indirect_calls', 'indirect_jumps', 'tail_calls', 'chunk_tail_calls'), 0)
        for seed, abi in [(s, False) for s in range(330, 336)] + [(s, True) for s in range(340, 344)]:
            rng = random.Random(seed)
            insns, count = build_module(rng, abi=abi)
            callees = [a for a, _, _ in insns[count:]]
            for k in rng.sample(range(count - 1), 3):  # tail jumps (direct and indirect) into a callee
                a = insns[k][0]
                t = rng.choice(callees)
                insns[k] = (a, 1, [('BRANCH', None, [('m', t, 4)])] if rng.random() < 0.5 else
                            [('COPY', u(0x84), [c(t)]), ('BRANCHIND', None, [u(0x84)])])
            # the last callee stays chunk code: calls to it use fnl_call, jumps to it a chunk tail call
            units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:-1]]
            srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=abi,
                                                          units=units, unit_calls=True, indirect_calls=True,
                                                          unit_abi=dict.fromkeys(callees, False))
            for key in made:
                made[key] += info[key]
            self.assertIn('fnl_unit_table', srcs[1].replace('fnl-unit-table', 'fnl_unit_table'))
            run_sources(self, insns, count, srcs, n, entries, seed, abi)
        self.assertGreater(made['indirect_calls'], 5, made)
        self.assertGreater(made['indirect_jumps'], 5, made)
        self.assertGreater(made['tail_calls'], 3, made)
        self.assertGreater(made['chunk_tail_calls'], 1, made)

    def test_chunk_calls_match_the_translation(self):
        """--chunk-calls: CALLIND/BRANCHIND/jumps to PCs that start no unit (the chunk-code callee,
        entries in the middle of units) run the chunk nested; the caller continues in the unit."""
        hits = 0
        for seed, abi in [(s, False) for s in range(390, 394)] + [(s, True) for s in range(394, 397)]:
            rng = random.Random(seed)
            insns, count = build_module(rng, abi=abi)
            callees = [a for a, _, _ in insns[count:]]
            for k in rng.sample(range(count - 1), 4):  # call [global]: any unit start, entry or chunk code
                a = insns[k][0]
                insns[k] = (a, 1, push_ret(a + 1) + [('LOAD', u(0x80), [LOADSP, c(0x3000 + 4 * rng.randrange(8))]),
                                                     ('CALLIND', None, [u(0x80)])])
            units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:-1]]
            srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=abi,
                                                          units=units, unit_calls=True, indirect_calls=True,
                                                          chunk_calls=True, unit_abi=dict.fromkeys(callees, False))
            self.assertIn('fnl_icall_chunk(', srcs[1])
            # mid-function entries read the caller's flags: only without the ABI assumption
            # (abi_flags_check: no MSVC call target or return site reads them)
            results = run_sources(self, insns, count, srcs, n, entries, seed, abi,
                                  targets=callees * 2 + ([] if abi else entries), target_pct=30)
            hits += min(stat(out, "chunk_hits") for _, _, out in results)
        self.assertGreater(hits, 50)

    def recursive_module(self, mask):
        """0x1000 recurses (ECX & mask) deep, then calls 0x1010, a second function of the same Ghidra
        range that calls 0x1000 back once (BL odd): values live in registers and on the stack across every call."""
        def call(ret, t):
            return push_ret(ret) + [('CALL', None, [('m', t, 4)])]
        def push(reg):
            return [('INT_SUB', SP, [SP, c(4)]), ('STORE', None, [LOADSP, SP, reg])]
        def pop(reg):
            return [('LOAD', reg, [LOADSP, SP]), ('INT_ADD', SP, [SP, c(4)])]
        eax, ecx, edx, ebx = r(0x0), r(0x4), r(0x8), r(0xc)
        rows = [
            (0x1000, push(ecx) + [('INT_AND', u(0x80), [ecx, c(mask)]), ('INT_EQUAL', r(0x206, 1), [u(0x80), c(0)])]),
            (0x1001, [('CBRANCH', None, [('m', 0x100a, 4), r(0x206, 1)])]),
            (0x1002, [('INT_SUB', ecx, [ecx, c(1)]), ('INT_ADD', edx, [edx, ecx])]),
            (0x1003, call(0x1004, 0x1000)),
            (0x1004, [('INT_MULT', eax, [eax, c(5)]), ('INT_XOR', edx, [edx, eax])]),
            (0x1005, call(0x1006, 0x1010)),
            (0x1006, [('INT_ADD', eax, [eax, edx])]),
            (0x1007, pop(ecx) + [('INT_ADD', eax, [eax, ecx])]), (0x1009, ret_ops()),
            (0x100a, pop(ecx)), (0x100b, ret_ops()),
            (0x1010, [('INT_AND', u(0x80), [ebx, c(1)]), ('INT_EQUAL', u(0x84, 1), [u(0x80), c(0)]),
                      ('INT_ADD', eax, [eax, c(3)]), ('CBRANCH', None, [('m', 0x1014, 4), u(0x84, 1)])]),
            (0x1011, [('INT_SUB', ebx, [ebx, c(1)]), ('INT_AND', ecx, [ecx, c(0xffffff00)])]),
            (0x1012, call(0x1013, 0x1000)),
            (0x1013, [('INT_ADD', edx, [edx, eax])]),
            (0x1014, ret_ops())]
        ends = [a for a, _ in rows[1:]] + [0x1015]
        return [(a, b - a, ops) for (a, ops), b in zip(rows, ends)]

    def test_self_calls_match_the_translation(self):
        """--self-calls: recursion and calls to another entry of the unit are C calls of the unit; a depth
        beyond FNL_CALL_DEPTH leaves through the dispatcher and still gives the same state."""
        insns = self.recursive_module(7)
        for a, n, ops in insns:  # every return site is an instruction of the module
            if ops[-1][0] == 'CALL':
                self.assertIn(a + n, {x[0] for x in insns})
        for mask, abi in ((7, False), (7, True), (0x1ff, False), (0x1ff, True)):
            insns = self.recursive_module(mask)
            for on in (False, True):
                srcs, info, n, entries = fnlevel_diff.sources(
                    insns, 0x1000, len(insns), [0x1000, 0x1010], abi_flags=abi, units=[(0x1000, insns)],
                    unit_calls=True, indirect_calls=True, chunk_calls=True, self_calls=on)
                self.assertEqual(info.get('self_calls', 0), 3 if on else 0)
                self.assertEqual('fnl_ucall(can_fnl_1000' in srcs[1], on)
                self.assertNotIn('0xe7ee', srcs[1])
                results = run_sources(self, insns, len(insns), srcs, n, entries, 77 + mask, abi,
                                      starts_at=[0x1000, 0x1010])
                for opt, _, out in results:
                    self.assertGreater(stat(out, "returned"), 350, f"{opt} {out}")

    def test_wrong_self_calls_are_caught(self):
        insns = self.recursive_module(7)
        real = fnlevel.self_call_sites
        def wrong_target(body, lo, entries):
            out, aliases, sites = real(body, lo, entries)
            return out, {s: 0x1000 if t == 0x1010 else t for s, t in aliases.items()}, sites
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        for name, patch in (('target', wrong_target), ('reload', None)):
            fnlevel.self_call_sites = patch or real
            try:
                srcs, _, n, entries = fnlevel_diff.sources(insns, 0x1000, len(insns), [0x1000, 0x1010],
                                                           units=[(0x1000, insns)], unit_calls=True, self_calls=True)
            finally:
                fnlevel.self_call_sites = real
            if not patch:  # EDX not reloaded after the recursive call
                srcs[1] = srcs[1].replace('rc_8=(uint32_t)rd(guest_regs+0x8,4); goto L_1004', 'goto L_1004')
                srcs[1] = re.sub(r'(PC == 0x1004u\) \{[^}]*?)rc_8=[^;]*; ', r'\1', srcs[1])
            text = "\n".join(srcs) + fnlevel_diff.harness(insns, len(insns), n, entries, fnlevel_diff.return_sites(insns),
                                                          trials=200, seed=3, abi_flags=False, starts_at=[0x1000])
            with tempfile.TemporaryDirectory() as d:
                for opt, rc, out in fnlevel_diff.compile_and_run(cc, d, name, text):
                    self.assertNotEqual(rc, 0, f"{name} {opt}: {out[:500]}")
                    self.assertNotIn('compile failed', out)

    def test_entry_hooks_run_at_unit_entry(self):
        """pcode2c --entry-hook on the function and a callee: the units call the hook when entered
        at their start (dispatcher, unit calls, indirect calls), the chunk at its label."""
        hits = 0
        for seed, abi in [(410, False), (411, True), (412, False), (413, True)]:
            rng = random.Random(seed)
            insns, count = build_module(rng, abi=abi)
            callees = [a for a, _, _ in insns[count:]]
            hooks = {0x1000: 'fnl_test_hook', callees[0]: 'fnl_test_hook'}
            units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]]
            srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=abi,
                                                          units=units, unit_calls=True, indirect_calls=True,
                                                          chunk_calls=True, unit_abi=dict.fromkeys(callees, False),
                                                          entry_hooks=hooks)
            self.assertEqual(srcs[1].count('fnl_test_hook(guest_regs, guest_mem)'), 2)
            results = run_sources(self, insns, count, srcs, n, entries, seed, abi,
                                  targets=callees * 2, target_pct=30)
            hits += min(stat(out, "hook_hits") for _, _, out in results)
        self.assertGreater(hits, 200)
        with self.assertRaises(ValueError):  # a hook inside the body is not supported
            fnlevel.build_unit(insns[:count], {0x1000}, {}, 't', {}, entry_hooks={0x1001: 'h'})

    def test_chunk_calls_off_leaves_the_output_unchanged(self):
        insns, count = build_module(random.Random(398))
        callees = [a for a, _, _ in insns[count:]]
        units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]]
        args = dict(units=units, unit_calls=True, indirect_calls=True, unit_abi=dict.fromkeys(callees, False))
        plain = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], **args)
        off = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], chunk_calls=False, **args)
        self.assertEqual(plain[0], off[0])
        self.assertNotIn('fnl_icall_chunk', plain[0][1])

    def test_unit_cut_by_a_chunk_boundary_is_entered_from_both_chunks(self):
        """A function longer than a chunk: the entries in its second chunk enter the unit too."""
        entered = 0
        for seed, abi in [(400, False), (401, True), (402, False), (403, True)]:
            insns, count = build_module(random.Random(seed), abi=abi)
            callees = [a for a, _, _ in insns[count:]]
            size = count // 2
            units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]]
            srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, size, [0x1000, *callees], abi_flags=abi,
                                                          units=units, unit_calls=True,
                                                          unit_abi=dict.fromkeys(callees, False))
            second = [e for e in entries if e >= 0x1000 + size and e < 0x1000 + count]
            if second:
                self.assertEqual(info.get('secondary_entries'), len(second), info)
                self.assertIn(f'case 0x{second[0]:x}u: can_fnl_1000(guest_regs, guest_mem); if (PC - ', srcs[1])
                entered += 1
            cc = find_cc()
            if not cc:
                self.skipTest("C compiler not available")
            text = "\n".join(srcs) + fnlevel_diff.harness(
                insns, size, n, entries, fnlevel_diff.return_sites(insns[:count]), trials=300, seed=seed,
                abi_flags=abi, starts_at=[0x1000] + second)
            with tempfile.TemporaryDirectory() as d:
                for opt, rc, out in fnlevel_diff.compile_and_run(cc, d, f"cut{seed}", text):
                    self.assertEqual(rc, 0, f"seed {seed} {opt}: {out[:3000]}")
        self.assertGreater(entered, 1)
        plain = fnlevel_diff.sources(insns, 0x1000, size, [0x1000, *callees], units=units)
        self.assertNotIn('secondary_entries', plain[1])  # static units (no --unit-calls): start chunk only

    def test_indirect_unit_calls_off_leaves_the_output_unchanged(self):
        insns, count = build_module(random.Random(350))
        callees = [a for a, _, _ in insns[count:]]
        units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]]
        args = dict(abi_flags=True, units=units, unit_calls=True, unit_abi=dict.fromkeys(callees, False))
        plain = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], **args)
        off = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], indirect_calls=False, **args)
        self.assertEqual(plain[0], off[0])
        self.assertNotIn('fnl_icall', plain[0][1])

    def thunk_module(self, rng, abi):
        """build_module with CALLINDs to the harness thunks (constant and loaded from guest
        memory, which random words fill with thunk addresses) and tail jumps to them."""
        insns, count = build_module(rng, abi=abi)
        thunks = [fnlevel_diff.THUNK_BASE + 16 * k for k in range(fnlevel_diff.NTHUNKS)]
        for k in rng.sample(range(count - 1), 9):
            a = insns[k][0]
            roll = rng.random()
            if roll < 0.45:
                ops = push_ret(a + 1) + [('COPY', u(0x80), [c(rng.choice(thunks))]), ('CALLIND', None, [u(0x80)])]
            elif roll < 0.85:  # call [global]: qgl* pointers, IAT slots
                ops = push_ret(a + 1) + [('LOAD', u(0x80), [LOADSP, c(0x3000 + 4 * rng.randrange(8))]),
                                         ('CALLIND', None, [u(0x80)])]
            else:              # jmp [imp]: the thunk returns to the caller of the function
                ops = [('COPY', u(0x84), [c(rng.choice(thunks))]), ('BRANCHIND', None, [u(0x84)])]
            insns[k] = (a, 1, ops)
        return insns, count, thunks

    def test_thunk_calls_match_the_translation(self):
        """--thunk-calls: units run host thunks in place (every harness thunk kind)."""
        sites = 0
        for seed, abi in [(s, False) for s in range(360, 366)] + [(s, True) for s in range(370, 374)]:
            insns, count, thunks = self.thunk_module(random.Random(seed), abi)
            callees = [a for a, _, _ in insns[count:]]
            units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]]
            srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=abi,
                                                          units=units, unit_calls=True, indirect_calls=True,
                                                          thunk_calls=True, unit_abi=dict.fromkeys(callees, False))
            sites += info['thunk_sites']
            self.assertIn('fnl_tcall(guest_regs, guest_mem)', srcs[1])
            results = run_sources(self, insns, count, srcs, n, entries, seed, abi,
                                  targets=thunks * 3 + callees, target_pct=30)
            for opt, rc, out in results:
                self.assertGreater(stat(out, "thunk_hits"), 50, f"seed {seed} {opt}: {out}")
        self.assertGreater(sites, 30)

    def test_thunk_calls_off_leaves_the_output_unchanged(self):
        insns, count, _ = self.thunk_module(random.Random(380), False)
        callees = [a for a, _, _ in insns[count:]]
        units = [(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]]
        args = dict(units=units, unit_calls=True, indirect_calls=True, unit_abi=dict.fromkeys(callees, False))
        plain = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], **args)
        off = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], thunk_calls=False, **args)
        on = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], thunk_calls=True, **args)
        self.assertEqual(plain[0], off[0])
        self.assertNotIn('fnl_tcall', plain[0][1])
        self.assertEqual(on[0][0], plain[0][0])  # the reference never changes

    def test_unit_table_lookup(self):
        units = sorted(random.Random(5).sample(range(0x401000, 0x530000), 700))
        lines, ind = fnlevel.unit_table('m', units)
        self.assertEqual(ind['bits'], 11)
        size = 1 << ind['bits']
        keys = [int(k[:-1], 16) if k != '0' else 0
                for l in lines if l.endswith(',') and not l.startswith(' [') for k in l[:-1].split(',')]
        self.assertEqual(len(keys), size)

        def find(pc):
            h = fnlevel.unit_hash(pc, ind['bits'])
            while True:
                if keys[h] == pc:
                    return True
                if keys[h] == 0:
                    return False
                h = (h + 1) % size
        self.assertTrue(all(find(t) for t in units))
        self.assertFalse(any(find(t + 1) for t in units if t + 1 not in units))
        self.assertEqual(fnlevel.put_unit_table(fnlevel.put_unit_table(['a', ''], lines), lines),
                         ['a'] + lines + [''])

    def test_unit_table_direct_targets(self):
        """--direct-target: a unit of another module is compared before the lookup; without it nothing changes"""
        plain, _ = fnlevel.unit_table('m', [0x401000], chunks=True)
        lines, _ = fnlevel.unit_table('m', [0x401000], chunks=True, direct={0x44f040: 'codsp_fnl_44f040'})
        added = [l for l in lines if l not in plain]
        self.assertEqual(added, ['extern FNL_UNIT void codsp_fnl_44f040(uint8_t *restrict, uint8_t *restrict);',
                                 ' if (PC == 0x44f040u) return fnl_ucall(codsp_fnl_44f040, guest_regs, guest_mem);'])
        self.assertEqual([l for l in lines if l not in added], plain)
        self.assertLess(lines.index(added[1]), next(k for k, l in enumerate(lines) if 'return fnl_icall_chunk(' in l))
        self.assertEqual(fnlevel.unit_table('m', [0x401000], chunks=True, direct={})[0], plain)

    def test_unit_table_module_calls(self):
        """--module-call: a PC of another module goes to the lookup of that module, before the own one"""
        plain, _ = fnlevel.unit_table('m', [0x20001000], chunks=True)
        spec = fnlevel.module_calls(['0x400000-1864000=codsp_fnl_icall'], 'm')
        lines, _ = fnlevel.unit_table('m', [0x20001000], chunks=True, modules=spec)
        added = [l for l in lines if l not in plain]
        self.assertEqual(added, [
            'FNL_HIDDEN int codsp_fnl_icall(uint8_t *restrict, uint8_t *restrict);',
            ' if (PC - 0x400000u < 0x1464000u) return codsp_fnl_icall(guest_regs, guest_mem);'])
        self.assertEqual([l for l in lines if l not in added], plain)
        self.assertLess(lines.index(added[1]), next(k for k, l in enumerate(lines) if 'return fnl_icall_chunk(' in l))
        for bad in ('0x400000=f', '5-4=f', '1-2=m_fnl_icall'):
            with self.assertRaises(SystemExit):
                fnlevel.module_calls([bad], 'm')

    def test_inlined_hle_at_call_sites(self):
        # callee 0 of build_module: five flag bytes, EAX += 1, ECX ^= ESI, XMM0 lane 1 = EAX, ret
        # (its RET pops into a temporary, not into 0x284, so no HLE_RET)
        body = ("const uint32_t eax = HLE_REG(0x0) + 1u, ecx = HLE_REG(0x4) ^ HLE_REG(0x18);\n"
                "FLAGS\nHLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x1204, eax);\n"
                "const uint32_t sp = HLE_REG(0x10); PC = hle_ld32(GR(sp)); HLE_SET(0x10, sp + 4u);\n")
        found = 0
        for seed in range(320, 326):
            insns, count = build_module(random.Random(seed))
            flags = [ins[0][1] for mn, o, ins in insns[count][2][:5]]
            setf = ' '.join(f'guest_regs[0x{f:x}] = {v};' for f, v in zip(FL, flags))
            unit = hle.HleUnit(0x2000, (hle.HleFunction(0x2000, body.replace('FLAGS', setf), 0, 'test callee'),))
            insns, count, srcs, info, n, entries = self.module_sources(random.Random(seed), False, unit)
            found += info['inlined_calls']
            if info['inlined_calls']:
                self.assertIn('can_fnl_2000_hle_2000_cs(guest_regs, guest_mem) && PC ==', srcs[1])
            run_sources(self, insns, count, srcs, n, entries, seed)
        self.assertGreater(found, 0)



class InlineCalleeTests(unittest.TestCase):
    """fnlevel --inline-callees: small callee units run as p-code copies inside their callers."""

    def setUp(self):
        self.saved = fnlevel.INLINE_CALLEES
        fnlevel.INLINE_CALLEES = 16

    def tearDown(self):
        fnlevel.INLINE_CALLEES = self.saved

    def x87_nested_module(self, rng, abi):
        """build_module, callee 0 doing x87 work and callee 1 calling callee 0 (a copy inside a copy)."""
        insns, count = build_module(rng, abi=abi)
        c0, c1, c2 = (a for a, _, _ in insns[count:])
        x87 = list(PUSH) + [('FLOAT2FLOAT', st(0), [r(0x1240)]), ('FLOAT_ADD', st(1), [st(0), st(1)]),
                            ('FLOAT2FLOAT', r(0x1220), [st(0)])] + list(POP)
        body0 = insns[count][2]
        insns[count] = (c0, 1, x87 + body0)
        insns[count + 1] = (c1, 1, [('INT_ADD', r(0x8), [r(0x8), c(3)])] + push_ret(c1 + 1)
                            + [('CALL', None, [('m', c0, 4)])])
        insns.insert(count + 2, (c1 + 1, 1, [('INT_XOR', r(0x0), [r(0x0), r(0x8)])] + ret_ops()))
        for k in rng.sample(range(count - 1), 4):  # calls of the x87 callee and of the calling one
            a = insns[k][0]
            insns[k] = (a, 1, push_ret(a + 1) + [('CALL', None, [('m', rng.choice((c0, c1)), 4)])])
        return insns, count, [c0, c1, c2]

    def sources(self, insns, count, callees, abi, unit_abi=False, **kw):
        units = [(0x1000, insns[:count])]
        tail = insns[count:]
        for a in callees:
            nxt = [t for t in callees if t > a]
            units.append((a, [x for x in tail if a <= x[0] < (nxt[0] if nxt else 1 << 32)]))
        return fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=abi, units=units,
                                    unit_calls=True, unit_abi=dict.fromkeys(callees, unit_abi), **kw)

    def test_inlined_callees_match_the_translation(self):
        copied = 0
        for seed, abi in [(s, False) for s in range(400, 405)] + [(s, True) for s in range(410, 414)]:
            insns, count = build_module(random.Random(seed), abi=abi)
            callees = [a for a, _, _ in insns[count:]]
            srcs, info, n, entries = self.sources(insns, count, callees, abi)
            copied += info.get('copied_calls', 0)
            if info.get('copied_calls'):
                self.assertNotIn('fnl_ucall(can_fnl_20', srcs[1].split('FNL_UNIT void can_fnl_1000(')[1]
                                 .split('#undef GR')[0])
            run_sources(self, insns, count, srcs, n, entries, seed, abi)
        self.assertGreater(copied, 10)

    def test_nested_and_x87_copies_match_the_translation(self):
        """A copy calls another unit (copied in turn) and keeps the x87 stack in place; conservative
        callees under an ABI caller; indirect calls and thunks on. (ABI callees would break the
        random callers, which read flags a callee set: test_copies_of_conservative_callees_keep_their_flags.)"""
        copied = 0
        for seed, abi in [(420, False), (421, False), (422, True), (423, True), (424, True)]:
            insns, count, callees = self.x87_nested_module(random.Random(seed), abi)
            srcs, info, n, entries = self.sources(insns, count, callees, abi, False,
                                                  indirect_calls=True, thunk_calls=True)
            copied += info.get('copied_calls', 0)
            run_sources(self, insns, count, srcs, n, entries, seed, abi)
        self.assertGreater(copied, 10)

    def test_copies_of_conservative_callees_keep_their_flags(self):
        """Under an ABI caller, the RETURN fallback of a copied callee without ABI flags writes the
        flags back; an ABI callee's copy leaves them, as its unit would."""
        insns, count, callees = self.x87_nested_module(random.Random(450), True)
        for unit_abi in (False, True):
            srcs = self.sources(insns, count, callees, True, unit_abi)[0]
            unit = srcs[1].split('FNL_UNIT void can_fnl_1000(')[1].split('#undef GR')[0]
            rets = [l for l in unit.splitlines() if 'ut_fffff000_1)' in l or 'PC=(uint32_t)ut_900_4' in l]
            copy_exits = [l for l in rets if 'PC=(uint32_t)ut_900_4' in l]
            self.assertTrue(copy_exits)
            flags = any('guest_regs+0x200,1' in l for l in copy_exits)
            self.assertEqual(flags, not unit_abi, unit_abi)

    def test_copy_compares_original_return_addresses(self):
        insns, count, callees = self.x87_nested_module(random.Random(430), False)
        fnlevel.INLINE_DEPTH, saved = 1, fnlevel.INLINE_DEPTH
        try:
            srcs, info, n, entries = self.sources(insns, count, callees, False)
        finally:
            fnlevel.INLINE_DEPTH = saved
        unit = srcs[1].split('FNL_UNIT void can_fnl_1000(')[1].split('#undef GR')[0]
        self.assertIn('goto L_e', unit)
        if f'fnl_ucall(can_fnl_{callees[0]:x}' in unit:  # callee 1's own call resumes at the original address
            self.assertIn(f'PC == 0x{callees[1] + 1:x}u', unit)
        self.assertNotRegex(unit, r'PC ?==? ?0x[ef][0-9a-f]{7}u')
        run_sources(self, insns, count, srcs, n, entries, 430)

    def test_off_leaves_the_output_unchanged(self):
        insns, count = build_module(random.Random(440))
        callees = [a for a, _, _ in insns[count:]]
        on = self.sources(insns, count, callees, True)
        fnlevel.INLINE_CALLEES = 0
        off = self.sources(insns, count, callees, True)
        plain = fnlevel_diff.sources(insns, 0x1000, count, [0x1000, *callees], abi_flags=True,
                                     units=[(0x1000, insns[:count])] + [(x[0], [x]) for x in insns[count:]],
                                     unit_calls=True, unit_abi=dict.fromkeys(callees, False))
        self.assertEqual(off[0], plain[0])
        self.assertEqual(on[0][0], off[0][0])
        self.assertNotIn('copied_calls', off[1])

    def test_inline_body_shapes(self):
        leaf = [(0x2000, 1, [('INT_ADD', r(0x0), [r(0x0), c(1)])]), (0x2001, 1, ret_ops())]
        self.assertEqual(fnlevel.inline_body(leaf, 0x2000, 8), leaf)
        self.assertIsNone(fnlevel.inline_body(leaf, 0x2000, 1))                     # too big
        out = [(0x2000, 1, [('BRANCH', None, [('m', 0x9000, 4)])])]
        self.assertIsNone(fnlevel.inline_body(out, 0x2000, 8))                      # leaves the function
        ind = [(0x2000, 1, [('COPY', u(0x80), [c(0x2000)]), ('BRANCHIND', None, [u(0x80)])])]
        self.assertIsNone(fnlevel.inline_body(ind, 0x2000, 8))
        calls = [(0x2000, 1, push_ret(0x2001) + [('CALL', None, [('m', 0x3000, 4)])]), (0x2001, 1, ret_ops())]
        self.assertEqual(fnlevel.inline_body(calls, 0x2000, 8), calls)
        self.assertFalse(fnlevel.is_leaf(calls))
        dead = leaf + [(0x2002, 1, [('BRANCH', None, [('m', 0x9000, 4)])])]      # unreachable tail is dropped
        self.assertEqual(fnlevel.inline_body(dead, 0x2000, 8), leaf)
        loop = [(0x2000, 1, [('CBRANCH', None, [('m', 0x2000, 4), r(0x206, 1)])]), (0x2001, 1, ret_ops())]
        self.assertFalse(fnlevel.loop_free(loop))
        self.assertTrue(fnlevel.loop_free(leaf))


def rep_insn(addr, kind, size):
    """Ghidra's REP MOVS/STOS p-code (see pcode2c.rep_string_shape)."""
    z = u(0x7000, 1)
    ops = [('INT_EQUAL', z, [r(0x4), c(0)]), ('CBRANCH', None, [('m', addr + 1, 4), z]),
           ('INT_SUB', r(0x4), [r(0x4), c(1)])]

    def step(reg, base):
        return [('COPY', u(base), [r(reg)]), ('INT_ADD', u(base + 0x10), [r(reg), c(size)]),
                ('INT_ZEXT', u(base + 0x20), [r(0x20a, 1)]), ('INT_MULT', u(base + 0x30), [c(2 * size), u(base + 0x20)]),
                ('INT_SUB', r(reg), [u(base + 0x10), u(base + 0x30)])]
    ops += step(0x1c, 0x7100)
    if kind == 'movs':
        ops += step(0x18, 0x7200) + [('LOAD', u(0x7300, size), [('c', 0x1a1, 4), u(0x7200)]),
                                     ('COPY', u(0x7310, size), [u(0x7300, size)])]
    else:
        ops += [('COPY', u(0x7310, size), [r(0x0, size)])]
    ops += [('STORE', None, [('c', 0x1a1, 4), u(0x7100), u(0x7310, size)]), ('BRANCH', None, [('m', addr, 4)])]
    return ops


def rep_module(rng, count=24):
    """Function at 0x1000: REP MOVS/STOS of every size between setups of ECX, ESI, EDI and DF."""
    insns, k = [], 0
    while k < count - 1:
        addr = 0x1000 + k
        roll = rng.random()
        if roll < 0.35:
            ops = rep_insn(addr, rng.choice(('movs', 'stos')), rng.choice((1, 2, 4)))
        elif roll < 0.5:   # overlapping copies: EDI near ESI
            ops = [('INT_ADD', r(0x1c), [r(0x18), c(rng.choice((-8, -4, -3, -1, 0, 1, 2, 4, 5, 64, 4096)))])]
        elif roll < 0.62:  # counts from 0 to large
            ops = [('INT_AND', r(0x4), [r(0x4), c(rng.choice((0, 1, 3, 0xff, 0xfff, 0x3fff, 0xffffffff)))])]
        elif roll < 0.7:
            ops = [('COPY', r(0x20a, 1), [c(rng.choice((0, 0, 1)), 1)])]
        elif roll < 0.8:   # destinations near the end of the folded window and of the address space
            ops = [('INT_OR', r(0x1c), [r(0x1c), c(rng.choice((0xff00, 0xfffffff0, 0x10000)))])]
        elif roll < 0.9:
            ops = [('INT_ADD', r(0x0), [r(0x0), c(rng.getrandbits(32))]),
                   ('STORE', None, [LOADSP, r(0x18), r(0x0)])]
        else:
            ops = [('CBRANCH', None, [('m', 0x1000 + rng.randrange(k + 1, count), 4), r(0x206, 1)])]
        insns.append((addr, 1, ops))
        k += 1
    insns.append((0x1000 + count - 1, 1, ret_ops()))
    return insns, count


def switch_module():
    """0x1000: ECX &= 1, EAX = 0x11111111, call 0x2000 (EAX = 0x2222); 0x1001: jmp [ecx*4 + 0x5000];
    case 0x1002: [0x40] = EAX, ret; case 0x1004: EDX = EAX, ret. A harness PE holds the table."""
    jmp = [('INT_MULT', u(0x100), [r(0x4), c(4)]), ('INT_ADD', u(0x110), [c(0x5000), u(0x100)]),
           ('LOAD', u(0x120), [LOADSP, u(0x110)]), ('BRANCHIND', None, [u(0x120)])]
    insns = [(0x1000, 1, [('INT_AND', r(0x4), [r(0x4), c(1)]), ('COPY', r(0x0), [c(0x11111111)])]
              + push_ret(0x1001) + [('CALL', None, [('m', 0x2000, 4)])]),
             (0x1001, 1, jmp),
             (0x1002, 1, [('STORE', None, [LOADSP, c(0x40), r(0x0)])]), (0x1003, 1, ret_ops()),
             (0x1004, 1, [('COPY', r(0x8), [r(0x0)])]), (0x1005, 1, ret_ops()),
             (0x2000, 1, [('COPY', r(0x0), [c(0x2222)])] + ret_ops())]
    table = bytes.fromhex('02100000' '04100000')

    def rva_to_offset(rva):
        a = (rva + fnlevel_diff.PE.image_base) & 0xffffffff
        if 0x5000 <= a < 0x5008:
            return a - 0x5000
        raise ValueError(rva)
    pe = SimpleNamespace(**vars(fnlevel_diff.PE), data=table, rva_to_offset=rva_to_offset)
    return insns, pe


class SwitchDispatchTests(unittest.TestCase):
    def test_cases_see_the_registers_a_callee_wrote(self):
        # EAX is read only by the cases: the call must reload it because the cases are successors
        insns, pe = switch_module()
        srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, 6, [0x1000], pe=pe)
        self.assertEqual((info["switch_sites"], info["switch_cases"]), (1, 2))
        resume = srcs[1][srcs[1].index("fnl_call(can_chunk_1)"):]
        self.assertIn("rc_0=(uint32_t)rd(guest_regs+0x0,4);", resume.split("goto L_1001;")[0])
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        text = "\n".join(srcs) + fnlevel_diff.harness(insns, 6, n, entries, [0x1001], trials=300, seed=4,
                                                      abi_flags=False, tables={0x5000: [0x1002, 0x1004]})
        with tempfile.TemporaryDirectory() as d:
            results = fnlevel_diff.compile_and_run(cc, d, "sw", text, fnlevel_diff.bitwise_opts(cc))
        for opt, rc, out in results:
            self.assertEqual(rc, 0, f"{opt}: {out[:3000]}")
            self.assertGreater(stat(out, "switch_hits"), 100, out)


class RepStringTests(unittest.TestCase):
    def test_shapes(self):
        for kind in ('movs', 'stos'):
            for size in (1, 2, 4):
                ops = rep_insn(0x1000, kind, size)
                self.assertEqual(pcode2c.rep_string_shape(0x1000, 1, ops),
                                 (kind, size, None if kind == 'movs' else ('r', 0x0, size)))
        ops = rep_insn(0x1000, 'movs', 4)
        bad = [ops[:2] + [('INT_SUB', r(0x4, 2), [r(0x4, 2), c(1, 2)])] + ops[3:],     # CX count
               ops[:3] + [('COPY', u(0x7100), [r(0x8)])] + ops[4:],                     # not EDI
               ops[:-1] + [('BRANCH', None, [('m', 0x1001, 4)])],                       # no loop
               ops[:9] + [('INT_ADD', u(0x7100), [r(0x18), c(4)])] + ops[10:]]          # clobbered temp
        for b in bad:
            self.assertIsNone(pcode2c.rep_string_shape(0x1000, 1, b))

    def test_default_output_is_unchanged(self):
        insns, count = rep_module(random.Random(1))
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = count
        try:
            args = dict(x87_virtual_stack=True, x87_value_cache=True, fast_entry_chunks='all',
                        function_entries=[0x1000], fast_direct_calls=True)
            plain = pcode2c.generate(insns, {}, fnlevel_diff.PE, 'T.exe', 't', **args)
            off = pcode2c.generate(insns, {}, fnlevel_diff.PE, 'T.exe', 't', rep_string_fast=False, **args)
            on = pcode2c.generate(insns, {}, fnlevel_diff.PE, 'T.exe', 't', rep_string_fast=True, **args)
        finally:
            pcode2c.CHUNK = saved
        self.assertEqual(plain, off)
        self.assertNotIn('memmove', plain[0][0])
        self.assertIn('memmove(rep_pd', on[0][0])

    def check(self, seeds, unit):
        sites = 0
        for seed in seeds:
            insns, count = rep_module(random.Random(seed))
            srcs, info, n, entries = fnlevel_diff.sources(insns, 0x1000, count, [0x1000], rep_fast=True,
                                                          units=None if unit else [])
            self.assertIn('memmove(rep_pd', srcs[1]) if any(
                pcode2c.rep_string_shape(a, 1, o) and pcode2c.rep_string_shape(a, 1, o)[0] == 'movs'
                for a, _, o in insns) else None
            sites += len(info.get('rep_fast', ())) if unit else 1
            results = run_sources(self, insns, count, srcs, n, entries or [0x1000], seed, trials=600,
                                  starts_at=[0x1000])
            self.assertGreater(stat(results[0][2], "returned"), 100, results[0][2])
        self.assertGreater(sites, 0)

    def test_rep_fast_in_units_matches_the_loop(self):
        self.check(range(400, 408), unit=True)

    def test_rep_fast_in_chunks_matches_the_loop(self):
        self.check(range(410, 416), unit=False)


PCODE = next((p for p in (ROOT / ".local/builds/fnlevel/codsp.pcode", ROOT / "recomp_out/codsp.pcode")
              if p.exists()), None)
HOT = [0x5070e0, 0x5061b0, 0x5065e0, 0x4fcae0]


@unittest.skipUnless(PCODE and os.environ.get("FNLEVEL_REAL") == "1",
                     "set FNLEVEL_REAL=1 (needs the private CoDSP p-code; several minutes)")
class RealFunctionTests(unittest.TestCase):
    """Hot CoDSP functions (heavy scene) on random states; callees are stubs."""

    def check(self, abi):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        for lo, info, results in fnlevel_diff.verify_functions(PCODE, HOT, trials=150, seed=7,
                                                              abi_flags=abi, cc=cc):
            for opt, rc, out in results:
                self.assertEqual(rc, 0, f"{lo:x} {opt}: {out[:3000]}")
                self.assertGreater(stat(out, "rounds"), 100, f"{lo:x} {opt}: {out}")

    def test_hot_functions_conservative(self):
        self.check(False)

    def test_hot_functions_abi_flags(self):
        self.check(True)

    def test_switch_dispatch(self):
        """0x463880 (script interpreter, 15 switches) with its jump tables from the binary."""
        cc = find_cc()
        exe = ROOT / ".local/private/Call of Duty Deluxe Edition/CoDSP.exe"
        if not cc or not exe.exists():
            self.skipTest("C compiler or CoDSP.exe not available")
        saved = fnlevel.DSLOTS
        fnlevel.DSLOTS = True
        try:
            for lo, info, results in fnlevel_diff.verify_functions(PCODE, [0x463880], trials=150, seed=7,
                                                                  abi_flags=True, cc=cc, pe=exe):
                self.assertEqual(info["switch_sites"], 15)
                for opt, rc, out in results:
                    self.assertEqual(rc, 0, f"{lo:x} {opt}: {out[:3000]}")
                    self.assertGreater(stat(out, "switch_hits"), 1000, f"{lo:x} {opt}: {out}")
        finally:
            fnlevel.DSLOTS = saved

    # Units whose HLE entries make calls: alone, the reference and the candidate stop at a CALL
    # to an absent function differently, so they are checked with their real callees.
    HLE_CALLEES = {0x498fc0: (0x498b70, 0x498ce0, 0x49cfd0, 0x498520), 0x506dd0: (0x5061b0,), 0x5070e0: (0x5061b0,),
                   0x506fe0: (0x5061b0,), 0x507b80: (0x5061b0,)}
    HLE_TRIALS = {0x49aaf0: 20, 0x5070e0: 30}  # slow units

    def check_hle_unit(self, unit):
        """A hand-written unit against the unoptimized translation (see fnlevel_diff --ref-optnone)."""
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        callees = self.HLE_CALLEES.get(unit, ())
        saved = fnlevel.DSLOTS
        fnlevel.DSLOTS = True
        try:
            for lo, info, results in fnlevel_diff.verify_functions(
                    PCODE, [unit], trials=self.HLE_TRIALS.get(unit, 150), seed=9, abi_flags=True, cc=cc,
                    hle_module="codsp", ref_optnone=True, callees=callees, unit_calls=bool(callees),
                    special_fp=0 if callees else None, hle_starts_only=unit in (0x506dd0, 0x5070e0, 0x506fe0, 0x507b80)):
                for opt, rc, out in results:
                    self.assertEqual(rc, 0, f"{lo:x} {opt}: {out[:3000]}")
                    self.assertGreaterEqual(stat(out, "hle_runs"), 20, f"{lo:x} {opt}: {out}")
        finally:
            fnlevel.DSLOTS = saved


class HleRegistrationTests(unittest.TestCase):
    def test_a_unit_with_another_units_hle_entry_is_refused(self):
        registry = hle.registry("codsp")
        lost = {k: v for k, v in registry.items() if k != 0x507b80}
        unit = (0x507b80, (["x"], [0x507b80, 0x507c09], {}))
        with self.assertRaisesRegex(SystemExit, "507b80: holds HLE entries.*507c09"):
            list(fnlevel.with_hle([unit], "codsp", lost))
        plain = (0x401000, (["x"], [0x401000], {}))
        self.assertEqual(list(fnlevel.with_hle([plain], "codsp", registry)), [plain])


for _unit in sorted(lo for lo, u in hle.registry("codsp").items() if not any(f.runtime for f in u.functions)):  # one test per unit: they run in parallel and name the unit
    setattr(RealFunctionTests, f"test_hle_unit_{_unit:x}", lambda self, unit=_unit: self.check_hle_unit(unit))


if __name__ == "__main__":
    unittest.main()
