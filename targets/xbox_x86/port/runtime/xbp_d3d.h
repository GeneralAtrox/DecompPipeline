/* The kit's Direct3D 8 (XDK 4721) on the base's Direct3D 11: the cut D3D8 functions (xbp_hle.c) are answered here by
 * their XDK names. Resources are the title's own structs in guest memory (D3DResource: Common, Data, Lock; a pixel
 * container adds Format and Size; a surface adds Parent), read where they are used, because titles build vertex
 * buffers and textures themselves (XGSetTextureHeader, D3DResource_Register) as often as through D3D. State is kept
 * here; a draw turns the title's vertices into one host vertex form and draws them with one shader that does the
 * fixed-function work of stage 0 (xbp_d3d_gpu.c). Programmable vertex shaders and render-to-texture are not drawn yet
 * and are counted. */
#ifndef XBP_D3D_H
#define XBP_D3D_H
#include "xbp.h"

#define D3A(i) rd32(c->esp + 4u + 4u * (u32)(i))
typedef float f32x;

enum { XBP_TSS_TEXCOORD = 28 };

/* D3DCOMMON_TYPE_* (Common bits 16..18) */
enum { XR_VB = 0, XR_IB = 1, XR_PUSH = 2, XR_PAL = 3, XR_TEX = 4, XR_SURF = 5 };

typedef struct XbpTexInfo { /* a pixel container's shape, from its Format and Size words */
    u32 data, fmt, w, h, pitch, levels, swizzled, cube, bpp, dxt; /* data: physical; bpp in bits; dxt: 0, 1, 3 or 5 */
} XbpTexInfo;

typedef struct XbpD3d {
    u32 d3d, device, backbuffer, depth, rt, zs, bb_w, bb_h;
    u32 tex[4], pal[4], stream[16], stride[16], ib, base_vertex, vshader;
    f32x xf[10][16];  /* D3DTS_VIEW 0, PROJECTION 1, TEXTURE0..3 2..5, WORLD 6..9 */
    f32x vp[6];       /* X Y Width Height MinZ MaxZ */
    u32 simple[0x60]; /* the simple render states by NV2A method, (method - 0x300) / 4 */
    u32 cull, front, zenable, fill, tfactor, stencil, vbcb, vbdata;
    u32 tss[4][32];   /* texture stage states by the XDK's D3DTSS numbering */
    u32 draws, skipped_vs, skipped_rt, skipped_fmt, frames, clears;
    u32 pshader, constant_mode;
    struct {
        u32 mode, gen, enable, color;
        f32x params[3], plane[4];
    } fog;
    u32 tss_guest;
    u32 ps_const[8], ps_written;
} XbpD3d;
extern XbpD3d g_xd;

/* Xbox D3DPIXELSHADERDEF and the guest D3D pixel shader object's layout. */
#define XBP_PS_DEF_WORDS 60u
#define XBP_PS_DEF_PTR 8u
const u32 *xbp_ps_definition(u32 handle);
int xbp_ps_premultiplied(u32 handle);
u32 xbp_ps_composite_stage(u32 handle);
/* xbp_d3d.c */
int xbp_d3d_role(const XbpFn *f, XbCpu *c, u32 *ret);
void xbp_d3d_report(void);
u32 xbp_d3d_object(u32 size);
/* xbp_d3d_res.c */
int xbp_d3d_res_call(const char *name, XbCpu *c, u32 *ret);
u32 xbp_res_type(u32 res);
int xbp_tex_info(u32 res, XbpTexInfo *t);
static inline void xbp_target_size(u32 *w, u32 *h)
{
    XbpTexInfo info;
    *w = g_xd.bb_w ? g_xd.bb_w : 640u;
    *h = g_xd.bb_h ? g_xd.bb_h : 480u;
    if (g_xd.rt != g_xd.backbuffer && xbp_tex_info(g_xd.rt, &info)) *w = info.w, *h = info.h;
}
u32 xbp_surface_new(u32 w, u32 h, u32 fmt);
/* xbp_d3d_state.c */
int xbp_d3d_state_call(const char *name, XbCpu *c, u32 *ret);
void xbp_d3d_state_init(void);
void xbp_d3d_tss_sync(void);
f32x xbp_fog_coordinate(const f32x *pos, f32x spec_alpha, f32x fog_coord);
int xbp_d3d_simple_state(u32 method, u32 value);
int xbp_query_call(const char *name, XbCpu *c, u32 *ret);
int xbp_query_method(u32 method, u32 value);
void xbp_query_poll(void);
int xbp_block_call(const char *name, XbCpu *c, u32 *ret);
void xbp_block_sync_recording(void);
void xbp_block_mark(const void *field, size_t size);
void xbp_block_mark_constant(u32 at);
void xbp_d3d_sync_indices(void);
#define XBP_MARK(field) xbp_block_mark(&(field), sizeof(field))
/* xbp_d3d_push.c: guest CDevice command ring */
void xbp_push_init(void);
void xbp_push_flush(void);
int xbp_push_call(const char *name, XbCpu *c, u32 *ret);
void xbp_push_report(void);
int xbp_push_vertex_method(u32 method, u32 value);
/* xbp_d3d_draw.c: the draw calls, vertices turned into host vertices (clip space, texture 0, colour) */
typedef struct XbpHv {
    f32x p[4], uv[2];
    u32 c; /* D3DCOLOR, ARGB */
    f32x uv_extra[3][2], fog;
    u32 specular; /* D3DCOLOR, ARGB */
    f32x tex_z[4], tex_q[4];
} XbpHv;
enum { XG_POINTS, XG_LINES, XG_TRIS };
int xbp_d3d_draw_call(const char *name, XbCpu *c, u32 *ret);
/* xbp_d3d_gpu.c */
int xbp_gpu_init(u32 bb_w, u32 bb_h);
void xbp_gpu_clear(u32 flags, u32 argb, f32x z, u32 stencil);
void xbp_gpu_draw(int topo, const XbpHv *v, u32 nv, const u32 *idx, u32 ni, int pretransformed);
void xbp_d3d_submit(u32 prim, const XbpHv *hv, u32 nv, const u16 *idx, u32 count, int pre); /* xbp_d3d_draw.c */
void xbp_d3d_wvp(f32x *o);                                                         /* World x View x Projection */
int xbp_d3d_vsh_call(const char *name, XbCpu *c, u32 *ret);                        /* xbp_d3d_vsh.c */
int xbp_vsh_known(u32 handle);
void xbp_vsh_draw(u32 prim, u32 first, u32 n, const u8 *up, u32 up_stride, const u16 *idx, u32 count);
void xbp_gpu_present(void);
int xbp_gpu_copy_rects(u32 source, u32 rects, u32 count, u32 dest, u32 points);
int xbp_gpu_ready(void);
/* xbp_d3d_tex.c */
void *xbp_tex_srv(u32 res, u32 stage); /* ID3D11ShaderResourceView* of a texture, made or found; NULL if not drawable */
void xbp_tex_new_frame(void);
/* xbp_d3d_shot.c */
int xbp_shot_option(const char *list);
void xbp_shot_frame(u32 frame);

/* xbp_d3d_vsh.c's programs and constants (the GPU pack writes them, xbp_gpu_replay.c restores them) */
#define VSH_MAX 512u
#define INSN_MAX 136u
#define XBP_VSH_HANDLE0 0x00010001u /* the first program's handle; then every second odd number */
typedef struct XbpVshIn {
    u32 used, stream, offset, type;
} XbpVshIn;
typedef struct XbpVsh {
    u32 n, std, code[INSN_MAX][4];
    XbpVshIn in[16];
} XbpVsh;
u32 xbp_vsh_type_bytes(u32 type);
void xbp_vsh_fetch(u32 type, const u8 *data, f32x *result);
void xbp_vsh_push_vertex(const XbpVsh *program, f32x v[16][4], const f32x *matrix, int composite, XbpHv *out);
extern XbpVsh *g_xbp_vsh[VSH_MAX];
extern u32 g_xbp_nvsh;
extern f32x g_xbp_vc[192][4];
/* xbp_d3d_fcap.c: the frame's records for the base's frame capture (frame_capture.h), while g_fcap_on */
extern u32 g_xbp_max_draw; /* xbp_gpu_replay --max-draw: draws past this many are skipped; ~0u for none */
int xbp_d3d_call(const char *name, XbCpu *c, u32 *ret); /* xbp_d3d.c: a D3D8 function by name (the replay's way in) */
void xbp_fcap_call(const char *name, int modelled);
void xbp_fcap_skip(const char *why, int expected);
void xbp_fcap_clear(u32 flags, u32 argb, f32x z, u32 stencil);
int xbp_fcap_draw(int topo, const XbpHv *v, u32 nv, u32 ni, int pre, const void *srv); /* 0: cut by --max-draw */
int xbp_fcap_present(void); /* the back buffer as pass_000.png, its copy and present records, final.png */
u32 xbp_tex_bytes(const XbpTexInfo *t); /* level 0's bytes, as xbp_d3d_tex.c reads them */
int xbp_sha256(const void *p, size_t n, char hex[65]);
void *xbp_gpu_target(void); /* xbp_d3d_gpu.c: the back buffer's ID3D11Texture2D */
/* xbp_d3d_pack.c: XBP_WRITE_GPUPACK=DIR (XBP_GPUPACK_FRAME=N, default 60) writes frame N as a gpu_pack_v1 */
extern int g_xbp_pack_on, g_xbp_pack_armed;
extern char g_xbp_pack_game[64];
void xbp_pack_init(void);
void xbp_pack_begin(u32 frame, int with_state);
void xbp_pack_call(const char *name, const XbCpu *c);
void xbp_pack_swap(u32 frames); /* at each Swap: ends the pack being written, or starts the wanted one */

#endif
