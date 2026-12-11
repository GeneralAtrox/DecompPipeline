/* The GX decoder's parts: the command stream the game writes to the write-gather pipe (and the display lists it calls)
 * decoded into register state and draws (gc_gx_fifo.c, gc_gx_state.c), each draw's vertices read from the descriptor
 * (gc_gx_vtx.c) and transformed as XF would (gc_gx_xf.c), its textures decoded from guest memory (gc_gx_tex.c,
 * gc_gx_texcache.c), its TEV stages run by one generic pixel shader (gc_gx_tev.c), all on the host's Direct3D 11 device
 * (the base's, port/base/present.h) by gc_gx_d3d.c; EFB copies (gc_gx_efb.c) to the XFB end frames, which can be saved
 * (gc_gx_shot.c); gc_gx_trace.c logs one frame's draws for debugging. */
#ifndef GC_GX_H
#define GC_GX_H

#include "gc.h"

/* The GX command opcodes */
enum {
    GX_NOP = 0x00, GX_LOAD_CP = 0x08, GX_LOAD_XF = 0x10, GX_LOAD_INDX_A = 0x20, GX_LOAD_INDX_B = 0x28, GX_LOAD_INDX_C = 0x30,
    GX_LOAD_INDX_D = 0x38, GX_CALL_DL = 0x40, GX_METRICS = 0x44, GX_INVL_VC = 0x48, GX_LOAD_BP = 0x61,
    GX_DRAW_QUADS = 0x80, GX_DRAW_QUADS2 = 0x88, GX_DRAW_TRIANGLES = 0x90, GX_DRAW_TRISTRIP = 0x98, GX_DRAW_TRIFAN = 0xA0,
    GX_DRAW_LINES = 0xA8, GX_DRAW_LINESTRIP = 0xB0, GX_DRAW_POINTS = 0xB8
};

typedef struct GxState {
    u32 cp[256];    /* the command processor: vertex descriptor (0x50, 0x60), attribute tables (0x70..0x97), arrays (0xa0..) */
    u32 xf[0x1058]; /* the transform unit: matrix memory (0x0000..0x04ff, lights from 0x0600) and its registers (0x1000..) */
    u32 bp[256];    /* the pixel side: TEV, textures, blend, EFB copies */
    u32 tev_reg[8]; /* BP 0xe0..0xe7 as colour registers (bit 23 clear) */
    u32 tev_kon[8]; /* the same addresses as konstant colours (bit 23 set) */
} GxState;

extern GxState g_gx;

/* One vertex as read from the stream (gc_gx_vtx.c), before XF */
typedef struct GxIn {
    f32 pos[3], nrm[3], tex[8][2];
    f32 nbt[2][3]; /* NBT's second and third vectors (XF source rows 3 and 4) */
    u8 col[2][4];  /* RGBA */
    u8 pnmtx;      /* position matrix row (of 4 words) */
    u8 texmtx[8];  /* texture matrix rows */
    u8 has;        /* bit 0 normal, 1 colour 0, 2 colour 1, 3 binormal and tangent */
    u8 has_tex;    /* bit n: texcoord n */
} GxIn;

/* One vertex as the host draws it (gc_gx_xf.c): clip-space position (Direct3D's depth range), the two colour channels,
 * the generated texture coordinates */
typedef struct GxVtx {
    f32 pos[4];
    u8 col[2][4];
    f32 uv[8][3];
} GxVtx;

/* gc_gx_state.c */
void gx_cp_write(u32 reg, u32 v);
void gx_xf_write(u32 addr, u32 v);
void gx_bp_write(u32 v);
void gx_load_indx(u32 which, u32 v); /* LOAD_INDX_A..D: XF words from array 12 + which */
u32 gx_vertex_size(u32 vat);         /* bytes of one vertex in the current descriptor and attribute table vat (0..7) */
u32 gx_bp_count(u32 reg);            /* writes to one BP register so far */
void gx_state_report(void);

/* gc_gx_vtx.c: the draw's count vertices from data into in[] */
void gx_vtx_decode(u32 vat, u32 count, const u8 *data, GxIn *in);
/* gc_gx_xf.c: one vertex through XF */
void gx_xf_vertex(const GxIn *in, GxVtx *out);
void gx_xf_snap(GxVtx *v, f32 x0, f32 y0, f32 width, f32 height); /* onto Flipper's 1/16 pixel grid, in a viewport */
f32 gx_xf_f(u32 addr); /* an XF word as a float */

/* gc_gx_tex.c: one texture's texels as RGBA8 (w x h) from guest memory; 0 if the format is not one we decode */
u32 gx_tex_bytes(u32 fmt, u32 w, u32 h);
int gx_tex_decode(u8 *rgba, const u8 *src, u32 fmt, u32 w, u32 h, const u8 *tlut, u32 tlut_fmt);
void gx_tmem_bp(u32 reg, u32 val); /* BP 0x64/0x65: a TLUT load into TMEM */
const u8 *gx_tmem(u32 offset);
u32 gx_tlut_loads(void);
u32 gx_tlut_gen(void); /* bumped when a TLUT load changes TMEM's bytes */

/* gc_gx_texcache.c: the texture each map's BP registers name, as a shader resource; samplers; EFB copies */
struct ID3D11ShaderResourceView;
struct ID3D11SamplerState;
struct ID3D11ShaderResourceView *gx_tex_bind(u32 map, struct ID3D11SamplerState **samp);
void gx_tex_invalidate(void); /* BP 0x66: the game says texture memory changed */
void gx_tex_new_frame(void);
void gx_tex_efb_copy(u32 addr, u32 ctl, void *efb_tex, u32 x, u32 y, u32 w, u32 h); /* ctl: BP 0x52 (its format) */
extern u32 gx_tex_views; /* the draw's EFB copies' views, 4 bits a map (gc_gx_texcache.c); cleared before its maps bind */
extern u32 gx_tex_prec;  /* their EFB's format, 2 bits a map: 1 no alpha (reads 255), 2 RGBA6, 3 RGB565 */
void gx_tex_report(void);

/* gc_gx_tev.c: the TEV shader's source and its constants from BP */
extern const char gx_tev_hlsl[];
#define GX_TEV_CB_WORDS 108u
void gx_tev_constants(u32 *cb);

/* gc_gx_d3d.c: the host's side */
void gx_draw(u32 prim, u32 vat, u32 count, const u8 *data, u32 bytes);
void gx_efb_copy(u32 ctl); /* BP 0x52 */
void gx_d3d_report(void);
u32 gx_dst_alpha(void); /* BP 0x42's constant alpha as 0x100 | alpha when written, else 0 (gc_gx_logic.c) */
u32 gx_logic_mode(void); /* the TEV output a logic op blends: 0 as is, 1 inverted, 2 ones */

/* gc_gx_efb.c: EFB copies to the XFB so far (the frame number) */
u32 gc_gx_frames(void);
void gx_efb_encode(u8 *out, u32 seg, u32 rows, const u8 *rgba, u32 w, u32 h, u32 ctl, u32 view);

/* gc_gx_trace.c: GC_GX_TRACE=N, frame N's draws logged with their state */
int gx_trace_on(void);
void gx_trace_draw(u32 prim, u32 vat, u32 count, const GxIn *in, const GxVtx *out);
void gx_trace_copy(u32 ctl, u32 dst); /* an EFB copy among the frame's draws */
extern const u8 *gx_trace_data;

/* gc_gx_shot.c: --shot-frames N,N,...: frame N (an XFB copy) as frame_NNNN.png in shots/ beside the log */
int gx_shot_option(const char *list);
void gx_shot_frame(u32 frame);
int gx_capture_bmp(const char *path);

#endif
