/* guest_cxx_throw: a C++ throw of the original code lands after the catch of
   the frame that covers it, and declines whatever it cannot do exactly. The
   tables are written by hand in the layout of MSVC 7.1 (FuncInfo, ThrowInfo). */
#include "recomp_rt.h"
#include <stdio.h>

enum { MAGIC = 0x19930520, CODE = 0xE06D7363 };
static uint32_t at, tib, type_a, type_b;
static uint32_t put(int n, const uint32_t *v) { uint32_t p = at; for (int i = 0; i < n; i++) wr(G(p + 4u * (uint32_t)i), 4, v[i]); at += 4u * (uint32_t)n; return p; }
#define PUT(...) put(sizeof((uint32_t[]){__VA_ARGS__}) / 4, (uint32_t[]){__VA_ARGS__})
static uint32_t bytes(const char *b, int n) { uint32_t p = at; memcpy(G(p), b, (size_t)n); at = (at + (uint32_t)n + 15u) & ~15u; return p; }

static uint32_t continuation;
static uint32_t stub_for(uint32_t type, uint32_t low, uint32_t high, int own_code) {
    /* mov esi,[ebp+8]; mov ebx,[ebp+0xc]; then the first translated instruction */
    continuation = bytes("\x8b\x75\x08\x8b\x5d\x0c\xa0", 7);
    uint32_t code = bytes(own_code ? "\x90\0\0\0\0\xc3" : "\xb8\0\0\0\0\xc3", 6); wr(G(code + 1), 4, continuation);
    uint32_t handler = PUT(0, type, 0, code), blocks = PUT(low, high, high + 1, 1, handler);
    uint32_t info = PUT(MAGIC, 2, 0, 1, blocks), stub = bytes("\xb8\0\0\0\0\xe9\0\0\0\0", 10);
    wr(G(stub + 1), 4, info);
    return stub;
}
/* a frame at `reg`: saved ESP, {next, handler, state}, saved EBP, return, two arguments */
static void frame(uint32_t reg, uint32_t next, uint32_t stub, uint32_t state) {
    const uint32_t v[] = {reg - 64, next, stub, state, 0x11111111, 0x22222222, 0xAAAA0008, 0xBBBB000C};
    for (int i = 0; i < 8; i++) wr(G(reg - 4 + 4u * (uint32_t)i), 4, v[i]);
    wr(G(tib), 4, reg);
}
static int failures;
static void expect(const char *what, uint32_t raise, uint32_t args, uint32_t reg) {
    uint32_t esp = mem32(tib) - 200; const uint32_t v[] = {0x00401234, CODE, 1, 3, args};
    for (int i = 0; i < 5; i++) wr(G(esp + 4u * (uint32_t)i), 4, v[i]);
    set_reg32(REG_ESP, esp); set_reg32(REG_EBP, 1); set_reg32(0x18, 2); set_reg32(0xc, 3); PC = raise;
    uint32_t head = mem32(tib); int ok;
    guest_thunk_call();
    if (reg) ok = PC == continuation + 6 && reg32(REG_ESP) == reg - 64 && reg32(REG_EBP) == reg + 12 &&
                  reg32(0x18) == 0xAAAA0008u && reg32(0xc) == 0xBBBB000Cu && mem32(tib) == reg;
    else ok = PC == 0x00401234u && reg32(REG_ESP) == esp + 20 && reg32(REG_EAX) == 99 && mem32(tib) == head && reg32(REG_EBP) == 1;
    if (!ok) { fprintf(stderr, "%s: FAILED (pc %08x esp %08x)\n", what, PC, reg32(REG_ESP)); failures++; }
}
static uint32_t raise(uint32_t esp) { return guest_cxx_throw(ARG(esp, 3)) ? 0 : 99; }  /* 99: declined */
static uint32_t inner_raise, inner_args, inner_reg;
static uint32_t inside(uint32_t esp) { (void)esp; expect("beyond guest_call", inner_raise, inner_args, 0); return 0; }

int main(void) {
    guest_init();
    tib = reg32(REG_FS_OFFSET); at = guest_alloc(4096);
    type_a = PUT(0, 0); type_b = PUT(0, 0);
    uint32_t object = PUT(7), item = PUT(1, type_a), list = PUT(1, item), info = PUT(0, 0, 0, list);
    uint32_t args = PUT(MAGIC, object, info), rethrow = PUT(MAGIC, 0, 0);
    uint32_t thunk = thunk_address("smoke.dll", "raise", raise, 16), top = reg32(REG_ESP) - 4096, next = top - 1024;
    uint32_t good = stub_for(type_a, 0, 0, 0); uint32_t good_continuation = continuation;
    frame(top, 0xFFFFFFFFu, good, 0);
    expect("same type", thunk, args, top);
    expect("rethrow", thunk, rethrow, 0);
    frame(next, top, good, 0xFFFFFFFFu);
    expect("outer frame, inner one outside its try", thunk, args, top);
    frame(next, top, good, 0);
    expect("inner frame", thunk, args, next);
    frame(next, top, stub_for(type_b, 0, 0, 0), 0);
    expect("other type, frame to clean up", thunk, args, 0);
    frame(next, top, stub_for(0, 0, 1, 0), 1);
    expect("catch (...)", thunk, args, next);
    frame(next, top, stub_for(type_a, 0, 0, 1), 0);
    expect("catch with code", thunk, args, 0);
    continuation = good_continuation;
    frame(top, 0xFFFFFFFFu, good, 0);
    inner_raise = thunk; inner_args = args; inner_reg = top; (void)inner_reg;
    set_reg32(REG_ESP, top - 512);
    guest_call(thunk_address("smoke.dll", "inside", inside, 0), 0, NULL);
    frame(top, 0xFFFFFFFFu, good, 0);
    expect("after guest_call", thunk, args, top);
    printf("cxx throw smoke: %s\n", failures ? "FAILED" : "passed");
    return failures != 0;
}
