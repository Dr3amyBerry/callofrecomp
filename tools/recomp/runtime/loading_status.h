#pragma once
#include <stdatomic.h>
#include <string.h>
/* map: name from the engine's "Server: <map>" line, the start of a map load
 * (devmap, new game or a saved game); map_serial counts map loads and
 * map_done is set when that load ends (CL_InitCGame), for the loading bar.
 * The line only counts right after "Server Initialization" (map_next): in English
 * and German the game also announces setting changes with it ("Server: g_speed
 * changed to 190", UO's bomber mission). */
typedef struct { atomic_int phase; int pending, initialized, mission, map_next; char line[512]; unsigned used;
    char map[64]; atomic_uint map_serial; atomic_int map_done; } loading_status;
static inline void loading_status_init(loading_status *s){
    memset(s,0,sizeof *s);atomic_init(&s->phase,1);
    atomic_init(&s->map_serial,0);atomic_init(&s->map_done,0);
}
static inline int loading_status_get(loading_status *s){return atomic_load_explicit(&s->phase,memory_order_relaxed);}
static inline void loading_status_line(loading_status *s){
    int phase=0;
    if(s->map_next&&!strncmp(s->line,"Server: ",8)&&s->line[8]){
        s->map_next=0;
        unsigned n=0;
        for(const char *c=s->line+8;*c&&*c!=' '&&*c!='\r'&&n<sizeof s->map-1;c++)s->map[n++]=*c;
        s->map[n]=0;
        atomic_store_explicit(&s->map_done,0,memory_order_relaxed);
        atomic_fetch_add_explicit(&s->map_serial,1,memory_order_release);
        s->mission=1;phase=5;  // the map load starts here, before Server Initialization
    }
    if(phase);
    else if(strstr(s->line,"FS_Startup"))phase=2;
    else if(strstr(s->line,"Initializing OpenGL"))phase=3;
    else if(strstr(s->line,"Server Initialization")||strstr(s->line,"Loading surfaces")){
        s->mission=1;phase=5;
        if(strstr(s->line,"Server Initialization"))s->map_next=1;
    }
    else if(s->mission&&strstr(s->line,"Loading "))phase=5;
    else if(strstr(s->line,"Parsing menu file")&&!s->mission)phase=4;
    // A map load restarts the file system and the renderer ("FS_Startup",
    // "Initializing OpenGL"): stay on the mission phase until it ends.
    if(phase&&phase!=5&&atomic_load_explicit(&s->map_serial,memory_order_relaxed)
            &&!atomic_load_explicit(&s->map_done,memory_order_relaxed))phase=5;
    if(phase){s->pending=0;atomic_store_explicit(&s->phase,phase,memory_order_relaxed);}
    if(strstr(s->line,"CL_InitCGame:"))atomic_store_explicit(&s->map_done,1,memory_order_release);
    if(strstr(s->line,"Common Initialization Complete")||strstr(s->line,"CL_InitCGame:")){
        s->initialized=1;s->mission=0;
        s->pending=1;atomic_store_explicit(&s->phase,6,memory_order_relaxed);
    }else if(s->initialized&&!s->mission&&loading_status_get(s)==4
            &&strstr(s->line,"UI menu load time =")){
        s->pending=1;atomic_store_explicit(&s->phase,6,memory_order_relaxed);
    }
}
static inline void loading_status_feed(loading_status *s,const char *text){
    for(;*text;text++){
        if(*text=='\n'){s->line[s->used]=0;loading_status_line(s);s->used=0;}
        else if(s->used<sizeof s->line-1)s->line[s->used++]=*text;
    }
}
static inline void loading_status_frame(loading_status *s){
    if(s->pending){s->pending=0;atomic_store_explicit(&s->phase,0,memory_order_relaxed);}
}
