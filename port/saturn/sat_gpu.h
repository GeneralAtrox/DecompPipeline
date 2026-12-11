/* Saturn kit: VDP1 drawn on the GPU at the window's resolution (sat_v1g.c), the VDP2 picture finished there with it
 * (sat_v2g.c), their shaders (sat_gpu_hlsl.c). --vdp1 gpu|soft (soft unless chosen), --vdp1-scale 1|2|4|screen,
 * --vdp1-mesh fine|original. Design: C:\Projects\SegaSaturn\Robopit\.work\gpu\DESIGN.md (the card's) and the files' heads.
 *
 * Nearest existing: sat_vdp.h (the software chips' shared state); this is the GPU side of the same two chips. */
#ifndef SAT_GPU_H
#define SAT_GPU_H

#include "sat.h"
#include "sat_vdp.h"
#include "present.h"

/* the targets' mapping: framebuffer column c (Saturn x + the list's ox) covers target dots lo(c)..lo(c+1)-1 */
typedef struct {
    int nx, dx, ny, dy; /* lo(c) = floor(c * nx / dx) across, floor(y * ny / dy) down */
    int ox;             /* the framebuffer columns' x offset (sat_wide.c), the same for both targets */
    u32 vw, vh;         /* the VDP1 targets' size */
} SatGpuMap;
extern SatGpuMap sat_gpu_map;
static __inline int sat_gpu_fdiv(int a, int b) { return a >= 0 ? a / b : -((-a + b - 1) / b); }
static __inline int sat_gpu_lox(int c) { return sat_gpu_fdiv(c * sat_gpu_map.nx, sat_gpu_map.dx); }
static __inline int sat_gpu_loy(int y) { return sat_gpu_fdiv(y * sat_gpu_map.ny, sat_gpu_map.dy); }

/* sat_v1g.c */
int sat_v1g_option(const char *arg, const char *value); /* --vdp1, --vdp1-scale, --vdp1-mesh, --vdp1-plant; 0 if not one */
int sat_v1g_wanted(void);                      /* --vdp1 gpu: the device is opened even with no window */
int sat_gpu_batch(void);                       /* sat_video.c: a play run's picture on the GPU under one take of gfx_lock; 1 if taken */
void sat_gpu_batch_end(int taken);
int sat_v1g_on(void);                          /* wanted, a device, and the game has not touched its framebuffer */
int sat_v1g_draw(u8 *guest_fb, u8 *wide_fb);   /* sat_vdp1.c: 1 if the list was drawn on the GPU (not on the CPU) */
extern int sat_v1g_listing;                    /* the list being walked is recorded for the GPU (sat_vdp1.c) */
extern int sat_v1g_replay;                     /* capture replay reads packed native pixels and one field */
static __inline int sat_replay_v1_bytes(void) { return sat_v1g_replay && (sat_v1_reg[1] & 1u); }
static __inline int sat_replay_v1_interlace(void) { return sat_v1g_replay && (sat_v1_reg[3] & 8u); }
static __inline int sat_replay_v1_parity(void) { return (sat_v1_reg[3] >> 2) & 1u; }
static __inline u32 sat_replay_v2_line(u32 y)
{
    return sat_v1g_replay && (sat_v2_reg[1] & 0xc0u) == 0xc0u ? 2u * y + (u32)sat_replay_v1_parity() : y;
}
static __inline u32 sat_replay_v1_width(void) { return sat_replay_v1_bytes() ? 1024u : 512u; }
static __inline u32 sat_replay_v1_height(void) { return sat_replay_v1_interlace() ? 512u : 256u; }
static __inline u32 sat_replay_sprite_word(const u8 *fb, u32 w, u32 x, u32 y)
{
    if (sat_replay_v1_bytes()) return fb[y * 1024u + (w > 512u ? x : x * 2u)];
    u32 o = (y << 10) + (w > 512u ? x : x * 2u);
    o &= ~1u;
    return (u32)fb[o] << 8 | fb[o + 1u];
}
static __inline int sat_replay_v1_shader_flags(void)
{
    return (sat_replay_v1_bytes() ? 8 : 0) | (sat_replay_v1_interlace() ? 16 | (sat_replay_v1_parity() << 5) : 0);
}
static __inline void sat_replay_v1_upload(u16 *dst, const u8 *fb, u32 w, u32 h)
{
    const u32 interlace = (u32)sat_replay_v1_interlace(), bytes = (u32)sat_replay_v1_bytes();
    for (u32 y = 0; y < h; y++)
        for (u32 x = 0; x < w; x++) {
            u32 o = (y >> interlace) * 1024u + x * (2u - bytes);
            dst[y * w + x] = bytes ? fb[o] : (u16)(fb[o] << 8 | fb[o + 1u]);
        }
}
void sat_v1g_begin(void);                      /* the list's state at its top (each walk) */
void sat_v1g_cmd(u32 cmd, u32 ctrl);           /* one command, recorded */
void sat_v1g_erase(const u8 *guest_fb, u32 data, u32 x0, u32 y0, u32 x1, u32 y1); /* sat_wide.c, with the CPU's erase */
void sat_v1g_fb_touched(int write);            /* sat_vdp.c: the game read or wrote a VDP1 framebuffer */
void sat_v1g_save(const u8 *guest_fb);         /* sat_wide.c: an in-between frame draws into this framebuffer */
void sat_v1g_restore(const u8 *guest_fb);
ID3D11ShaderResourceView *sat_v1g_shown(const u8 *guest_fb, int *ox); /* its GPU target, NULL if the CPU drew it */
int sat_v1g_scale_get(void);                   /* the menu's Display > VDP1 resolution: 0 Original, 1 2x, 2 4x, 3 Screen */
void sat_v1g_scale_set(int choice);
int sat_v1g_mesh_fine(void);
int sat_v1g_plant(void);                       /* --vdp1-plant: a planted fault for the check (1 extra pixels, 2 blends, 3 a dot) */
void sat_v1g_report(void);                     /* the log's line at exit */
/* one command for sat_gpu_hlsl.c's ps_v1 (its Cmd): corners in target dots (lines: framebuffer columns), the walk's counts,
 * flags (1 h-flip, 2 v-flip, 4 Gouraud, 8 try every line, 16 clockwise, 64 end codes on), Gouraud words, the target box,
 * the clips in framebuffer columns, the lines to add by a corner */
typedef struct {
    int cx[4], cy[4], kind; /* 0 a textured quad, 1 a polygon, 2 a line at the Saturn dot */
    u32 pmod, colr, tex;
    int tw, th;
    u32 flags;
    int steps, sc, l0;
    u32 g01, g23;
    int box[4], sysx, sysy, ux0, uy0, ux1, uy1, nearl, ends; /* ends: the short lines tried first | last << 16 */
} SatV1gRec;
SatV1gRec *sat_v1g_rec_add(void);              /* sat_v1g.c: the next record, cleared */
void sat_v1g_rec_drop(void);                   /* the last one taken draws nothing */
extern u32 sat_v1g_cmds, sat_v1g_big;          /* commands recorded; quads too large for the shader's walk */

/* sat_v2g.c: the CPU's compose hands, per dot, 4 words: the colour with no sprite (A), the top plane's colour (the back
 * screen's if none), a word: bits 0-2 the top plane's priority (0 none), 3-5 the second's, 6 the top's colour
 * calculation, 7-11 its ratio, 12 its colour offset on, 13 offset B, 14 the sprite may show there; and the top two
 * layers, each as its layer + 1 (0 none, 2..6 NBG0..RBG0), the top's in bits 0-2, the second's in 3-5. */
extern u32 sat_v2g_stk[];
typedef struct {
    const u32 *cram;
    u32 cram_mask;
    const u8 *msb; /* each colour's MSB (a sprite's colour calculation condition 3) */
    u32 spctl, ccctl, craoff, clofen, clofsl, w, h, ww, ox;
    const int *prio, *ratio;
    int off[2][3];
    const void *pl;      /* sat_v2p.c: the planes NBG0..NBG3, RBG0 (SatPlane[5]) and those that can show, in layer order */
    const int *act;
    int nact;
    u32 bklines;         /* the back screen has a colour per line */
    const u8 *fb, *src;  /* the CPU's VDP1 framebuffer shown (Clearer text's copy without the lettering), the one with it */
    const u16 *tmask;    /* Clearer text's lettering dots in it, NULL none */
    u32 ssh, sox, smask; /* its row shift, x offset and byte mask (sat_wide.c) */
    int v2on;            /* Clearer text found lettering in the planes (sat_text_v2.c) */
} SatV2gFrame;
int sat_v2g_begin(const u8 *shown_fb, u32 w);  /* sat_vdp2.c: 1 the GPU places the sprite over the CPU's planes, 2 it composes
                                                 the planes too (sat_v2p.c), 6 and the CPU composes them to check it; 0 the CPU */
void sat_v2g_end(const SatV2gFrame *f);        /* the stack is written: compose at the target's size */
int sat_v2g_post(int current, u32 w, u32 h, u32 vb, u32 sw); /* sat_wide.c: 1 if a GPU picture was posted */
void sat_v2g_hold(void);                       /* sat_inb.c: the picture just composed is held back a blank */
void sat_v2g_shot(const u32 **px, u32 *w, u32 *h); /* sat_video.c: the picture for a shot (the GPU's read back) */
/* a feature the GPU's picture cannot carry yet, so the list is drawn and the picture composed on the CPU (sat_v1g_draw asks
 * before each list; sat_v2g_begin then declines its picture): 1 Clearer text, 2 the menu panel, 4 the game's frame hook drew lately */
int sat_v2g_declines(void);
void sat_v2g_frame(int gpu, u32 ww, u32 h, u32 ox); /* sat_vdp2.c, after a compose: the game's frame hook, watched */
void sat_v2g_report(void);                     /* sat_v1g_report: the log's line at exit */
void sat_v2g_consts(const SatV2gFrame *f, int soft); /* the compose's constants and colour memory, bound (b1, t5) */
/* the compose pass over the stack stk: the sprite from the GPU's VDP1 target, or from soft_fb at 1x; which: 0 the picture
 * shown, 1 Clearer text's with the lettering, 2 the picture checked (not shown); read back into out at 1x (1 if so) */
int sat_v2g_comp(const SatV2gFrame *f, ID3D11ShaderResourceView *stk, const u8 *soft_fb, int which, u32 *out);
int sat_v2g_readback(void);                    /* the compose pass was read back into sat_frame */
int sat_v2g_v1(void);                          /* this picture's VDP1 list was drawn on the GPU */
ID3D11Texture2D *sat_v2g_pic(u32 *w, u32 *h);  /* the picture composed last (shown) and its size */
int sat_v2g_drew(void);                        /* the hook drew over one of the last 8 pictures */

/* sat_v2p.c: VDP2's planes composed on the GPU too (--vdp2 gpu|soft|check, --vdp2-plant N, game.json "vdp2") */
int sat_v2p_option(const char *arg, const char *value);
int sat_v2p_wanted(void);                      /* gpu or check: the device is opened even with no window */
void sat_v2p_hold(void);                     /* --vdp2 check: wait for the shaders (at most 2 minutes), so every picture is compared */
int sat_v2p_begin(u32 w, int ready);           /* sat_v2g_begin, locked: 2 this picture's planes on the GPU, 6 checked, 0 not */
void sat_v2p_draw(const SatV2gFrame *f, int how); /* sat_vdp2.c: compose them (how: sat_v2g_begin's answer) */
int sat_v2p_changed(u32 bytes);                /* sat_frame is no longer the picture read back (a hook or stand-in drew) */
int sat_v2p_late(void);                        /* after it: sat_frame was the last picture's, whole (it is shown as it is now) */
int sat_v2p_sync(void);                        /* --vdp2-sync 1: stage 2's way, read back at once and every input uploaded whole */
void sat_v2p_report(void);                     /* the log's lines at exit */

/* sat_gpu_hlsl.c */
ID3D11VertexShader *sat_gpu_vs(const char *entry);
ID3D11PixelShader *sat_gpu_ps(const char *entry);
void sat_gpu_warm(void);   /* sat_v1g.c, --vdp1 gpu: every shader compiled on a thread of its own, from now */
int sat_gpu_pending(void); /* that thread is still compiling: the CPU draws until it is done */

#endif
