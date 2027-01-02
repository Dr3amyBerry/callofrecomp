#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
// KERNEL32 file-system and system-information shims for the recompiled engine.
// Guest sees the game at C:\cod. Reads resolve to CODRECOMP_HOME (writable
// overlay) first, then the original install, then the folder that holds the
// installed mods (one subfolder per fs_game); writes always go to the overlay,
// so neither the install nor a mod is ever modified.
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <time.h>

#include "recomp_rt.h"
#include "file_copy.h"
#include "pack_entry.h"

#ifdef _WIN32
#include <windows.h>
#include <direct.h>
#define mkdir_host(p) _mkdir(p)
#else
#include <sys/mman.h>
#include <unistd.h>
#define mkdir_host(p) mkdir(p, 0755)
#endif

#define GUEST_CWD "C:\\cod"
#define INVALID 0xFFFFFFFFu

const char *files_game_dir = ".";
const char *files_home_dir = "codrecomp_home";
const char *files_mods_dir;  // NULL: no mods
int shim_realtime;  // 0: deterministic clocks (trace tests), 1: wall clock (engine)

uint64_t host_counter(void) {
#ifdef _WIN32
    LARGE_INTEGER counter, frequency;
    if (!QueryPerformanceCounter(&counter) || !QueryPerformanceFrequency(&frequency))
        guest_fatal("host performance counter unavailable");
    return (uint64_t)((u128)(uint64_t)counter.QuadPart * 1000000000u / (uint64_t)frequency.QuadPart);
#else
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) guest_fatal("host monotonic clock unavailable");
    return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
#endif
}
uint32_t host_millis(void) { return (uint32_t)(host_counter() / 1000000u); }

// Guest path -> path relative to the game root ("main/pak0.pk3"); NULL if outside.
static int guest_rel(const char *in, char *out, size_t cap) {
    const char *p = in;
    if (!strncasecmp(p, GUEST_CWD, strlen(GUEST_CWD))) {
        p += strlen(GUEST_CWD);
    } else if (p[0] && p[1] == ':') {
        return 0;  // another drive: not part of the game
    }
    while (*p == '\\' || *p == '/') p++;
    size_t n = 0;
    for (; *p && n + 1 < cap; p++) out[n++] = *p == '\\' ? '/' : *p;
    out[n] = 0;
    if (!strstr(out, "..")) return 1;
    // Windows resolves ".." by name, before looking at the disk: a/b/../../c is c
    // even when a/b does not exist. Linux needs the folders. Never above the root.
    char *to = out;
    for (const char *from = out; *from; ) {
        size_t len = strcspn(from, "/");
        const char *next = from + len + (from[len] == '/');
        if (len == 2 && from[0] == '.' && from[1] == '.') {
            if (to > out) to--;
            while (to > out && to[-1] != '/') to--;
        } else {
            memmove(to, from, (size_t)(next - from));
            to += next - from;
        }
        from = next;
    }
    *to = 0;
    return 1;
}

static void host_path(const char *root, const char *rel, char *out, size_t cap) {
    snprintf(out, cap, "%s/%s", root, rel);
}

static int exists(const char *path, struct stat *st) { return stat(path, st) == 0; }

// Resolve for reading: overlay first, then the install.
static int resolve_read(const char *guest, char *out, size_t cap, struct stat *st) {
    char rel[1024];
    if (!guest_rel(guest, rel, sizeof rel)) return 0;
    host_path(files_home_dir, rel, out, cap);
    if (exists(out, st)) return 1;
    host_path(files_game_dir, rel, out, cap);
    if (exists(out, st)) return 1;
    if (!files_mods_dir) return 0;
    host_path(files_mods_dir, rel, out, cap);
    return exists(out, st);
}

/* For host code that reads a file the game names (BF1942's videos). */
int files_find(const char *guest, char *out, size_t cap) {
    struct stat st;
    return resolve_read(guest, out, cap, &st) && !S_ISDIR(st.st_mode);
}

static void mkdirs_for(const char *path) {
    char tmp[1024];
    snprintf(tmp, sizeof tmp, "%s", path);
    for (char *s = tmp + 1; *s; s++)
        if (*s == '/') { *s = 0; mkdir_host(tmp); *s = '/'; }
}

// ---------------------------------------------------------------- handles

typedef struct { FILE *f; DIR *dir; char pattern[260]; char dirpath[1024]; char rel_dir[1024]; int pass;
    const uint8_t *mapped; size_t mapped_size; uint64_t position; char *pack; /* host path of a .pk3 being read */ } handle;
static handle handles[256];

static uint32_t new_handle(void) {
    for (uint32_t i = 1; i < 256; i++)
        if (!handles[i].f && !handles[i].dir) return i;
    guest_fatal("out of file handles");
    return 0;
}
static handle *get(uint32_t h) { return h > 0 && h < 256 ? &handles[h] : NULL; }
#define HBASE 0x1000u  // guest-visible handle = HBASE + index

#define K(name) static uint32_t k_##name(uint32_t esp)

/* Per-frame I/O counters for the frame-stats hitch log (window.c): files the
 * game opened and bytes it read. Plain increments on the game thread. */
uint64_t files_opened, files_read_bytes;
/* Largest file opened since the hitch log last looked (name for the log line). */
char files_biggest_name[160];
/* Set by window.c (loading-bar trace); NULL in builds without a window. */
void (*files_read_hook)(void);
uint64_t files_biggest_size;
#define A(i) ARG(esp, i)
#define S(i) ((const char *)G(A(i)))

K(CreateFileA) {
    uint32_t access = A(1), disp = A(4);
    char path[1100], rel[1024];
    struct stat st;
    const char *mode;
    if (!(access & 0x40000000u)) {  // read only
        if (!resolve_read(S(0), path, sizeof path, &st) || S_ISDIR(st.st_mode)) return INVALID;
        mode = "rb";
    } else {
        if (!guest_rel(S(0), rel, sizeof rel)) return INVALID;
        host_path(files_home_dir, rel, path, sizeof path);
        mkdirs_for(path);
        int have = exists(path, &st);
        if (!have && (disp == 3 || disp == 5)) {  // OPEN_EXISTING / TRUNCATE_EXISTING: copy from install
            char src[1100];
            if (!resolve_read(S(0), src, sizeof src, &st)) return INVALID;
            FILE *a = fopen(src, "rb"), *b = fopen(path, "wb");
            int copied = file_copy_stream(a, b);
            if (a && fclose(a)) copied = 0;
            if (b && fclose(b)) copied = 0;
            if (!copied) {
                // Never expose a partly copied original as a valid overlay.
                (void)remove(path);
                return INVALID;
            }
            have = 1;
        }
        if (disp == 1 && have) return INVALID;  // CREATE_NEW
        mode = (disp == 2 || disp == 5 || !have) ? "w+b" : "r+b";
    }
    FILE *f = fopen(path, mode);
    if (!f) return INVALID;
    uint32_t h = new_handle();
    handles[h].f = f;
    files_opened++;
    const size_t path_length = strlen(path);
    if (!(access & 0x40000000u) && path_length >= 4 && !strcasecmp(path + path_length - 4, ".pk3")) handles[h].pack = strdup(path);
    if (!(access & 0x40000000u) && (uint64_t)st.st_size >= files_biggest_size) {  // st valid for reads
        files_biggest_size = (uint64_t)st.st_size;
        snprintf(files_biggest_name, sizeof files_biggest_name, "%s", S(0));
    }
#ifndef _WIN32
    /* Immutable read-only PK3 files: demand-paged by the OS, not copied into RAM.
     * This avoids stdio seek/refill work and FUSE reads for each tiny ZIP access.
     * Writable files and platforms without mmap keep the original FILE path. */
    size_t length = strlen(path);
    if (!(access & 0x40000000u) && length >= 4 && !strcasecmp(path + length - 4, ".pk3")
            && st.st_size > 0 && (uint64_t)st.st_size <= UINT32_MAX) {
        void *mapping = mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE, fileno(f), 0);
        if (mapping != MAP_FAILED) {
            handles[h].mapped = mapping; handles[h].mapped_size = (size_t)st.st_size;
            handles[h].position = 0;
        }
    }
#endif
    return HBASE + h;
}

/* When the game opens a file of a .pk3 it reads that entry's local header, which
 * says all there is to know: name, method, sizes and where the data begins. */
static struct { char pack[1100]; uint64_t at; uint32_t size; } pack_reads[16];
static int pack_read_count = -1;  // -1: not watching
void files_pack_watch(void) { pack_read_count = 0; }
static uint32_t le(const uint8_t *p, int n) { uint32_t v = 0; while (n--) v = v << 8 | p[n]; return v; }
static int pack_name_ends(const char *name, const uint8_t *entry, uint32_t length) {
    size_t n = strlen(name);
    if (!n || n > length || (n < length && entry[length - n - 1] != '/')) return 0;
    for (size_t i = 0; i < n; i++) {
        int a = (unsigned char)name[i], b = entry[length - n + i];
        if (a == '\\') a = '/';
        if (a >= 'A' && a <= 'Z') a += 32;
        if (b >= 'A' && b <= 'Z') b += 32;
        if (a != b) return 0;
    }
    return 1;
}
int files_pack_find(const char *name, pack_entry *out) {
    int found = 0;
    const int reads = pack_read_count;
    pack_read_count = -1;
    for (int i = reads - 1; i >= 0 && !found; i--) {
        uint8_t block[4096 + 512];
        FILE *f = fopen(pack_reads[i].pack, "rb");
        if (!f) continue;
        const uint32_t want = pack_reads[i].size < 4096 ? pack_reads[i].size : 4096;
        size_t have = fseek(f, (long)pack_reads[i].at, SEEK_SET) ? 0 : fread(block, 1, want + 512, f);
        fclose(f);
        for (size_t p = 0; p + 30 <= have && p < want; p++) {
            const uint8_t *b = block + p;
            if (le(b, 4) != 0x04034b50u) continue;
            const uint32_t names = le(b + 26, 2), extra = le(b + 28, 2);
            if (p + 30 + names > have || (le(b + 6, 2) & 9) || !pack_name_ends(name, b + 30, names)) continue;
            snprintf(out->path, sizeof out->path, "%s", pack_reads[i].pack);
            out->method = le(b + 8, 2); out->crc = le(b + 14, 4);
            out->packed = le(b + 18, 4); out->size = le(b + 22, 4);
            out->data = pack_reads[i].at + p + 30 + names + extra;
            found = 1;
            break;
        }
    }
    return found;
}

K(ReadFile) {
    handle *h = get(A(0) - HBASE);
    if (!h || !h->f) return 0;
    if (pack_read_count >= 0 && pack_read_count < 16 && h->pack) {
        const int i = pack_read_count++;
        snprintf(pack_reads[i].pack, sizeof pack_reads[i].pack, "%s", h->pack);
        pack_reads[i].at = h->mapped ? h->position : (uint64_t)ftell(h->f);
        pack_reads[i].size = A(2);
    }
    size_t n;
    if (h->mapped) {
        uint64_t remaining = h->position < h->mapped_size ? h->mapped_size - h->position : 0;
        n = (size_t)(remaining < A(2) ? remaining : A(2));
        if (n) memcpy(G(A(1)), h->mapped + h->position, n);
        h->position += n;
    } else n = fread(G(A(1)), 1, A(2), h->f);
    files_read_bytes += n;
    if (files_read_hook) files_read_hook();  // loading-bar trace (window.c)
    if (A(3)) wr(G(A(3)), 4, (uint32_t)n);
    return 1;
}

K(WriteFile) {
    uint32_t hv = A(0);
    if (hv == INVALID - 10 || hv == INVALID - 11) {  // stdout / stderr pseudo handles
        fwrite(G(A(1)), 1, A(2), stdout);
        if (A(3)) wr(G(A(3)), 4, A(2));
        return 1;
    }
    handle *h = get(hv - HBASE);
    if (!h || !h->f) return 0;
    size_t n = fwrite(G(A(1)), 1, A(2), h->f);
    if (A(3)) wr(G(A(3)), 4, (uint32_t)n);
    return 1;
}

K(SetFilePointer) {
    handle *h = get(A(0) - HBASE);
    if (!h || !h->f) return INVALID;
    static const int whence[3] = {SEEK_SET, SEEK_CUR, SEEK_END};
    if (h->mapped) {
        int64_t base = A(3) % 3 == 0 ? 0 : A(3) % 3 == 1 ? (int64_t)h->position : (int64_t)h->mapped_size;
        int64_t position = base + (int32_t)A(1);
        if (position < 0 || (uint64_t)position > UINT32_MAX) return INVALID;
        h->position = (uint64_t)position;
        if (A(2)) wr(G(A(2)), 4, 0);
        return (uint32_t)position;
    }
    if (fseek(h->f, (long)(int32_t)A(1), whence[A(3) % 3])) return INVALID;
    if (A(2)) wr(G(A(2)), 4, 0);
    return (uint32_t)ftell(h->f);
}

K(CloseHandle) {
    handle *h = get(A(0) - HBASE);
    if (h && h->f) {
#ifndef _WIN32
        if (h->mapped) munmap((void *)h->mapped, h->mapped_size);
#endif
        h->mapped = NULL; h->mapped_size = 0; h->position = 0;
        fclose(h->f); h->f = NULL;
        free(h->pack); h->pack = NULL;
    }
    return 1;
}

K(GetFileType) {
    handle *h = get(A(0) - HBASE);
    return h && h->f ? 1 : 0;  // FILE_TYPE_DISK / FILE_TYPE_UNKNOWN
}

K(FlushFileBuffers) {
    handle *h = get(A(0) - HBASE);
    if (h && h->f) fflush(h->f);
    return 1;
}

static int wildcard(const char *pat, const char *s) {
    if (!*pat) return !*s;
    if (*pat == '*') return wildcard(pat + 1, s) || (*s && wildcard(pat, s + 1));
    if (!*s) return 0;
    char a = *pat, b = *s;
    if (a >= 'A' && a <= 'Z') a += 32;
    if (b >= 'A' && b <= 'Z') b += 32;
    return (a == '?' || a == b) && wildcard(pat + 1, s + 1);
}

static const char *root_dir(int pass) {
    return pass == 0 ? files_home_dir : pass == 1 ? files_game_dir : pass == 2 ? files_mods_dir : NULL;
}

// Fill WIN32_FIND_DATAA with the next match; the overlay (pass 0), the
// install (pass 1) and the mods (pass 2) are all listed.
static int find_next(handle *h, uint32_t out) {
    for (;;) {
        struct dirent *e = h->dir ? readdir(h->dir) : NULL;
        if (!e) {
            if (h->dir) closedir(h->dir);
            h->dir = NULL;
            const char *root = root_dir(++h->pass);
            if (!root) return 0;
            host_path(root, h->rel_dir, h->dirpath, sizeof h->dirpath);
            h->dir = opendir(h->dirpath);
            continue;
        }
        if (!wildcard(h->pattern, e->d_name)) continue;
        char full[1400];
        struct stat st;
        snprintf(full, sizeof full, "%s/%s", h->dirpath, e->d_name);
        if (!exists(full, &st)) continue;
        memset(G(out), 0, 320);
        wr(G(out), 4, S_ISDIR(st.st_mode) ? 0x10 : 0x80);
        wr(G(out + 32), 4, (uint32_t)st.st_size);
        snprintf((char *)G(out + 44), 260, "%s", e->d_name);
        return 1;
    }
}

K(FindFirstFileA) {
    char rel[1024];
    if (!guest_rel(S(0), rel, sizeof rel)) return INVALID;
    char *slash = strrchr(rel, '/');
    uint32_t hi = new_handle();
    handle *h = &handles[hi];
    memset(h, 0, sizeof *h);
    snprintf(h->pattern, sizeof h->pattern, "%s", slash ? slash + 1 : rel);
    if (slash) *slash = 0; else rel[0] = 0;
    snprintf(h->rel_dir, sizeof h->rel_dir, "%s", rel);
    host_path(files_home_dir, rel, h->dirpath, sizeof h->dirpath);
    h->dir = opendir(h->dirpath);
    if (!find_next(h, A(1))) return INVALID;  // no folder open any more
    return HBASE + hi;
}

K(FindNextFileA) {
    handle *h = get(A(0) - HBASE);
    return h && h->dir && find_next(h, A(1));
}

K(FindClose) {
    handle *h = get(A(0) - HBASE);
    if (h && h->dir) closedir(h->dir);
    if (h) h->dir = NULL;
    return 1;
}

K(GetFileAttributesA) {
    char path[1100];
    struct stat st;
    if (!resolve_read(S(0), path, sizeof path, &st)) return INVALID;
    return S_ISDIR(st.st_mode) ? 0x10 : 0x80;
}

K(CreateDirectoryA) {
    char rel[1024], path[1100];
    if (!guest_rel(S(0), rel, sizeof rel)) return 0;
    host_path(files_home_dir, rel, path, sizeof path);
    mkdirs_for(path);
    return mkdir_host(path) == 0 || errno == EEXIST;
}

K(DeleteFileA) {
    char rel[1024], path[1100];
    if (!guest_rel(S(0), rel, sizeof rel)) { shim_set_last_error(5); return 0; }
    host_path(files_home_dir, rel, path, sizeof path);
    if (remove(path) == 0) return 1;
    shim_set_last_error(errno == ENOENT ? 2 : 5);
    return 0;
}

K(MoveFileA) {
    char r1[1024], r2[1024], p1[1100], p2[1100];
    if (!guest_rel(S(0), r1, sizeof r1) || !guest_rel(S(1), r2, sizeof r2)) {
        shim_set_last_error(5); return 0;
    }
    host_path(files_home_dir, r1, p1, sizeof p1);
    host_path(files_home_dir, r2, p2, sizeof p2);
    struct stat st;
    if (stat(p1, &st)) { shim_set_last_error(errno == ENOENT ? 2 : 5); return 0; }
    // MoveFile does not replace an existing destination. POSIX rename does;
    // reject it explicitly so the guest's delete-and-retry path works on both.
    if (!stat(p2, &st)) { shim_set_last_error(183); return 0; }
    mkdirs_for(p2);
    if (rename(p1, p2) == 0) return 1;
    int error = errno;
    shim_set_last_error(error == ENOENT ? 3 : error == EXDEV ? 17 :
                        error == ENOSPC ? 112 : error == EEXIST ? 183 : 5);
    return 0;
}

static uint32_t put_str(uint32_t dst, uint32_t cap, const char *s) {
    uint32_t n = (uint32_t)strlen(s);
    if (cap <= n) return n + 1;
    memcpy(G(dst), s, n + 1);
    return n;
}

K(GetCurrentDirectoryA) { return put_str(A(1), A(0), GUEST_CWD); }
K(GetTempPathA) { return put_str(A(1), A(0), GUEST_CWD "\\temp\\"); }
K(GetSystemDirectoryA) { return put_str(A(0), A(1), "C:\\WINDOWS\\system32"); }
K(GetFullPathNameA) {
    char buf[1100];
    const char *p = S(0);
    if (p[0] && p[1] == ':') snprintf(buf, sizeof buf, "%s", p);
    else snprintf(buf, sizeof buf, GUEST_CWD "\\%s", p);
    uint32_t n = put_str(A(2), A(1), buf);
    if (A(3) && n < A(1)) {
        char *last = strrchr((char *)G(A(2)), '\\');
        wr(G(A(3)), 4, last ? A(2) + (uint32_t)(last + 1 - (char *)G(A(2))) : A(2));
    }
    return n;
}
K(GetDriveTypeA) { (void)esp; return 3; }  // DRIVE_FIXED
K(GlobalMemoryStatus) {
    uint32_t v[8] = {32, 10, 512u << 20, 400u << 20, 1024u << 20, 900u << 20, 2047u << 20, 1800u << 20};
    memcpy(G(A(0)), v, sizeof v);
    return 0;
}
K(Sleep) {
#ifdef _WIN32
    extern __declspec(dllimport) void __stdcall Sleep(unsigned long);
    if (shim_realtime) Sleep(A(0));
#else
    if (shim_realtime) { struct timespec ts = {A(0) / 1000, (A(0) % 1000) * 1000000L}; nanosleep(&ts, NULL); }
#endif
    return 0;
}
K(IsBadPtr) { return !guest_committed(A(0)); }
K(MulDiv) { return A(2) ? (uint32_t)(int32_t)((int64_t)(int32_t)A(0) * (int32_t)A(1) / (int32_t)A(2)) : INVALID; }
K(ReturnZero) { (void)esp; return 0; }
K(ReturnTrue) { (void)esp; return 1; }
K(ReturnInvalid) { (void)esp; return INVALID; }
K(FileTimeToLocalFileTime) { wr(G(A(1)), 8, rd(G(A(0)), 8)); return 1; }
K(FileTimeToSystemTime) {
    uint16_t st[8] = {2004, 3, 2, 2, 12, 0, 0, 0};
    memcpy(G(A(1)), st, sizeof st);
    return 1;
}
K(GetTimeZoneInformation) { memset(G(A(0)), 0, 172); return 0; }
K(timeGetTime) {
    (void)esp;
    static uint32_t t;
    return shim_realtime ? host_millis() : (t += 16);
}
K(GetUserNameA) {
    uint32_t cap = mem32(A(1)), n = put_str(A(0), cap, "player");
    wr(G(A(1)), 4, n + 1);
    return n < cap;
}
K(RaiseException) {
    if (A(0) == 0xE06D7363u && A(2) == 3 && guest_cxx_throw(A(3))) return 0;
    guest_fatal("RaiseException(%08x, flags=%08x, count=%u, args=%08x, ret=%08x)",
        A(0), A(1), A(2), A(3), mem32(esp));
    return 0;
}
K(FatalAppExitA) { guest_fatal("FatalAppExit: %s", S(1)); return 0; }

#define F(dll, name, pop) {dll, #name, k_##name, pop}
#define AL(dll, name, fn, pop) {dll, #name, k_##fn, pop}
const thunk_def files_thunks[] = {
    F("KERNEL32.dll", GetFileType, 4),
    F("KERNEL32.dll", CreateFileA, 28), F("KERNEL32.dll", ReadFile, 20), F("KERNEL32.dll", WriteFile, 20),
    F("KERNEL32.dll", SetFilePointer, 16), F("KERNEL32.dll", CloseHandle, 4), F("KERNEL32.dll", FlushFileBuffers, 4),
    AL("KERNEL32.dll", SetEndOfFile, ReturnTrue, 4), F("KERNEL32.dll", FindFirstFileA, 8),
    F("KERNEL32.dll", FindNextFileA, 8), F("KERNEL32.dll", FindClose, 4), F("KERNEL32.dll", GetFileAttributesA, 4),
    AL("KERNEL32.dll", SetFileAttributesA, ReturnTrue, 8), F("KERNEL32.dll", CreateDirectoryA, 8),
    F("KERNEL32.dll", DeleteFileA, 4), F("KERNEL32.dll", MoveFileA, 8), F("KERNEL32.dll", GetCurrentDirectoryA, 8),
    F("KERNEL32.dll", GetTempPathA, 8), F("KERNEL32.dll", GetSystemDirectoryA, 8),
    F("KERNEL32.dll", GetFullPathNameA, 16), F("KERNEL32.dll", GetDriveTypeA, 4),
    F("KERNEL32.dll", GlobalMemoryStatus, 4), F("KERNEL32.dll", Sleep, 4), AL("KERNEL32.dll", IsBadReadPtr, IsBadPtr, 8),
    AL("KERNEL32.dll", IsBadWritePtr, IsBadPtr, 8), AL("KERNEL32.dll", IsBadCodePtr, IsBadPtr, 4),
    F("KERNEL32.dll", MulDiv, 12), AL("KERNEL32.dll", SetErrorMode, ReturnZero, 4),
    AL("KERNEL32.dll", SetThreadExecutionState, ReturnZero, 4),
    AL("KERNEL32.dll", SetUnhandledExceptionFilter, ReturnZero, 4),
    AL("KERNEL32.dll", SetConsoleCtrlHandler, ReturnTrue, 8), AL("KERNEL32.dll", FormatMessageA, ReturnZero, 28),
    F("KERNEL32.dll", FileTimeToLocalFileTime, 8), F("KERNEL32.dll", FileTimeToSystemTime, 8),
    F("KERNEL32.dll", GetTimeZoneInformation, 4), AL("KERNEL32.dll", CreateToolhelp32Snapshot, ReturnInvalid, 8),
    AL("KERNEL32.dll", SetEnvironmentVariableA, ReturnTrue, 8), AL("KERNEL32.dll", SetEnvironmentVariableW, ReturnTrue, 8),
    AL("KERNEL32.dll", SetStdHandle, ReturnTrue, 8), F("KERNEL32.dll", RaiseException, 16),
    F("KERNEL32.dll", FatalAppExitA, 8), AL("KERNEL32.dll", IsValidCodePage, ReturnTrue, 4),
    AL("KERNEL32.dll", GetUserDefaultLCID, ReturnZero, 0), F("WINMM.dll", timeGetTime, 0),
    AL("WINMM.dll", timeBeginPeriod, ReturnZero, 4), AL("WINMM.dll", timeEndPeriod, ReturnZero, 4),
    AL("WINMM.dll", joyGetNumDevs, ReturnZero, 0), AL("WINMM.dll", midiInGetNumDevs, ReturnZero, 0),
    F("ADVAPI32.dll", GetUserNameA, 8),
    {0, 0, 0, 0},
};
