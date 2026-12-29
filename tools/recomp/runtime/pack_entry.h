#pragma once
// Where the file the game just opened lives inside its .pk3 (a zip), so that
// another thread can read it without calling the game (runtime/files.c).
#include <stdint.h>
typedef struct {
    char path[1100];               // host path of the .pk3
    uint32_t method, crc, packed, size;
    uint64_t data;                 // offset of the compressed bytes
} pack_entry;
void files_pack_watch(void);                             // note the .pk3 reads from now on
int files_pack_find(const char *name, pack_entry *out);  // the entry among those reads
