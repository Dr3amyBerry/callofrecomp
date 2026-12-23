/* guest_thunk_call (fnlevel --thunk-calls) against guest_run's thunk dispatch
   and against the thunk branch guest_run had before both shared thunk_invoke:
   same registers, guest memory, PC and recomp_miss for every thunk kind.
   Synthetic thunks only. `trace` mode: with CODRECOMP_TRACE_FAULT the helper
   declines (returns 0, nothing changed) so the dispatcher records history. */
#include "recomp_rt.h"
#include <stdio.h>
#include <stdlib.h>

static uint32_t buffer;

static uint32_t t_cdecl(uint32_t esp) { return ARG(esp, 0) + 3u * ARG(esp, 1); }
static uint32_t t_varargs(uint32_t esp) {  /* cdecl, count in ARG 0 */
    uint32_t n = ARG(esp, 0) & 3u, sum = 0x1000u;
    for (uint32_t i = 0; i < n; i++) sum = sum * 31u + ARG(esp, 1 + (int)i);
    return sum;
}
static uint32_t t_stdcall_store(uint32_t esp) {
    wr(G(buffer + (ARG(esp, 0) & 0x3cu)), 4, ARG(esp, 1) ^ 0x5a5a5a5au);
    return ARG(esp, 2);
}
static uint32_t t_float(uint32_t esp) {  /* float return in ST0 (the audio thunk's x87_st_push) */
    x87_st_push(R, (double)(int32_t)ARG(esp, 0) / 8.0);
    return 0x777u;
}
static uint32_t t_clobber(uint32_t esp) {
    /* what a nested guest_call can leave behind: other registers, recomp_miss */
    set_reg32(REG_ECX, ARG(esp, 0) * 7u);
    set_reg32(REG_EDX, 0xdead0000u | (ARG(esp, 1) & 0xffffu));
    wr(R + 0xc, 4, ARG(esp, 2) + 1u);
    recomp_miss = 1;
    return mem32(esp) ^ ARG(esp, 2);
}
static uint32_t t_nested(uint32_t esp) {  /* a thunk calling a thunk through guest_call */
    uint32_t args[2] = {ARG(esp, 0), ARG(esp, 1)};
    return guest_call(thunk_address("smoke.dll", "cdecl", t_cdecl, 0), 2, args) + 1u;
}

static const struct { const char *name; thunk_fn fn; int pop; } kinds[] = {
    {"cdecl", t_cdecl, 0}, {"varargs", t_varargs, 0}, {"stdcall_store", t_stdcall_store, 12},
    {"float", t_float, 4}, {"clobber", t_clobber, 0}, {"nested", t_nested, 8},
};
#define NKINDS (int)(sizeof kinds / sizeof kinds[0])

static uint32_t seed = 12345u;
static uint32_t rnd(void) { seed = seed * 1664525u + 1013904223u; return seed; }

typedef struct { uint8_t regs[0x2000]; uint8_t stack[256]; uint8_t buf[64]; uint32_t pc; int miss; } snap;
static uint32_t base_esp;
static void take(snap *s) {
    memcpy(s->regs, R, sizeof s->regs); memcpy(s->stack, G(base_esp - 128), sizeof s->stack);
    memcpy(s->buf, G(buffer), sizeof s->buf); s->pc = PC; s->miss = recomp_miss;
}
static void put(const snap *s) {
    memcpy(R, s->regs, sizeof s->regs); memcpy(G(base_esp - 128), s->stack, sizeof s->stack);
    memcpy(G(buffer), s->buf, sizeof s->buf); PC = s->pc; recomp_miss = s->miss;
}
static int differ(const char *what, int k, const snap *a, const snap *b) {
    if (memcmp(a->regs, b->regs, sizeof a->regs) || memcmp(a->stack, b->stack, sizeof a->stack) ||
        memcmp(a->buf, b->buf, sizeof a->buf) || a->pc != b->pc) {
        fprintf(stderr, "%s: %s differs\n", kinds[k].name, what);
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    int tracing = argc > 1 && !strcmp(argv[1], "trace");
    if (tracing) putenv("CODRECOMP_TRACE_FAULT=1");
    guest_init();
    buffer = guest_alloc(64);
    base_esp = reg32(REG_ESP) - 256;
    uint32_t pcs[NKINDS];
    for (int k = 0; k < NKINDS; k++) pcs[k] = thunk_address("smoke.dll", kinds[k].name, kinds[k].fn, kinds[k].pop);
    int bad = 0, checked = 0;
    for (int trial = 0; trial < 200; trial++) {
        int k = trial % NKINDS;
        snap start, old_branch, helper, run;
        for (int i = 0; i < 0x20; i += 4) set_reg32((uint32_t)i, rnd());
        for (int i = 0x200; i < 0x20c; i++) R[i] = (uint8_t)(rnd() & 1);
        for (int i = 0; i < 8; i++) x87_st_set(R, i, (double)(int32_t)rnd() / 64.0);
        uint32_t esp = base_esp - 4u * (rnd() % 8u);
        set_reg32(REG_ESP, esp);
        for (int i = 1; i < 8; i++) wr(G(esp + 4u * (uint32_t)i), 4, rnd());
        for (int i = 0; i < 64; i += 4) wr(G(buffer + (uint32_t)i), 4, rnd());
        wr(G(esp), 4, GUEST_EXIT_PC);  /* return address: guest_run stops there */
        PC = pcs[k];
        recomp_miss = 0;
        take(&start);

        /* the thunk branch of guest_run before thunk_invoke, verbatim */
        {
            uint32_t sp = reg32(REG_ESP), ret = mem32(sp);
            set_reg32(REG_EAX, kinds[k].fn(sp));
            set_reg32(REG_ESP, sp + 4 + kinds[k].pop);
            PC = ret;
        }
        take(&old_branch);

        put(&start);
        guest_run();
        take(&run);
        bad |= differ("guest_run vs old branch", k, &run, &old_branch);

        put(&start);
        int done = guest_thunk_call();
        take(&helper);
        if (tracing) {
            if (done || memcmp(&helper, &start, sizeof helper)) { fprintf(stderr, "trace: helper ran\n"); bad = 1; }
        } else {
            if (!done) { fprintf(stderr, "%s: helper declined\n", kinds[k].name); bad = 1; }
            if (recomp_miss) { fprintf(stderr, "%s: recomp_miss left set\n", kinds[k].name); bad = 1; }
            bad |= differ("guest_thunk_call vs old branch", k, &helper, &old_branch);
        }
        checked++;
    }
    /* any other PC: 0, nothing changed */
    const uint32_t others[] = {0x00401000u, GUEST_THUNK_BASE - 1u, GUEST_THUNK_BASE + 16u * 4096u,
                               GUEST_EXIT_PC, 0u};
    for (unsigned i = 0; i < sizeof others / sizeof others[0]; i++) {
        snap before, after;
        PC = others[i];
        recomp_miss = (int)(i & 1);
        take(&before);
        int done = guest_thunk_call();
        take(&after);
        if (done || memcmp(&before, &after, sizeof before)) {
            fprintf(stderr, "pc %08x: helper acted\n", others[i]);
            bad = 1;
        }
    }
    printf("thunk call smoke: %d trials, %d kinds, %s%s\n", checked, NKINDS, bad ? "FAILED" : "passed",
           tracing ? " (trace mode)" : "");
    return bad;
}
