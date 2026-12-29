#ifndef CODRECOMP_SHADER_PREP_H
#define CODRECOMP_SHADER_PREP_H
void shader_prep_frame(void);     // every frame: starts and collects the background compilation
void shader_prep_load(void);      // a mission starts loading: finish and load every program
void shader_archive_flush(void);  // save new programs (.gl4es.psa)
int window_shader_permille(void); // progress on the loading screen, -1 when not preparing
int shader_prep_wants_help(void); // helper processes can take part of the work
#endif
