/* Compiles the programs of a shader_jobs table on a GLES context of its own. Used by
 * a thread of the game and by the helper processes, which take jobs from the same
 * counter. The Mali driver compiles one program at a time per process, whatever the
 * number of threads: only processes make it faster. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "shader_jobs.h"
#ifdef __ANDROID__
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#define LIB(n) dlopen("lib" n ".so", RTLD_NOW)
#define SYM dlsym
#elif defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define LIB(n) (void *)LoadLibraryA("lib" n ".dll")
#define SYM(l, n) (void *)GetProcAddress((HMODULE)(l), n)
#else
#include <dlfcn.h>
#define LIB(n) dlopen("lib" n ".so", RTLD_NOW)
#define SYM dlsym
#endif

/* EGL/GLES by hand: the runtime links GL4ES as its GL, not the system's GLES. */
typedef void *egl;
static struct {
    egl (*GetDisplay)(void *);
    unsigned (*Initialize)(egl, int *, int *);
    egl (*GetCurrentDisplay)(void), (*GetCurrentContext)(void);
    unsigned (*QueryContext)(egl, egl, int, int *);
    unsigned (*ChooseConfig)(egl, const int *, egl *, int, int *);
    egl (*CreateContext)(egl, egl, egl, const int *);
    egl (*CreatePbufferSurface)(egl, egl, const int *);
    unsigned (*MakeCurrent)(egl, egl, egl, egl);
    unsigned (*DestroyContext)(egl, egl), (*DestroySurface)(egl, egl), (*ReleaseThread)(void);
    void *(*GetProcAddress)(const char *);
} e;
static struct {
    unsigned (*CreateShader)(unsigned), (*CreateProgram)(void);
    void (*ShaderSource)(unsigned, int, const char *const *, const int *);
    void (*CompileShader)(unsigned), (*AttachShader)(unsigned, unsigned), (*LinkProgram)(unsigned);
    void (*BindAttribLocation)(unsigned, unsigned, const char *);
    void (*GetProgramiv)(unsigned, unsigned, int *);
    void (*DeleteShader)(unsigned), (*DeleteProgram)(unsigned);
    void (*GetProgramBinary)(unsigned, int, int *, unsigned *, void *);
} g;

int shader_jobs_functions(void) {
    void *lib = LIB("EGL"), *gles = LIB("GLESv2");
    if (!lib || !gles) return 0;
#define E(n) if (!(*(void **)&e.n = SYM(lib, "egl" #n))) return 0;
    E(GetDisplay) E(Initialize) E(GetCurrentDisplay) E(GetCurrentContext) E(QueryContext) E(ChooseConfig)
    E(CreateContext) E(CreatePbufferSurface) E(MakeCurrent) E(DestroyContext) E(DestroySurface) E(ReleaseThread)
    E(GetProcAddress)
#undef E
#define GLF(n) if (!(*(void **)&g.n = SYM(gles, "gl" #n))) return 0;
    GLF(CreateShader) GLF(CreateProgram) GLF(ShaderSource) GLF(CompileShader) GLF(AttachShader) GLF(LinkProgram)
    GLF(BindAttribLocation) GLF(GetProgramiv) GLF(DeleteShader) GLF(DeleteProgram)
#undef GLF
    *(void **)&g.GetProgramBinary = e.GetProcAddress("glGetProgramBinaryOES");
    if (!g.GetProgramBinary) *(void **)&g.GetProgramBinary = e.GetProcAddress("glGetProgramBinary");
    return g.GetProgramBinary != NULL;
}

int shader_jobs_context(void **display, void **config, int *client_version) {
    int id = 0, n = 0;
    egl context = e.GetCurrentContext();
    *display = e.GetCurrentDisplay();
    if (!*display || !context || !e.QueryContext(*display, context, 0x3098, client_version)
        || !e.QueryContext(*display, context, 0x3028, &id)) return 0;
    const int attribs[] = {0x3028, id, 0x3038};  // CONFIG_ID
    return e.ChooseConfig(*display, attribs, config, 1, &n) && n == 1;
}

static void compile(shader_jobs *jobs, int i, int file) {
    shader_job *j = &jobs->job[i];
    const char *text = (const char *)jobs;
    unsigned shader[2], program = g.CreateProgram(), format = 0;
    int linked = 0, room = 0, size = 0;
    void *binary = NULL;
    for (int k = 0; k < 2; k++) {
        const char *source = text + j->source[k];
        shader[k] = g.CreateShader(k ? 0x8B30 : 0x8B31);  // FRAGMENT, VERTEX
        g.ShaderSource(shader[k], 1, &source, NULL);
        g.CompileShader(shader[k]);
        g.AttachShader(program, shader[k]);
    }
    for (int k = 0; k < SHADER_ATTRIBS; k++) if (j->attrib[k]) g.BindAttribLocation(program, k, text + j->attrib[k]);
    g.LinkProgram(program);
    g.GetProgramiv(program, 0x8B82, &linked);  // LINK_STATUS
    if (linked) g.GetProgramiv(program, 0x8741, &room);  // PROGRAM_BINARY_LENGTH
    if (room > 0 && (file < 0 || room <= SHADER_SLOT) && (binary = malloc(room)))
        g.GetProgramBinary(program, room, &size, &format, binary);
#ifdef __ANDROID__
    if (file >= 0 && size > 0 && pwrite(file, binary, size, jobs->slots + (off_t)i * SHADER_SLOT) != size) size = 0;
#endif
    if (file < 0 && size > 0) j->binary = binary; else free(binary);
    j->format = format;
    j->size = size > 0 ? size : 0;
    for (int k = 0; k < 2; k++) g.DeleteShader(shader[k]);
    g.DeleteProgram(program);
    atomic_store(&j->ready, 1);
    atomic_fetch_add(&jobs->done, 1);
}

int shader_jobs_work(shader_jobs *jobs, int file, void *display, void *config) {
    const int context_attribs[] = {0x3098, jobs->client_version, 0x3038};
    const int surface_attribs[] = {0x3057, 1, 0x3056, 1, 0x3038};
    int made = 0;
    egl context = e.CreateContext(display, config, NULL, context_attribs);
    egl surface = context ? e.CreatePbufferSurface(display, config, surface_attribs) : NULL;
    // no pbuffer in this config: a context without a surface is enough
    const int current = context && e.MakeCurrent(display, surface, surface, context);
    while (current && !atomic_load(&jobs->quit)) {
        const int i = atomic_fetch_add(&jobs->next, 1);
        if (i >= jobs->count) break;
        compile(jobs, i, file);
        made++;
    }
    if (current) e.MakeCurrent(display, NULL, NULL, NULL);
    if (surface) e.DestroySurface(display, surface);
    if (context) e.DestroyContext(display, context);
    e.ReleaseThread();
    return made;
}

int shader_jobs_help(const char *path) {
    int made = -1;
#ifdef __ANDROID__
    struct stat st;
    const int file = open(path, O_RDWR | O_CLOEXEC);
    if (file < 0) return -1;
    shader_jobs *jobs = MAP_FAILED;
    if (!fstat(file, &st) && st.st_size > (off_t)sizeof *jobs)
        jobs = mmap(NULL, st.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, file, 0);
    if (jobs != MAP_FAILED && jobs->magic == SHADER_JOBS_MAGIC && shader_jobs_functions()) {
        const int attribs[] = {0x3040, jobs->client_version >= 3 ? 0x40 : 4, 0x3033, 1, 0x3038};  // RENDERABLE_TYPE, PBUFFER
        egl config, display = e.GetDisplay(NULL);
        int n = 0;
        atomic_fetch_add(&jobs->helpers, 1);
        if (display && e.Initialize(display, NULL, NULL) && e.ChooseConfig(display, attribs, &config, 1, &n) && n == 1)
            made = shader_jobs_work(jobs, file, display, config);
    }
    close(file);  // the map stays: this process ends next
#else
    (void)path;
#endif
    return made;
}
