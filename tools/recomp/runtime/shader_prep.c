/* Shader programs prepared ahead of the first frame that needs them.
 *
 * shader_states.bin lists the GL4ES states of every effect seen so far (archive
 * keys, 351 bytes each: no game data and the same on every GPU). For lit models
 * it ends with generic programs (any mix of light kinds,
 * patches/gl4es/warm-programs.patch): they stand in for a mix not seen before,
 * whose exact program is built on the next loading screen. Rebuild the list
 * with tools/recomp/shader_list.py.
 *
 * A phone's first launch has to compile all of them (~100 ms each on a Helio
 * G85). That work starts with the menu: GL4ES hands out the sources, a thread and
 * several helper processes (shader_jobs.c, ShaderHelper.java) compile them, and the
 * binaries go to GL4ES' archive (.gl4es.psa). When a mission starts loading, what is
 * left is finished there (with progress) and every program is loaded. Whatever
 * fails is compiled by GL4ES itself, as always. */
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "gl_mt.h"
#include "shader_jobs.h"
#include "shader_prep.h"
#ifdef __ANDROID__
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>
#endif

static _Atomic int permille = -1;  // -1: not preparing
int window_shader_permille(void) { return atomic_load(&permille); }

#if defined(__ANDROID__) || defined(CODRECOMP_SHADER_PREP)
#ifdef __ANDROID__
#define WEAK __attribute__((weak))
#else
#define WEAK
#endif
extern int gl4es_cr_warm_program(const void *key, int size) WEAK;
extern int gl4es_cr_warm_missed(void) WEAK;
extern int gl4es_cr_program_source(const void *key, int size, char *source[2], const char *attrib[]) WEAK;
extern void gl4es_cr_add_binary(const void *key, unsigned format, int size, void *program) WEAK;
extern void gl4es_cr_flushPSA(void) WEAK;

static const unsigned char states[] = {
#embed "shader_states.bin"
};
enum { STATE = 351, STATES = sizeof states / STATE };

static void archive_write(void *unused) { (void)unused; if (gl4es_cr_flushPSA) gl4es_cr_flushPSA(); }
void shader_archive_flush(void) { gl_mt_run(archive_write, NULL); }

/* ----------------------------------------------------------- compilation */
static shader_jobs *jobs;
static size_t jobs_size;         // mapped; 0 = plain memory, without helpers
static int jobs_file = -1, taken, started;
static _Atomic int thread_running, want_help;
static SDL_Thread *thread;
static void *display, *config;
static uint64_t start_ms;
int shader_prep_wants_help(void) { return atomic_load(&want_help); }

static const char *jobs_path(void) {
#ifdef __ANDROID__
    static char path[1024];
    const char *files = SDL_AndroidGetInternalStoragePath();  // ShaderHelper.java uses the same
    if (!files) return NULL;
    snprintf(path, sizeof path, "%s/shader_jobs", files);
    return path;
#else
    return NULL;
#endif
}

static int SDLCALL worker(void *unused) {
    (void)unused;
    shader_jobs_work(jobs, -1, display, config);
    atomic_store(&thread_running, 0);
    return 0;
}

static unsigned add_text(char **text, size_t *used, size_t *room, const char *s) {
    const size_t n = strlen(s) + 1, at = *used;
    if (at + n > *room) {
        char *more = realloc(*text, *room = (at + n) * 2);
        if (!more) return 0;
        *text = more;
    }
    memcpy(*text + at, s, n);
    *used += n;
    return (unsigned)at;
}

/* Table and sources, in the shared file when there is one. */
static void collect(void *unused) {  // on the thread that owns the GL context
    (void)unused;
    const size_t table = sizeof *jobs + STATES * sizeof *jobs->job;
    size_t used = table, room = table + (4u << 20);
    int version, ok = 1;
    if (!shader_jobs_functions() || !shader_jobs_context(&display, &config, &version)) return;
    char *text = calloc(1, room);
    if (!text) return;
    int count = 0;
    for (int i = 0; i < STATES && ok; i++) {
        char *source[2] = {0};
        const char *attrib[SHADER_ATTRIBS] = {0};
        if (gl4es_cr_program_source(states + i * STATE, STATE, source, attrib) <= 0) continue;
        shader_job j = {.state = i};
        for (int k = 0; k < 2; k++) { ok = ok && (j.source[k] = add_text(&text, &used, &room, source[k])); free(source[k]); }
        for (int k = 0; k < SHADER_ATTRIBS; k++) if (attrib[k]) ok = ok && (j.attrib[k] = add_text(&text, &used, &room, attrib[k]));
        ((shader_jobs *)text)->job[count++] = j;
    }
    if (!ok || !count) { free(text); return; }
    jobs = (shader_jobs *)text;
    jobs->magic = SHADER_JOBS_MAGIC;
    jobs->count = count;
    jobs->client_version = version;
    jobs->slots = (unsigned)((used + 0xffff) & ~(size_t)0xffff);
#ifdef __ANDROID__
    const char *path = jobs_path();
    if (path) {
        unlink(path);  // one left by a killed game may still be mapped by its helpers
        jobs_file = open(path, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    }
    if (jobs_file >= 0) {
        void *map = MAP_FAILED;
        if (write(jobs_file, text, used) == (ssize_t)used)
            map = mmap(NULL, used, PROT_READ | PROT_WRITE, MAP_SHARED, jobs_file, 0);
        if (map != MAP_FAILED) { jobs = map; jobs_size = used; free(text); }
        else { close(jobs_file); jobs_file = -1; unlink(path); }
    }
#endif
}

/* Everything compiled? A helper killed halfway leaves its program unfinished: after
 * four seconds without news GL4ES compiles what is missing. */
static int finished(void) {
    static int seen;
    static uint64_t since;
    const int done = atomic_load(&jobs->done);
    if (done >= jobs->count) return !atomic_load(&thread_running);
    if (done != seen || atomic_load(&thread_running)) { seen = done; since = SDL_GetTicks64(); return 0; }
    return SDL_GetTicks64() - since > 4000;
}

static void take_ready(void *result) {  // finished binaries -> archive, in order
    const int all = *(int *)result;
    int n = 0;
    while (taken < jobs->count && (all || atomic_load(&jobs->job[taken].ready))) {
        shader_job *j = &jobs->job[taken];
        void *binary = NULL;
        if (atomic_load(&j->ready) && j->size > 0) {
            if (j->binary) binary = j->binary;
#ifdef __ANDROID__
            else if (jobs_file >= 0 && j->size <= SHADER_SLOT && (binary = malloc(j->size))
                     && pread(jobs_file, binary, j->size, jobs->slots + (off_t)taken * SHADER_SLOT) != j->size) {
                free(binary); binary = NULL;
            }
#endif
        }
        if (binary) gl4es_cr_add_binary(states + j->state * STATE, j->format, j->size, binary);
        taken++; n++;
    }
    *(int *)result = n;
}

static void prep_stop(void) {  // the driver must not be compiling while the process ends
    if (!jobs) return;
    atomic_store(&jobs->quit, 1);
    if (thread) SDL_WaitThread(thread, NULL);
    thread = NULL;
#ifdef __ANDROID__
    if (jobs_file >= 0) unlink(jobs_path());
#endif
}

static void prep_start(void) {
    started = 1;
    if (!gl4es_cr_program_source || !gl4es_cr_add_binary || getenv("CODRECOMP_NO_SHADER_THREADS")) return;
    start_ms = SDL_GetTicks64();
    gl_mt_run(collect, NULL);
    if (!jobs) return;
    atomic_store(&thread_running, 1);
    if (!(thread = SDL_CreateThreadWithStackSize(worker, "CR shaders", 4u << 20, NULL))) atomic_store(&thread_running, 0);
    atomic_store(&want_help, jobs_file >= 0);
    atexit(prep_stop);
    printf("shaders: %d to compile (sources in %llu ms)\n", jobs->count, (unsigned long long)(SDL_GetTicks64() - start_ms));
}

static void prep_finish(void) {
    int n = 1;
    if (thread) SDL_WaitThread(thread, NULL);
    thread = NULL;
    atomic_store(&jobs->quit, 1);
    gl_mt_run(take_ready, &n);
    printf("shaders: %d of %d compiled with %d helpers, %llu ms after the start\n", atomic_load(&jobs->done), jobs->count,
        atomic_load(&jobs->helpers), (unsigned long long)(SDL_GetTicks64() - start_ms));
    shader_archive_flush();
    atomic_store(&want_help, 0);
#ifdef __ANDROID__
    if (jobs_size) {
        munmap(jobs, jobs_size);
        close(jobs_file); jobs_file = -1;
        unlink(jobs_path());
        jobs = NULL;
    }
#endif
    free(jobs);
    jobs = NULL;
}

void shader_prep_frame(void) {
    if (!started) { prep_start(); return; }
    if (!jobs) return;
    if (finished()) { prep_finish(); return; }
    // keep what is done if the app is closed from the menu
    static uint64_t saved;
    if (SDL_GetTicks64() - saved < 2000) return;
    saved = SDL_GetTicks64();
    int n = 0;
    gl_mt_run(take_ready, &n);
    if (n) shader_archive_flush();
}

/* -------------------------------------------------------- loading screen */
static void warm_one(void *arg) {
    int *i = arg;
    *i = gl4es_cr_warm_program(states + *i * STATE, STATE);
}
static void warm_missed(void *left) { *(int *)left = gl4es_cr_warm_missed(); }

void shader_prep_load(void) {
    if (!gl4es_cr_warm_program) return;
    const uint64_t start = SDL_GetTicks64();
    int made = 0, mixes = 0;
    if (!started) prep_start();
    if (jobs) {
        const int before = atomic_load(&jobs->done);
        while (!finished()) {
            atomic_store(&permille, (atomic_load(&jobs->done) - before) * 900 / (jobs->count - before + 1));
            SDL_Delay(10);
        }
        prep_finish();
    }
    const int base = atomic_load(&permille) >= 0 ? 900 : 0;
    for (int left = 1; gl4es_cr_warm_missed && left;) {
        gl_mt_run(warm_missed, &left);
        mixes += left;
    }
    for (int i = 0; i < STATES; i++) {
        int r = i;
        gl_mt_run(warm_one, &r);
        if (r < 0) break;
        if (r) made++;
        if (made) atomic_store(&permille, base + (i + 1) * (1000 - base) / STATES);
    }
    atomic_store(&permille, -1);
    if (made || mixes) {
        printf("shaders: %d of %d and %d new light mixes prepared in %llu ms\n", made, (int)STATES, mixes,
            (unsigned long long)(SDL_GetTicks64() - start));
        shader_archive_flush();
    }
}
#else
int shader_prep_wants_help(void) { return 0; }
void shader_archive_flush(void) {}
void shader_prep_frame(void) {}
void shader_prep_load(void) {}
#endif
