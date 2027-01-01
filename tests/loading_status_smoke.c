#include "loading_status.h"
#include <stdio.h>
#include <string.h>
int main(void){
    loading_status status; loading_status_init(&status);
    if(loading_status_get(&status)!=1)return 1;
    loading_status_feed(&status,"----- FS_Sta");
    loading_status_feed(&status,"rtup -----\n");
    if(loading_status_get(&status)!=2)return 2;
    loading_status_feed(&status,"Parsing menu file:ui/main.menu\n");
    if(loading_status_get(&status)!=4)return 3;
    loading_status_frame(&status);
    if(loading_status_get(&status)!=4)return 4;
    loading_status_feed(&status,"--- Common Initialization Complete ---\n");
    if(loading_status_get(&status)!=6)return 5;
    loading_status_frame(&status);if(loading_status_get(&status)!=0)return 6;
    // A menu-only video restart has no second Common Initialization milestone.
    loading_status_feed(&status,"Initializing OpenGL subsystem\nParsing menu file:ui/main.menu\nUI menu load time = 100 milli seconds\n");
    loading_status_frame(&status);if(loading_status_get(&status)!=0)return 10;
    loading_status_feed(&status,"------ Server Initialization ------\nLoading surfaces...\n");
    if(loading_status_get(&status)!=5)return 7;
    loading_status_feed(&status,"----- Client Initialization Complete -----\n");
    loading_status_frame(&status);if(loading_status_get(&status)!=5)return 8;
    // Reinitializing graphics and parsing UI during a mission is not readiness.
    loading_status_feed(&status,"Initializing OpenGL subsystem\nParsing menu file:ui/main.menu\nUI menu load time = 100 milli seconds\n");
    loading_status_frame(&status);if(loading_status_get(&status)==0)return 11;
    loading_status_feed(&status,"------ Server Initialization ------\nServer: stalingrad\r\n");
    if(strcmp(status.map,"stalingrad")||atomic_load(&status.map_serial)!=1||atomic_load(&status.map_done))return 12;
    // The map load restarts the file system: the phase stays on the mission.
    loading_status_feed(&status,"----- FS_Startup -----\n");
    if(loading_status_get(&status)!=5)return 14;
    loading_status_feed(&status,"CL_InitCGame: 11.82 seconds\n");
    loading_status_frame(&status);if(loading_status_get(&status)!=0)return 9;
    if(!atomic_load(&status.map_done))return 13;
    // A setting announced while playing is not a map load (issue #20: the loading screen stayed up).
    loading_status_feed(&status,"Server: g_speed changed to 190\n");
    loading_status_frame(&status);
    if(loading_status_get(&status)!=0||strcmp(status.map,"stalingrad")||atomic_load(&status.map_serial)!=1)return 15;
    loading_status_feed(&status,"------ Server Initialization ------\nServer: trainbridge\n");
    if(strcmp(status.map,"trainbridge")||atomic_load(&status.map_serial)!=2||loading_status_get(&status)!=5)return 16;
    puts("Loading state: split output, menu, mission, presentation barrier OK");return 0;
}
