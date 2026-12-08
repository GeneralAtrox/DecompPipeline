/* The PowerVR (CLX2) as the SDK layer sees it: texture memory, the render state registers the SDK sets (fog,
 * background plane, clip) and "render this scene", whose display lists are TA parameter streams in guest RAM.
 * Game-free and SDK-free: Kamui 2 (sdk/kamui2_*.c) and later Kamui 1 feed it. No Windows or D3D types here, so SDK
 * modules that include game.h can include it. */
#ifndef PVRX_H
#define PVRX_H

#include "rd_rt.h"

/* Display lists, in the TA's list type order. */
enum { PVRX_LIST_OPAQUE, PVRX_LIST_OPAQUE_MOD, PVRX_LIST_TRANSLUCENT, PVRX_LIST_TRANS_MOD, PVRX_LIST_PUNCH, PVRX_LISTS };

#define PVRX_VRAM_SIZE 0x800000u /* 8 MB texture memory */
#define PVRX_MAX_PASSES 8u

/* One pass of a scene: each list's parameter words, [start, end) as guest cached addresses (start == end: empty). */
typedef struct PvrPass {
    u32 start[PVRX_LISTS], end[PVRX_LISTS];
    int autosort; /* translucent lists are sorted per pixel (else drawn in submission order) */
    int z_clear;  /* the depth buffer starts cleared (else it keeps the previous pass's) */
} PvrPass;

/* pvr_state.c: the texture memory, as the 64-bit-access ("linear") view. */
u8 *pvr_vram(void);
void pvr_vram_written(u32 offset, u32 size); /* the decoded-texture cache drops what overlaps */

/* pvr_state.c: what the SDK sets between scenes */
void pvr_set_fog_table(const u16 entries[128]); /* FOG_TABLE: each entry two 8-bit densities */
void pvr_set_fog_color(u32 argb);               /* FOG_COL_RAM */
void pvr_set_fog_density(u32 reg);              /* FOG_DENSITY: mantissa << 8 | exponent */
void pvr_set_background(const f32 xyz[3][3], const u32 argb[3]); /* the background plane: 3 vertices, colours */
void pvr_set_clip(u32 x0, u32 y0, u32 x1, u32 y1); /* global tile clip, in pixels (inclusive) */
void pvr_set_clip_opens_frame(int on); /* a clip below 640x480 is a share of the whole frame: a wipe that ends at the frame's edges */
void pvr_set_stride(u32 width);                    /* TEXT_CONTROL: the row width of stride textures, texels */
void pvr_set_border(u32 argb);                     /* the border colour, around the picture */
/* pvr_pal.c: palette RAM, what palettized textures (pixel formats 5 and 6) index */
void pvr_set_palette_format(u32 format); /* PAL_RAM_CTRL: 0 ARGB1555, 1 RGB565, 2 ARGB4444, 3 ARGB8888 */
void pvr_set_palette(u32 first, const u32 *entries, u32 count); /* PAL_RAM: entries first.. of the 1024 */
/* FPU_SHAD_SCALE: cheap shadow, where modifier volumes scale the shadow polygons' colours by intensity / 256
 * (0..255); a negative intensity selects the two-parameter polygons instead. */
void pvr_set_cheap_shadow(s32 intensity);

/* pvr_pack.c: --texture-pack DIR|on|off (texture packs: replacement images, host-side only); the arguments taken */
int pvr_pack_option(const char *arg, const char *value);
/* pvr_pack_load.c, from the SDK's kmLoadTexture as a texture's bytes land: its pack image (if any) starts loading on the
 * loader's thread, ahead of the frame that first draws it. tcw: the format bits and address the game's TCW will have. */
void pvr_pack_hint(u32 tcw, u32 w, u32 h, u32 stride);
/* pvr_pack_load.c, from the SDK's kmCreateTextureSurface (w 0: kmFreeTexture): a texture surface's TCW (format bits and
 * address) and size, so a write a game's own library makes into texture memory (port_texture_written: it copies the
 * bytes itself, not through kmLoadTexture) hints it too: pvr_pack_written, the write that reaches its last texel byte. */
void pvr_pack_surface(u32 tcw, u32 w, u32 h);
void pvr_pack_written(u32 offset, u32 size);

/* pvr_parts.c, from the SDK: where each TA list's write position is kept (uncached addresses, PVRX_LISTS of them),
 * and the start of a scene (the parts of the one before are spent). */
void pvr_parts_lists(const u32 *ptrs);
void pvr_parts_scene(void);

/* pvr_draw.c: draws a scene's passes into the frame target. Returns 0 when nothing could be drawn. */
int pvr_render(const PvrPass *passes, u32 count);
void pvr_render_part(void); /* the next render draws a view into the frame, not its last (KM_RENDER_NOFLIP) */
int pvr_read_frame(void *rgb565, u32 width, u32 height); /* the last frame, scaled to width x height; 0 if none */

/* ta_parse.c: a parameter's size as the TA reads it: a polygon header's words (8 or 16), the vertex type its PCW
 * sets, a vertex's words (8 or 16) by that type (sprites are type 15, modifier volume triangles 17: 16 words). */
u32 ta_header_words(u32 pcw);
u32 ta_vertex_type(u32 pcw);
u32 ta_vertex_words(u32 type);

/* The SDK's to-do log: calls reached with arguments the module does not handle yet, each text once per run. */
void pvr_todo(const char *fmt, ...);

#endif
