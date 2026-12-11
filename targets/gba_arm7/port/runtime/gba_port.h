#ifndef GBA_PORT_H
#define GBA_PORT_H

#include "gba.h"
#include "../../translator/rt/gba_cpu.h"

extern Gba gba_machine;
void gba_host_frame(void);
int gba_video_open(void);
void gba_video_post(void);
void gba_cpu_tick(gba_cpu_t *cpu, unsigned cycles);
void gba_cpu_run(void);

#endif
