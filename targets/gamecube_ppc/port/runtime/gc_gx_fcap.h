/* GX capture, pack recording and FIFO replay hooks.
 * Nearest existing: gc_gx_trace.c - logs GX commands without normalized records or replay data. */
#ifndef GC_GX_FCAP_H
#define GC_GX_FCAP_H

#include "gc_gx_dev.h"
#include "frame_capture.h"

#define GX_TMEM_SIZE 0x100000u
#define GX_PACK_TMEM 0x10000000u
#define GX_PACK_EFB 0x10000001u
#define GX_PACK_DEPTH 0x10000002u
#define GX_PACK_EFB_TEXTURE 0x10000003u

extern int gx_pack_on;
extern int gx_fcap_ok;
void gx_pack_init(void);
void gx_pack_start(void);
void gx_pack_check_end(void);
void gx_pack_cmd(const u8 *data, u32 size);
void gx_pack_mem(const u8 *data, u32 size);
void gx_pack_surface(u32 address, ID3D11Texture2D *texture, const u32 *header, u32 words);

static inline u8 *gx_mem(u32 address, u32 size)
{
    u8 *p = gc_ram(address, size);
    if (gx_pack_on && p && size) gx_pack_mem(p, size);
    return p;
}

void gx_tex_digest(u32 map, char hex[65]);
#ifdef GC_REPLAY_TESTS
extern int gx_replay_plant;
#endif
void gx_fcap_begin(void);
void gx_fcap_skip(u32 prim, u32 count, const char *reason, int expected);
void gx_fcap_clear(int all);
void gx_fcap_draw(u32 prim, u32 count, const GxVtx *v, const D3D11_VIEWPORT *vp, const D3D11_RECT *sc);
void gx_fcap_copy(ID3D11Texture2D *texture, u32 x, u32 y, u32 w, u32 h, const char *kind);
void gx_fcap_xfb(u32 x, u32 y, u32 w, u32 h);
void gx_fcap_prefix(void);
int gx_fcap_has_final(void);
u8 *gx_read_pixels(ID3D11Texture2D *texture, u32 x, u32 y, u32 w, u32 h);
int gx_sha256(const void *data, u32 size, char hex[65]);

int gx_fifo_replay(const u8 *data, u32 size, u32 max_draw, int (*before)(u32, void *), void *ctx);
void gx_efb_blit_target(u32 x, u32 y, u32 w, u32 h, ID3D11RenderTargetView *target, const u32 rect[4]);
void gx_tmem_load(u32 offset, const u8 *data, u32 size);
void gx_tex_pack_save(void);
int gx_tex_pack_load(const u8 *data, u32 size);
#ifdef GC_GPU_REPLAY
int gx_replay_device(int warp);
#endif

#endif
