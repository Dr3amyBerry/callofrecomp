"""Opt-in GL thread (runtime/gl_mt.c, docs/guides/MULTITHREADING.md)."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gl4es_fastpath import host_compiler  # noqa: E402

# The few SDL calls gl_mt.c makes, on pthreads. The GL and event ones are in the smoke.
SDL_H = r'''
#pragma once
#include <pthread.h>
#include <semaphore.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#define SDLCALL
typedef sem_t SDL_sem;
typedef struct { pthread_t t; int (*fn)(void *); void *arg; } SDL_Thread;
typedef uintptr_t SDL_threadID;
typedef void SDL_Window;
typedef void *SDL_GLContext;
typedef struct { int type; } SDL_Event;
typedef int (*SDL_EventFilter)(void *, SDL_Event *);
enum { SDL_THREAD_PRIORITY_HIGH, SDL_APP_DIDENTERBACKGROUND, SDL_APP_DIDENTERFOREGROUND };
static inline SDL_sem *SDL_CreateSemaphore(unsigned v) { SDL_sem *s = malloc(sizeof *s); sem_init(s, 0, v); return s; }
static inline int SDL_SemWait(SDL_sem *s) { while (sem_wait(s)) {} return 0; }
static inline int SDL_SemPost(SDL_sem *s) { return sem_post(s); }
static inline void *sdl_main(void *p) { SDL_Thread *t = p; t->fn(t->arg); return NULL; }
static inline SDL_Thread *SDL_CreateThreadWithStackSize(int (*fn)(void *), const char *n, size_t stack, void *arg) {
    (void)n; (void)stack;
    SDL_Thread *t = malloc(sizeof *t); t->fn = fn; t->arg = arg;
    return pthread_create(&t->t, NULL, sdl_main, t) ? NULL : t;
}
static inline SDL_threadID SDL_ThreadID(void) { return (SDL_threadID)pthread_self(); }
static inline SDL_threadID SDL_GetThreadID(SDL_Thread *t) { return (SDL_threadID)t->t; }
static inline void SDL_WaitThread(SDL_Thread *t, int *r) { (void)r; pthread_join(t->t, NULL); }
static inline int SDL_SetThreadPriority(int p) { (void)p; return 0; }
static inline const char *SDL_GetError(void) { return ""; }
static inline void SDL_Delay(unsigned ms) { usleep(ms * 1000); }
static inline uint64_t SDL_GetPerformanceCounter(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec; }
static inline uint64_t SDL_GetPerformanceFrequency(void) { return 1000000000ull; }
int SDL_GL_MakeCurrent(SDL_Window *w, SDL_GLContext c);
SDL_GLContext SDL_GL_GetCurrentContext(void);
void SDL_AddEventWatch(SDL_EventFilter f, void *u);
'''


class Recorder(unittest.TestCase):
    """Random programs give the same result recorded as called directly."""

    @classmethod
    def setUpClass(cls):
        compiler = host_compiler()
        if not compiler:
            raise unittest.SkipTest('C compiler unavailable; set RECOMP_TEST_CC')
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        (tmp / 'SDL.h').write_text(SDL_H)
        cls.exe = tmp / ('smoke.exe' if os.name == 'nt' else 'smoke')
        # GL_MT_CFLAGS=-fsanitize=thread where the toolchain has it (Linux)
        subprocess.run([compiler, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', f'-I{tmp}',
                        f'-I{ROOT / "tools/recomp"}', f'-I{ROOT / "tools/recomp/runtime"}',
                        *os.environ.get('GL_MT_CFLAGS', '').split(), str(ROOT / 'tests/gl_mt_smoke.c'),
                        '-o', str(cls.exe), '-pthread'], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def check(self, mode, seed, rounds, stall=0):
        result = subprocess.run([str(self.exe), str(mode), str(seed), str(rounds)], capture_output=True, text=True,
                                timeout=120, env={**os.environ, 'CR_MT_STALL': str(stall)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('wrong thread 0', result.stdout)

    def test_recorded_and_replayed_here(self):
        for seed in range(1, 5):
            self.check(2, seed, 4000)

    def test_on_the_gl_thread(self):
        for seed in range(1, 13):
            self.check(1, seed, 6000)

    def test_with_random_stalls_on_both_sides(self):
        for seed in range(1, 7):
            self.check(1, seed, 3000, stall=20)

    def test_static_cache_copy(self):
        self.check(3, 5, 3000)


class SleepProtocol(unittest.TestCase):
    """Every interleaving of the queue's sleep and wake-up steps (they are all
    sequentially consistent in gl_mt.c): no deadlock, nothing left unexecuted."""

    # Game thread: per item, write it and store head; wake; every WAIT items wait for the GL thread.
    # State: (game pc, item, GL pc, seen, head, tail, sleeps, waits, consumer_sem, producer_sem)
    ITEMS = 6

    def steps(self, s):
        g, item, c, seen, head, tail, sleeps, waits, csem, psem = s
        n = self.ITEMS
        # game thread
        if g == 'store':
            yield ('peek', item, c, seen, item, tail, sleeps, waits, csem, psem)
        elif g == 'peek':                     # if (load(sleeps))
            yield (('take' if sleeps else 'wait'), item, c, seen, head, tail, sleeps, waits, csem, psem)
        elif g == 'take':                     # if (exchange(sleeps, 0)) post
            yield ('post' if sleeps else 'wait', item, c, seen, head, tail, 0, waits, csem, psem)
        elif g == 'post':
            yield ('wait', item, c, seen, head, tail, sleeps, waits, csem + 1, psem)
        elif g == 'wait':                     # wait_for(item) on even items, else go on
            if item % 2 or tail >= item:
                yield ('store' if item < n else 'end', min(item + 1, n), c, seen, head, tail, sleeps, waits, csem, psem)
            else:
                yield ('recheck', item, c, seen, head, tail, sleeps, item, csem, psem)
        elif g == 'recheck':                  # if (tail < pos || !exchange(waits, 0)) SemWait
            yield ('sleep' if tail < item else 'cancel', item, c, seen, head, tail, sleeps, waits, csem, psem)
        elif g == 'cancel':
            yield ('wait' if waits else 'sleep', item, c, seen, head, tail, sleeps, 0, csem, psem)
        elif g == 'sleep' and psem:
            yield ('wait', item, c, seen, head, tail, sleeps, waits, csem, psem - 1)
        # GL thread; seen = head value being consumed
        if c == 'look':
            yield (g, item, 'run' if head != tail else 'doze', head, head, tail, sleeps, waits, csem, psem)
        elif c == 'doze':
            yield (g, item, 'again', seen, head, tail, 1, waits, csem, psem)
        elif c == 'again':
            yield (g, item, 'csleep' if head == tail else 'undo', seen, head, tail, sleeps, waits, csem, psem)
        elif c == 'undo':
            yield (g, item, 'look' if sleeps else 'csleep', seen, head, tail, 0, waits, csem, psem)
        elif c == 'csleep' and csem:
            yield (g, item, 'look', seen, head, tail, sleeps, waits, csem - 1, psem)
        elif c == 'run':                      # execute one, store tail
            yield (g, item, 'check', seen, head, tail + 1, sleeps, waits, csem, psem)
        elif c == 'check':                    # want = load(waits)
            yield (g, item, 'grab' if waits and tail >= waits else 'next', seen, head, tail, sleeps, waits, csem, psem)
        elif c == 'grab':
            yield (g, item, 'cpost' if waits else 'next', seen, head, tail, sleeps, 0, csem, psem)
        elif c == 'cpost':
            yield (g, item, 'next', seen, head, tail, sleeps, waits, csem, psem + 1)
        elif c == 'next':
            yield (g, item, 'run' if tail != seen else 'look', seen, head, tail, sleeps, waits, csem, psem)

    def test_no_lost_wake_up(self):
        todo = [('store', 1, 'look', 0, 0, 0, 0, 0, 0, 0)]
        seen = set(todo)
        ends = 0
        while todo:
            s = todo.pop()
            after = list(self.steps(s))
            if not after:
                ends += 1
                self.assertEqual((s[0], s[2], s[5], s[8], s[9]), ('end', 'csleep', self.ITEMS, 0, 0), s)
            for t in after:
                if t not in seen:
                    seen.add(t)
                    todo.append(t)
        self.assertGreater(ends, 0)
        self.assertGreater(len(seen), 500)


class Rules(unittest.TestCase):
    """A listed function must exist, and nothing that returns a value may be recorded."""

    def test_table(self):
        source = (ROOT / 'tools/recomp/runtime/gl_mt.c').read_text(encoding='utf-8')
        table = source[source.index('static const rule rules'):source.index('#define SLOTS')]
        names = re.findall(r'V\((gl\w+)\)', table) + re.findall(r'\{"(gl\w+)"', table)
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertFalse(re.match(r'gl(Get|Is|Read|Gen(?!Mip)|TexImage|TexSub|Delete)', name), name)


if __name__ == '__main__':
    unittest.main()
