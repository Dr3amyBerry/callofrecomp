/* Programs to compile, shared by the game and its helper processes
 * (android/shader_helper.c): a file mapped by all of them holds this table and the
 * sources, followed by one slot per program for its binary. */
#ifndef CODRECOMP_SHADER_JOBS_H
#define CODRECOMP_SHADER_JOBS_H
#include <stdatomic.h>
#include <stddef.h>

enum { SHADER_JOBS_MAGIC = 0x31534a43, SHADER_ATTRIBS = 64, SHADER_SLOT = 256 << 10 };
typedef struct {
    int state;                          // index in shader_states.bin
    unsigned source[2];                 // vertex, fragment: offsets in the file
    unsigned attrib[SHADER_ATTRIBS];    // names, 0 = none
    void *binary;                       // compiled in the game's process (otherwise: its slot)
    int size;                           // written before `ready`; 0 = failed
    unsigned format;
    _Atomic int ready;
} shader_job;
typedef struct {
    unsigned magic, slots;              // slots: offset of the first binary
    int count, client_version;          // GLES version of the game's context
    _Atomic int next, done, helpers, quit;
    shader_job job[];
} shader_jobs;

int shader_jobs_functions(void);        // loads the EGL/GLES entry points; 0 = not available
/* Compiles jobs until none is left. `file` < 0: the binaries stay in memory. */
int shader_jobs_work(shader_jobs *jobs, int file, void *display, void *config);
int shader_jobs_help(const char *path); // a helper process: everything from the file
/* EGL state of the calling thread: display and config of its context. */
int shader_jobs_context(void **display, void **config, int *client_version);
#endif
