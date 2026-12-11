/* sat_fcap.h: the Saturn kit's records for the base's frame capture (frame_capture.h, PORT_CONSOLE_FCAP) and its GPU
 * packs (gpu_pack_v1: the chips' state before a VDP1 list, drawn again by tools/sat_gpu_replay.c with no game code).
 * sat_fcap.c writes the records and pictures, sat_fcap_pack.c the packs.
 *
 * Nearest existing: port/base/frame_capture.h - console-free, it numbers and writes the records a kit hands it. */
#ifndef SAT_FCAP_H
#define SAT_FCAP_H

#include "sat.h"
#include "frame_capture.h"

extern int sat_fcap_cut;       /* VDP1 drawing commands past this many are not drawn (sat_gpu_replay --max-draw); 0 none */
extern int sat_fcap_pack_want; /* a pack is still to be written (SAT_WRITE_GPUPACK); 1 until the variable is read */

/* sat_vdp1_list.c's walk, each command it passes while g_fcap_on or sat_fcap_cut: n the walk's count (1 the first),
 * *nd the drawing commands numbered so far. Records it (the first band only); 0 when it is not to be drawn */
int sat_fcap_v1(u32 cmd, u32 ctrl, int n, int *nd);
void sat_fcap_v1_pre(const u8 *fb);  /* sat_v1_draw, before the list (fb: the framebuffer it draws into): the pack, the clear */
void sat_fcap_v1_post(const u8 *fb); /* after it: pass_000.png */
void sat_fcap_v2(u32 ww, u32 h);     /* sat_compose's end: VDP2's layers, pass_001.png, the present */
/* the frame's records' picture stats member ("\"stats\":{...}") of w x h RGBA into out */
void sat_fcap_stats(char *out, size_t cap, const u8 *rgba, u32 w, u32 h);
/* the display's size from TVMD (as sat_compose reads it) */
void sat_fcap_disp(u32 *w, u32 *h);
extern u8 sat_fcap_rgba[]; /* a picture's RGBA scratch, SAT_MAX_W x SAT_MAX_H (one recorded frame at a time) */
/* sat_fcap_pack.c: the state now, the framebuffer the list draws into as fb (before it draws), as a gpu_pack_v1 folder dir */
int sat_fcap_pack_write(const char *dir, const u8 *fb, const char *game, const char *scene, u32 frame);
void sat_fcap_mkdirs(const char *dir); /* dir and its parents */
void sat_fcap_pack_poll(const u8 *fb); /* sat_fcap_v1_pre: SAT_WRITE_GPUPACK's pack, once, at SAT_GPUPACK_VB's blank */

#endif
