#pragma once
#include <stdint.h>
#include <string.h>
/* page[]: 2 MiB of BSS, not a copy of game memory. Rebuilt only when modules
   change. split[] is written only for SPLIT pages (never cleared, so only the
   few code pages of it are ever touched). */
/* A dispatch_index is zero-initialized (BSS in guest.c). Each rebuild
   increments generation; hints from earlier module layouts then fail closed. */
typedef struct {
    uint16_t page[1u<<20];
    uint64_t generation;
    uint16_t split[1u<<20];
} dispatch_index;
typedef struct {
    uint64_t generation;
    int last_chunk; /* -1 means not cached */
} dispatch_recent;
/* page[p] & DISPATCH_PAGE_INDEX = i + 1, where i is the last chunk written to
   page p (0 = none), as before. Two flags let the dispatcher skip every range
   check, because dispatch_index_find() is then known for the whole page:
   - FULL: chunk i covers the whole page, so find() = i for every PC in it;
   - SPLIT: chunk i starts at offset split[p] inside the page and runs to its
     end, and chunk i - 1 covers the page up to there, so find() = i - 1 below
     split[p] and i from it on (the layout of two consecutive chunks).
   Any other page (holes, three or more chunks) keeps the old range checks.
   Chunk indices stay below 4096 (guest.c), well inside DISPATCH_PAGE_INDEX. */
#define DISPATCH_PAGE_FULL 0x8000u
#define DISPATCH_PAGE_SPLIT 0x4000u
#define DISPATCH_PAGE_INDEX 0x3fffu
static inline void dispatch_index_build(dispatch_index *index,const recomp_chunk *chunks,int count){
    uint64_t next_generation=index->generation+1;
    /* Clearing page[] must not clear the generation, used by dispatch hints. */
    memset(index->page,0,sizeof index->page);
    index->generation=next_generation;
    if(count>(int)DISPATCH_PAGE_INDEX)count=(int)DISPATCH_PAGE_INDEX; /* never in guest.c (<= 4096) */
    for(int i=0;i<count;i++){
        if(chunks[i].end<=chunks[i].start)continue;
        uint32_t end=(chunks[i].end-1)>>12;
        for(uint32_t p=chunks[i].start>>12;p<=end;p++)index->page[p]=(uint16_t)(i+1);
    }
    /* Second pass over the pages each chunk touches, with their final writer. */
    for(int i=0;i<count;i++){
        uint64_t start=chunks[i].start,end=chunks[i].end;
        if(end<=start)continue;
        for(uint64_t p=start>>12;p<<12<end;p++){
            if(index->page[p]!=(uint16_t)(i+1))continue;
            uint64_t page_start=p<<12,page_end=page_start+4096;
            if(end<page_end)continue;
            if(start<=page_start)
                index->page[p]=(uint16_t)(DISPATCH_PAGE_FULL|(unsigned)(i+1));
            else if(i>0&&chunks[i-1].start<=page_start&&chunks[i-1].end>=start){
                index->split[p]=(uint16_t)(start-page_start);
                index->page[p]=(uint16_t)(DISPATCH_PAGE_SPLIT|(unsigned)(i+1));
            }
        }
    }
}
/* Pages the caller handles before any chunk lookup (thunks, exit PC, entry
   hooks) must not take the shortcut; find() is unchanged for them. */
static inline void dispatch_index_unmark_full(dispatch_index *index,uint32_t pc){
    index->page[pc>>12]&=(uint16_t)DISPATCH_PAGE_INDEX;
}
/* &chunks[dispatch_index_find(pc)] when pc is in a FULL or SPLIT page, else
   NULL (then use find()). chunks and the count passed to find() must be the
   ones of the last build, as in guest.c. Dispatcher hot path. */
static inline const recomp_chunk *dispatch_index_fast_chunk(const dispatch_index *index,
        const recomp_chunk *chunks,uint32_t pc){
    uint32_t p=pc>>12;
    unsigned cached=index->page[p];
    if(!(cached&(DISPATCH_PAGE_FULL|DISPATCH_PAGE_SPLIT)))return 0;
    const recomp_chunk *chunk=chunks+((cached&DISPATCH_PAGE_INDEX)-1);
    if((cached&DISPATCH_PAGE_SPLIT)&&(pc&4095u)<index->split[p])chunk--;
    return chunk;
}
/* Index form of dispatch_index_fast_chunk (tests): -1 = use find(). */
static inline int dispatch_index_fast(const dispatch_index *index,const recomp_chunk *chunks,uint32_t pc){
    const recomp_chunk *chunk=dispatch_index_fast_chunk(index,chunks,pc);
    return chunk?(int)(chunk-chunks):-1;
}
static inline int dispatch_index_find(const dispatch_index *index,const recomp_chunk *chunks,int count,uint32_t pc){
    unsigned cached=index->page[pc>>12]&DISPATCH_PAGE_INDEX;
    if(!cached)return -1;
    int candidate=(int)cached-1;
    if(candidate<count&&pc>=chunks[candidate].start&&pc<chunks[candidate].end)return candidate;
    /* Adjacent chunks commonly share a 4-KiB index page. The index keeps
       the last chunk on the page: test its immediate predecessor before
       falling back to a binary search. Pages with more than two chunks,
       including holes, still use the exact-range fallback. */
    if(candidate>0&&candidate<count&&pc>=chunks[candidate-1].start
       &&pc<chunks[candidate-1].end)return candidate-1;
    /* Chunks can share a 4-KiB page. Check exact boundaries on those pages. */
    int lo=0,hi=count-1;
    while(lo<=hi){int mid=(lo+hi)/2;
        if(pc<chunks[mid].start)hi=mid-1;
        else if(pc>=chunks[mid].end)lo=mid+1;
        else return mid;
    }
    return -1;
}

/* Optional per-guest_run() fast path. No dynamic allocation and no change to
   normal dispatch_index_find(). Recheck both PC boundaries on every hit.
   A module load/unload rebuild invalidates the cached index by generation.
   The hint is local to guest_run, so recursion/reentrancy never shares it. */
static inline int dispatch_index_find_recent(
    const dispatch_index *index, const recomp_chunk *chunks, int count,
    uint32_t pc, dispatch_recent *recent) {
    if (recent->last_chunk >= 0 &&
            recent->generation == index->generation &&
            recent->last_chunk < count) {
        const recomp_chunk *chunk = &chunks[recent->last_chunk];
        if (pc >= chunk->start && pc < chunk->end)
            return recent->last_chunk;
    }
    int found = dispatch_index_find(index, chunks, count, pc);
    recent->last_chunk = found;
    recent->generation = index->generation;
    return found;
}

/* A complete last-entry hint for the ARM64 experiment. The table is immutable
   between dispatch_index_build calls, including changes to callback pointers.
   Keep this local to one guest_run invocation; rebuilding invalidates it.
   Index identity prevents equal generation numbers of separate indexes from
   reusing each other's entry. No guest state is cached or deferred. */
typedef struct {
    const dispatch_index *owner;
    uint64_t generation;
    recomp_chunk entry;
    int last_chunk;
} dispatch_entry_recent;

static inline int dispatch_index_find_entry(
    const dispatch_index *index, const recomp_chunk *chunks, int count,
    uint32_t pc, dispatch_entry_recent *recent) {
    if (recent->last_chunk >= 0 && recent->last_chunk < count &&
            recent->owner == index && recent->generation == index->generation &&
            pc >= recent->entry.start && pc < recent->entry.end)
        return recent->last_chunk;
    int found = dispatch_index_find(index, chunks, count, pc);
    recent->last_chunk = found;
    recent->owner = index;
    recent->generation = index->generation;
    if (found >= 0) recent->entry = chunks[found];
    return found;
}
