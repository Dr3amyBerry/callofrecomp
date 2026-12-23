"""Translation-time renaming of the x87 register stack (exact, opt-in).

Ghidra models ST0..ST7 as eight fixed 10-byte registers at 0x1100+16*k and
implements every push/pop/FXCH as COPYs that rotate all slots. Translated
literally that is ~8 ten-byte memory moves per FLD/FSTP.

Inside a straight-line run of eligible instructions this keeps a map
logical slot -> physical slot instead: slot-to-slot COPYs only update the
map, reads/writes go to the mapped physical slot, and the canonical layout
is restored (a parallel move) before every exit from the run: branches,
calls, returns, chunk exits, ineligible instructions. The values themselves
never change, so the result is bit-identical at every observable point.

Entering the middle of a run via the dispatcher or a branch must see the
canonical layout: those instructions are emitted a second time in canonical
form ("slow lane", labelled L_<addr>), chaining until the next instruction
whose fast-lane entry map is the identity.

With --x87-double-slots (width 8) every slot holds a binary64 double in its
first 8 bytes instead of an Intel binary80: moves are 8-byte copies and a
cached value is materialized with a plain double store.

Known limit: a host fault (guest memory access) in the middle of a run sees
renamed physical slots. Translated code already elides most per-instruction
PC stores, so fault resumption with exact x87 state was not modelled before.
"""
from __future__ import annotations

FIRST = 0x1100
STEP = 16
WIDTH = 10
SLOTS = tuple(FIRST + STEP * k for k in range(8))
LAST_END = FIRST + STEP * 8


def slot_index(v):
    """Logical slot 0..7 for an exact x87 register varnode, else None."""
    if v is None or v[0] != 'r' or v[2] != WIDTH:
        return None
    off = v[1] - FIRST
    if 0 <= off < STEP * 8 and off % STEP == 0:
        return off // STEP
    return None


def touches_stack(v):
    return v is not None and v[0] == 'r' and v[1] < LAST_END and FIRST < v[1] + v[2]


def eligible(ops, removed=frozenset(), rel_targets=frozenset()):
    """Instruction can run with a renamed stack: every stack access is an exact
    slot, no CALLOTHER/unknown op can observe R, no internal p-code labels."""
    if rel_targets:
        return False
    for i, (mn, out, ins) in enumerate(ops):
        if i in removed:
            continue
        if mn == 'CALLOTHER':
            return False
        for v in [out, *ins]:
            if touches_stack(v) and slot_index(v) is None:
                return False
    return True


IDENTITY = (tuple(range(8)), {})


def is_identity(state):
    return state[0] == IDENTITY[0] and not state[1]


def feasible(src_loc, dst_loc):
    """A state with map src_loc can be turned into one with map dst_loc:
    logical slots that share a physical slot in dst share one in src too
    (their values are then provably equal)."""
    need = {}
    for k, q in enumerate(dst_loc):
        if need.setdefault(q, src_loc[k]) != src_loc[k]:
            return False
    return True


def uses_stack(ops, removed=frozenset()):
    return any(touches_stack(v) for i, (_, out, ins) in enumerate(ops)
               if i not in removed for v in [out, *ins])


class VirtualStack:
    """Logical->physical slot map plus an optional binary64 value cache.

    Value cache (when `values`): a slot or 10-byte temporary written with
    d2f(E,10) keeps E in a C double instead; reads through f2d(.,10) use it.
    f2d(d2f(x,10),10) == x for every binary64 except signalling NaNs, which
    come back quiet (exhaustively checked per exponent/sign + 20M random).
    Values not produced by arithmetic are therefore read through x87_q().
    Raw (bit) reads and every exit materialize d2f(E,10) exactly as before.
    width 8 (double slots): slots and cached values are binary64 already,
    so materializing is a double store and cached values are always quiet.
    """

    def __init__(self, base='R', values=False, width=WIDTH):
        self.base = base
        self.values = values
        self.width = width
        self.loc = list(range(8))  # logical -> physical
        self.seq = 0
        self.cache = {}   # physical -> [var, dirty, safe]
        self.tcache = {}  # temp varnode -> [var, dirty, safe]
        self.vars = []

    def identity(self):
        """Canonical layout with nothing cached: memory is the full state."""
        return self.loc == list(range(8)) and not self.cache

    def reset(self):
        self.loc = list(range(8))
        self.cache.clear()
        self.tcache.clear()

    def new_var(self):
        name = f'x87d{len(self.vars)}'
        self.vars.append(name)
        return name

    def materialize_code(self):
        """Store dirty cached values some logical slot still references.
        No state change: also used on conditional exit paths."""
        live, w = set(self.loc), self.width
        return ' '.join(f'wr({self.base}+0x{SLOTS[p]:x},{w},d2f({rec[0]},{w}));'
                        for p, rec in sorted(self.cache.items()) if rec[1] and p in live)

    def phys(self, logical):
        return SLOTS[self.loc[logical]]

    def alias(self, dst, src):
        self.loc[dst] = self.loc[src]

    def dest(self, logical):
        """Physical slot a write to `logical` may use without clobbering others.
        Any cached value of the returned slot is dropped (caller writes it)."""
        p = self.loc[logical]
        if self.loc.count(p) > 1:
            used = set(self.loc)
            p = next(q for q in range(8) if q not in used)
            self.loc[logical] = p
        self.cache.pop(p, None)
        return SLOTS[p]

    def flush_code(self):
        """C statements restoring the canonical layout (does not reset)."""
        mat = self.materialize_code()
        perm = self._permute_code()
        code = ' '.join(x for x in (mat, perm) if x)
        return '{ ' + code + ' }' if code else ''

    # ---- states across control flow (--x87-vstack-cfg) ----
    def snapshot(self):
        """Immutable (loc, cache) of the current state; temporaries excluded."""
        return (tuple(self.loc), {p: tuple(r) for p, r in self.cache.items()})

    def load(self, state):
        loc, cache = state
        self.loc = list(loc)
        self.cache = {p: list(r) for p, r in cache.items()}
        self.tcache.clear()

    def can_transfer(self, src, dst):
        """transfer_code(src, dst) exists: aliases agree, and with binary80
        slots every value dst caches is cached in src (a binary80 slot is not
        exactly a double)."""
        if not feasible(src[0], dst[0]):
            return False
        return self.width == 8 or all(src[0][k] in src[1] for k, q in enumerate(dst[0]) if q in dst[1])

    def transfer_code(self, src, dst):
        """C statements turning state `src` into state `dst` (see feasible).

        dst physical slots get the value of the logical slot that src keeps in
        the same logical position: from a cached double (written as the slot's
        stored form) or from src's physical slot (a parallel move). dst cached
        slots ("phi" doubles) are assigned last, through block temporaries, so
        sources are all read before anything is written. No state change.
        """
        sl, sc = src
        dl, dc = dst
        b, w = self.base, self.width
        need = {}
        for k, q in enumerate(dl):
            need[q] = sl[k]
        temps, phis, moves, writes = [], [], {}, []
        for q, s in sorted(need.items()):
            rec = sc.get(s)
            if q in dc:
                if rec is not None:
                    val = rec[0] if rec[2] else f'x87_q({rec[0]})'
                elif w == 8:
                    val = f'f2d(rd({b}+0x{SLOTS[s]:x},8),8)'
                else:
                    raise ValueError('binary80 slot loaded into a cached double')
                if val != dc[q][0]:
                    self.seq += 1
                    t = f'x87t{self.seq}'
                    temps.append(f'double {t}={val};')
                    phis.append(f'{dc[q][0]}={t};')
            elif rec is not None:
                writes.append(f'wr({b}+0x{SLOTS[q]:x},{w},d2f({rec[0]},{w}));')
            elif s != q:
                moves[q] = s
        code = ' '.join(x for x in (' '.join(temps), self._moves_code(moves),
                                    ' '.join(writes), ' '.join(phis)) if x)
        return '{ ' + code + ' }' if code else ''

    def _permute_code(self):
        # dest physical slot -> source (physical int, or parked scratch name).
        pending = {d: s for d, s in enumerate(self.loc) if d != s}
        return self._moves_code(pending)

    def _moves_code(self, pending):
        """Parallel move between physical slots: {dest: source}."""
        if not pending:
            return ''
        b, w = self.base, self.width
        lines = []
        while pending:
            read = set(pending.values())
            ready = next((d for d in pending if d not in read), None)
            if ready is None:
                # Only cycles remain: park one slot, redirect its readers.
                d = next(iter(pending))
                self.seq += 1
                name = f'x87v{self.seq}'
                lines.append(f'u128 {name}=rd({b}+0x{SLOTS[d]:x},{w});')
                pending = {e: (name if s == d else s) for e, s in pending.items()}
                continue
            s = pending.pop(ready)
            src = s if isinstance(s, str) else f'rd({b}+0x{SLOTS[s]:x},{w})'
            lines.append(f'wr({b}+0x{SLOTS[ready]:x},{w},{src});')
        return ' '.join(lines)
