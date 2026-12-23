#include "recomp_rt.h"
#include "dispatch_index.h"
#include <stdio.h>
#include <string.h>
static dispatch_index index_table;
static dispatch_index other_index;
static unsigned call_value;
static void mark_a(void) { call_value += 3; }
static void mark_b(void) { call_value += 5; }
static void mark_c(void) { call_value += 7; }

/* dispatch_index_find exactly as it was before FULL pages (page[] then held
   only chunk + 1): the reference the new index must match on every PC. */
static uint16_t old_page[1u << 20];
static void old_build(const recomp_chunk *chunks, int count) {
    memset(old_page, 0, sizeof old_page);
    for (int i = 0; i < count; i++) {
        if (chunks[i].end <= chunks[i].start) continue;
        uint32_t end = (chunks[i].end - 1) >> 12;
        for (uint32_t p = chunks[i].start >> 12; p <= end; p++) old_page[p] = (uint16_t)(i + 1);
    }
}
static int old_find(const recomp_chunk *chunks, int count, uint32_t pc) {
    unsigned cached = old_page[pc >> 12];
    if (!cached) return -1;
    int candidate = (int)cached - 1;
    if (candidate < count && pc >= chunks[candidate].start && pc < chunks[candidate].end) return candidate;
    if (candidate > 0 && candidate < count && pc >= chunks[candidate - 1].start
        && pc < chunks[candidate - 1].end) return candidate - 1;
    int lo = 0, hi = count - 1;
    while (lo <= hi) {
        int mid = (lo + hi) / 2;
        if (pc < chunks[mid].start) hi = mid - 1;
        else if (pc >= chunks[mid].end) lo = mid + 1;
        else return mid;
    }
    return -1;
}
static uint64_t rng_state = UINT64_C(0x9e3779b97f4a7c15);
static uint32_t rng32(void) {
    rng_state ^= rng_state << 13; rng_state ^= rng_state >> 7; rng_state ^= rng_state << 17;
    return (uint32_t)(rng_state >> 16);
}
/* PCs that stress page edges and chunk edges, plus uniform ones. */
static uint32_t probe_pc(const recomp_chunk *chunks, int count) {
    uint32_t r = rng32();
    if (count && (r & 3) != 0) {
        const recomp_chunk *c = &chunks[rng32() % (unsigned)count];
        uint32_t base;
        switch (r >> 2 & 7) {
        case 0: base = c->start; break;
        case 1: base = c->end; break;
        case 2: base = c->start & ~4095u; break;
        case 3: base = (c->end + 4095u) & ~4095u; break;
        case 4: base = c->end & ~4095u; break;
        default: base = c->start + (c->end > c->start ? rng32() % (c->end - c->start) : 0); break;
        }
        return base + (uint32_t)((int32_t)(rng32() % 9) - 4);
    }
    return rng32();
}
/* FULL/SPLIT shortcut vs the old lookup on random sorted layouts: sparse,
   dense (several chunks per page), page aligned, empty, huge and overlapping
   chunks, contiguous chunks like the game's, the top of the address space
   and the 4096-chunk limit of guest.c. */
static int randomized_fast_pages(void) {
    static recomp_chunk layout[4096];
    static dispatch_index idx;
    unsigned long long contiguous_pages = 0, contiguous_fast = 0;
    for (int round = 0; round < 500; round++) {
        int count = round == 0 ? 0 : round == 1 ? 4096 : (int)(rng32() % (round & 1 ? 64 : 4096)) + 1;
        uint32_t style = round == 1 ? 6 : rng32() % 7;
        uint64_t pc = style == 4 ? UINT64_C(0x100000000) - (uint64_t)count * 0x800u - 0x10000u
                                 : (uint64_t)(rng32() % 0x01000000u);
        int n = 0;
        for (; n < count; n++) {
            uint32_t length;
            switch (style) {
            case 0: length = 1 + rng32() % 0x300u; break;             /* many per page */
            case 1: length = 0x1000u * (1 + rng32() % 6); break;      /* page multiples */
            case 2: length = rng32() % 3 == 0 ? 0 : rng32() % 0x9000u; break; /* empty chunks */
            case 5: length = 0x800u + rng32() % 0x6000u; break;        /* overlapping, see below */
            case 6: length = 0x100u + rng32() % 0x8000u; break;        /* contiguous, like the game */
            default: length = 1 + rng32() % 0x7ffu; break;
            }
            if (style == 1 && (pc & 4095u) && rng32() % 2) pc = (pc + 4095u) & ~UINT64_C(4095);
            if (pc + length > UINT64_C(0xffffffff)) break;
            layout[n] = (recomp_chunk){(uint32_t)pc, (uint32_t)(pc + length), 0};
            /* Overlaps (starts stay sorted) never occur in guest.c, but the
               old lookup still defines an answer and the index must match. */
            pc += style == 5 ? 1 + rng32() % length : length;
            if (style != 6 && rng32() % 4 == 0) pc += rng32() % (style == 1 ? 0x3000u : 0x200u);
        }
        count = n;
        /* Stale split[] values from earlier rounds stay in idx on purpose. */
        dispatch_index_build(&idx, layout, count);
        old_build(layout, count);
        /* Pages a runtime handles first must lose only the shortcut. */
        uint32_t unmarked = count ? layout[rng32() % (unsigned)count].start : 0;
        dispatch_index_unmark_full(&idx, unmarked);
        for (int probe = 0; probe < 20000; probe++) {
            uint32_t q = probe_pc(layout, count);
            int reference = old_find(layout, count, q);
            int found = dispatch_index_find(&idx, layout, count, q);
            int fast = dispatch_index_fast(&idx, layout, q);
            if (found != reference) {
                fprintf(stderr, "find mismatch round %d pc %08x: %d vs old %d\n", round, q, found, reference);
                return 30;
            }
            if (fast >= 0 && fast != reference) {
                fprintf(stderr, "fast mismatch round %d pc %08x: %d vs old %d\n", round, q, fast, reference);
                return 31;
            }
            if (fast >= 0 && (q >> 12) == (unmarked >> 12)) return 32;
        }
        /* The shortcut is not silently lost: every FULL or two-chunk page
           (other than the unmarked one) takes it, and on such a page every
           PC agrees with the old lookup. */
        for (uint32_t p = 0; p < (1u << 20); p++) {
            if (!old_page[p] || p == (unmarked >> 12)) continue;
            int i = old_page[p] - 1;
            uint64_t page_start = (uint64_t)p << 12, page_end = page_start + 4096;
            int full = layout[i].start <= page_start && layout[i].end >= page_end;
            int split = !full && i > 0 && layout[i].start > page_start && layout[i].end >= page_end
                && layout[i - 1].start <= page_start && layout[i - 1].end >= layout[i].start;
            if (style == 6) { contiguous_pages++; contiguous_fast += full || split; }
            if ((full || split) != (dispatch_index_fast(&idx, layout, (uint32_t)page_start) >= 0)) {
                fprintf(stderr, "shortcut lost/extra round %d page %05x\n", round, p);
                return 34;
            }
            if (full || split)
                for (uint32_t off = 0; off < 4096; off += 1 + rng32() % 61)
                    if (dispatch_index_fast(&idx, layout, (uint32_t)page_start + off)
                            != old_find(layout, count, (uint32_t)page_start + off)) return 35;
        }
    }
    printf("contiguous layouts: %llu of %llu code pages take the shortcut\n",
           contiguous_fast, contiguous_pages);
    return 0;
}

int main(void) {
    recomp_chunk chunks[] = {{0x1000,0x1800,0},{0x1800,0x2800,0},{0x4000,0x5000,0}};
    dispatch_index_build(&index_table,chunks,3);
    uint32_t pcs[] = {0,0x1000,0x17ff,0x1800,0x27ff,0x2800,0x3800,0x4000,0x4fff,0x5000,0xffffffff};
    int expected[] = {-1,0,0,1,1,-1,-1,2,2,-1,-1};
    for(unsigned i=0;i<sizeof pcs/sizeof *pcs;i++)
        if(dispatch_index_find(&index_table,chunks,3,pcs[i])!=expected[i])return 1;
    // Reference scan over many small sorted chunks, with page collisions and
    // gaps: the cached final chunk may be multiple entries after the target.
    recomp_chunk dense[170];
    uint32_t cursor=0x6100u;
    for(int i=0;i<170;i++){
        cursor+=(i%7==0)?13u:0u;
        uint32_t length=(uint32_t)(21+i%79);
        dense[i]=(recomp_chunk){cursor,cursor+length,0};
        cursor+=length;
    }
    dispatch_index_build(&index_table,dense,170);
    for(uint32_t pc=0x60f0u;pc<cursor+80u;pc++){
        int reference=-1;
        for(int k=0;k<170;k++)
            if(pc>=dense[k].start && pc<dense[k].end){reference=k;break;}
        if(dispatch_index_find(&index_table,dense,170,pc)!=reference){
            fprintf(stderr,"Mismatch in colliding page at %08x expected %d\n",pc,reference);
            return 4;
        }
    }
    // A high address must not alias entries near zero, including gaps.
    recomp_chunk high[]={{0x00000010u,0x00000080u,0},
                         {0xffffe800u,0xfffff000u,0},
                         {0xfffff020u,0xffffffffu,0}};
    dispatch_index_build(&index_table,high,3);
    uint32_t high_pc[]={0u,0x10u,0x7fu,0x80u,0xffffe800u,0xffffefffu,
                        0xfffff000u,0xfffff020u,0xfffffffeu,0xffffffffu};
    int high_expect[]={-1,0,0,-1,1,1,-1,2,2,-1};
    for(unsigned i=0;i<sizeof high_pc/sizeof *high_pc;i++)
        if(dispatch_index_find(&index_table,high,3,high_pc[i])!=high_expect[i])return 5;
    // Rebuild after DLL unload/reload must erase old page entries and indices.
    dispatch_index_build(&index_table,chunks+2,1);
    if(dispatch_index_find(&index_table,chunks+2,1,0x1000)!=-1 ||
       dispatch_index_find(&index_table,chunks+2,1,0x4000)!=0)return 2;
    dispatch_index_build(&index_table,0,0);
    if(dispatch_index_find(&index_table,0,0,0x4000)!=-1)return 3;
    // Opt-in last-block cache must be fully equivalent to the page index
    // over all original boundary, gap, and shared-page cases.
    dispatch_recent recent = { .generation = 0, .last_chunk = -1 };
    dispatch_index_build(&index_table, chunks, 3);
    for (unsigned repeat = 0; repeat < 4; ++repeat)
        for (unsigned i = 0; i < sizeof pcs / sizeof *pcs; i++) {
            uint32_t pc = pcs[i];
            int baseline = dispatch_index_find(&index_table, chunks, 3, pc);
            int hinted = dispatch_index_find_recent(&index_table, chunks, 3,
                                                    pc, &recent);
            if (baseline != hinted || hinted != expected[i]) return 6;
        }

    // Many small chunks inside one 4 KiB page exercise the exact-range
    // fallback, while repeatedly looking up the same chunk exercises hits.
    dispatch_index_build(&index_table, dense, 170);
    for (int repeat = 0; repeat < 3; repeat++) {
        for (uint32_t pc = 0x60f0u; pc < cursor + 80u; pc++) {
            int baseline = dispatch_index_find(&index_table, dense, 170, pc);
            for (int again = 0; again < 4; again++)
                if (dispatch_index_find_recent(&index_table, dense, 170,
                                               pc, &recent) != baseline) return 7;
        }
    }

    // Module unload/reload can change an index even if the new entry uses
    // exactly the same chunk index. Never reuse the prior generation.
    uint64_t previous_generation = index_table.generation;
    dispatch_index_build(&index_table, high, 3);
    if (index_table.generation == previous_generation) return 8;
    for (unsigned i = 0; i < sizeof high_pc / sizeof *high_pc; ++i)
        if (dispatch_index_find_recent(&index_table, high, 3,
                                       high_pc[i], &recent) != high_expect[i])
            return 9;
    dispatch_index_build(&index_table, 0, 0);
    if (dispatch_index_find_recent(&index_table, 0, 0,
                                   0xffffefffu, &recent) != -1)
        return 10;

    // Reentrant guest_run frames must not share a hint. A fresh stack frame
    // with its own hint must observe the same range, independently.
    dispatch_recent nested = { .generation = 0, .last_chunk = -1 };
    dispatch_index_build(&index_table, chunks, 3);
    for (uint32_t pc = 0x1000u; pc < 0x1010u; pc++)
        if (dispatch_index_find_recent(&index_table, chunks, 3, pc, &nested) != 0
            || dispatch_index_find_recent(&index_table, chunks, 3, pc, &recent) != 0)
            return 11;
    // Complete-entry hints retain the exact target as well as the range.
    dispatch_entry_recent entry = { .last_chunk = -1 };
    for (int i=0;i<170;i++) dense[i].fn=(i%3==0?mark_a:i%3==1?mark_b:mark_c);
    dispatch_index_build(&index_table,dense,170);
    for (int repeat=0;repeat<3;repeat++)
        for (uint32_t pc=0x60f0u;pc<cursor+80u;pc++) {
            int expected_index=-1;
            for (int i=0;i<170;i++)
                if(pc>=dense[i].start && pc<dense[i].end){expected_index=i;break;}
            for (int again=0;again<4;again++) {
                int got=dispatch_index_find_entry(&index_table,dense,170,pc,&entry);
                if(got!=expected_index)return 12;
                if(got>=0) {
                    if(entry.entry.start!=dense[got].start || entry.entry.end!=dense[got].end ||
                       entry.entry.fn!=dense[got].fn)return 13;
                    call_value=0;dense[got].fn();unsigned expected_call=call_value;
                    call_value=0;entry.entry.fn();if(call_value!=expected_call)return 14;
                }
            }
        }
    // Independent lookup hints retain separate complete entries.
    dispatch_entry_recent inner_entry={ .owner=&index_table, .last_chunk=-1 };
    if(dispatch_index_find_entry(&index_table,dense,170,dense[0].start,&entry)!=0)return 20;
    if(dispatch_index_find_entry(&index_table,dense,170,dense[169].start,&inner_entry)!=169)return 21;
    if(entry.last_chunk!=0 || entry.entry.fn!=dense[0].fn)return 22;
    // Same slot/range but a different callback after an in-place reload.
    recomp_chunk reload[]={{0x1000,0x2000,mark_a}};
    dispatch_index_build(&index_table,reload,1);
    if(dispatch_index_find_entry(&index_table,reload,1,0x1100,&entry)!=0 || entry.entry.fn!=mark_a)return 15;
    reload[0].fn=mark_b;
    dispatch_index_build(&index_table,reload,1);
    if(dispatch_index_find_entry(&index_table,reload,1,0x1100,&entry)!=0 || entry.entry.fn!=mark_b)return 16;
    // Separate indexes can have equal generation numbers; identity matters.
    other_index.generation=index_table.generation-1;
    recomp_chunk alternate[]={{0x1000,0x2000,mark_c}};
    dispatch_index_build(&other_index,alternate,1);
    if(dispatch_index_find_entry(&other_index,alternate,1,0x1100,&entry)!=0 || entry.entry.fn!=mark_c)return 17;
    dispatch_index_build(&index_table,high,3);
    for(unsigned i=0;i<sizeof high_pc/sizeof *high_pc;i++)
        if(dispatch_index_find_entry(&index_table,high,3,high_pc[i],&entry)!=high_expect[i])return 18;
    if(dispatch_index_find_entry(&index_table,high,3,high[2].start,&entry)!=2)return 23;
    if(dispatch_index_find_entry(&index_table,high,1,high[2].start,&entry)!=-1)return 24;
    dispatch_index_build(&index_table,0,0);
    if(dispatch_index_find_entry(&index_table,0,0,0xfffffffeu,&entry)!=-1 || entry.last_chunk!=-1)return 19;
    int randomized = randomized_fast_pages();
    if (randomized) return randomized;
    puts("Dispatch index: boundaries, holes, reload, recent/entry caches and exact callback equivalence OK");
    return 0;
}
