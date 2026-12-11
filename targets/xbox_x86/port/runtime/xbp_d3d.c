/* The cut D3D8 functions by name (xbp_d3d.h): each is looked up once, by the plain XDK name libmatch gave it, in the
 * device table here or in the resource and state tables; a name none of them knows keeps the M0 answer (0, S_OK).
 *
 * Nearest existing: xbp_hle.c's role switch (the M0 answers) - roles name a kind of function, this dispatch needs
 * the function itself; targets/xbox360_ppc/port/runtime/xb_d3d.c answers the Xbox 360's D3D by its own records. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"
#include "frame_capture.h"

XbpD3d g_xd;
extern const u32 xbp_d3d_device_layout[4]; /* CDevice address, singleton slot, buffer array offset and capacity */
typedef int (*D3dH)(XbCpu *c, u32 *r);
typedef struct D3dEnt {
    const char *name;
    D3dH h;
} D3dEnt;

static u32 s_slab, s_slab_left;
static u32 s_unknown_first;

u32 xbp_d3d_object(u32 size)
{
    size = (size + 31u) & ~31u;
    if (size > s_slab_left) {
        u32 p = xbp_alloc(0x10000u, 0x1000u, 0, XBP_KRES, 1);
        if (p == 0xFFFFFFFFu) xbp_stop("memory", "no room for a D3D object", size);
        s_slab = XBP_KSEG | p, s_slab_left = 0x10000u;
    }
    s_slab += size, s_slab_left -= size;
    return s_slab - size;
}

static int h_create8(XbCpu *c, u32 *r)
{
    (void)c;
    if (!g_xd.d3d) g_xd.d3d = xbp_d3d_object(64);
    *r = g_xd.d3d;
    return 1;
}

/* Direct3D_CreateDevice(Adapter, DeviceType, hFocusWindow, BehaviorFlags, pPresentationParameters, ppDevice) */
static int h_create_device(XbCpu *c, u32 *r)
{
    u32 pp = D3A(4);
    g_xd.bb_w = pp ? rd32(pp) : 640u, g_xd.bb_h = pp ? rd32(pp + 4u) : 480u;
    if (!g_xd.bb_w || g_xd.bb_w > 4096u) g_xd.bb_w = 640u;
    if (!g_xd.bb_h || g_xd.bb_h > 4096u) g_xd.bb_h = 480u;
    if (!g_xd.device) {
        g_xd.device = xbp_d3d_device_layout[0] ? xbp_d3d_device_layout[0] : xbp_d3d_object(0x1000u);
        g_xd.backbuffer = xbp_surface_new(g_xd.bb_w, g_xd.bb_h, 0x1Eu); /* LIN_X8R8G8B8 */
        g_xd.depth = xbp_surface_new(g_xd.bb_w, g_xd.bb_h, 0x2Eu);      /* LIN_D24S8 */
        g_xd.rt = g_xd.backbuffer, g_xd.zs = g_xd.depth;
        if (xbp_d3d_device_layout[1]) {
            u32 buffers = pp ? rd32(pp + 12u) : 1u;
            u32 slots = g_xd.device + xbp_d3d_device_layout[2];
            if (!buffers) buffers = 1u;
            if (buffers >= xbp_d3d_device_layout[3]) buffers = xbp_d3d_device_layout[3] - 1u;
            wr32(xbp_d3d_device_layout[1], g_xd.device);
            wr32(slots, g_xd.backbuffer);
            for (u32 i = 1; i <= buffers; i++) /* the array also includes the front buffer */
                wr32(slots + 4u * i, xbp_surface_new(g_xd.bb_w, g_xd.bb_h, 0x1Eu));
            xbp_push_init();
        }
        xbp_d3d_state_init();
    }
    port_log("d3d: device %08x, back buffer %ux%u (%08x), depth %08x\n", g_xd.device, g_xd.bb_w, g_xd.bb_h, g_xd.backbuffer,
             g_xd.depth);
    if (!xbp_gpu_init(g_xd.bb_w, g_xd.bb_h)) port_log("d3d: the Direct3D 11 pipeline did not start: nothing is drawn\n");
    wr32(D3A(5), g_xd.device);
    *r = 0;
    return 1;
}

static u32 addref(u32 res)
{
    if (res) wr32(res, (rd32(res) & 0xFFFF0000u) | ((rd32(res) + 1u) & 0xFFFFu));
    return res;
}

static int h_backbuffer2(XbCpu *c, u32 *r) { (void)c; *r = addref(g_xd.backbuffer); return 1; }
static int surface_out(u32 out, u32 res, u32 *r)
{
    if (!out || !res) return *r = 0x8876086Cu, 1;
    wr32(out, addref(res));
    return *r = 0, 1;
}

/* D3DDevice_GetBackBuffer(Index, Type, ppSurface) */
static int h_backbuffer(XbCpu *c, u32 *r)
{
    u32 index = D3A(0);
    if (index != 0u && index != 0xFFFFFFFFu) return *r = 0x8876086Cu, 1;
    return surface_out(D3A(2), g_xd.backbuffer, r);
}

static int h_copy_rects(XbCpu *c, u32 *r)
{
    *r = xbp_gpu_copy_rects(D3A(0), D3A(1), D3A(2), D3A(3), D3A(4)) ? 0 : 0x8876086Cu;
    return 1;
}
static int h_rendertarget2(XbCpu *c, u32 *r) { (void)c; *r = addref(g_xd.rt); return 1; }
static int h_depth2(XbCpu *c, u32 *r) { (void)c; *r = addref(g_xd.zs); return 1; }
static int h_rendertarget(XbCpu *c, u32 *r) { return surface_out(D3A(0), g_xd.rt, r); }
static int h_depth(XbCpu *c, u32 *r) { return surface_out(D3A(0), g_xd.zs, r); }
static int h_persisted2(XbCpu *c, u32 *r) { (void)c; *r = 0; return 1; }
static int h_direct3d(XbCpu *c, u32 *r) { h_create8(c, r); wr32(D3A(0), g_xd.d3d); *r = 0; return 1; }

/* D3DDevice_GetDisplayMode(pMode): Width Height RefreshRate Flags Format */
static int h_display_mode(XbCpu *c, u32 *r)
{
    u32 p = D3A(0);
    wr32(p, g_xd.bb_w ? g_xd.bb_w : 640u), wr32(p + 4u, g_xd.bb_h ? g_xd.bb_h : 480u), wr32(p + 8u, 60u);
    wr32(p + 12u, 0), wr32(p + 16u, 0x07u);
    *r = 0;
    return 1;
}

/* D3DDevice_Clear(Count, pRects, Flags, Color, Z, Stencil) */
static int h_clear(XbCpu *c, u32 *r)
{
    u32 zb = D3A(4);
    f32x z;
    memcpy(&z, &zb, 4);
    g_xd.clears++;
    xbp_gpu_clear(D3A(2), D3A(3), z, D3A(5));
    *r = 0;
    return 1;
}

const u32 *xbp_ps_definition(u32 handle)
{
    const u8 *obj = handle ? xbp_ram(handle, 12u) : NULL;
    if (!obj || rd32(handle + XBP_PS_DEF_PTR) != handle + 12u) return NULL;
    return (const u32 *)xbp_ram(handle + 12u, XBP_PS_DEF_WORDS * sizeof(u32));
}

int xbp_ps_premultiplied(u32 handle)
{
    const u32 *def = xbp_ps_definition(handle);
    if (!def) return 0;
    /* Two combiners: r0 = diffuse * t0, then r0.rgb *= r0.a and r0.a *= t1.a.
     * T0 samples a 2D texture and T1 passes its interpolated coordinates through. */
    return def[53] % 256u == 2u && def[54] == 0x81u && !def[8] && !def[9] &&
           def[34] == 0xC4C80000u && def[35] == 0xCCDC0000u &&
           def[0] == 0xD4D81010u && def[1] == 0xDCD91010u &&
           def[26] == 0xC0u && def[27] == 0xC0u && def[45] == 0xC0u && def[46] == 0xC0u;
}

u32 xbp_ps_composite_stage(u32 handle)
{
    const u32 *def = xbp_ps_definition(handle);
    /* Depth-of-field uses the full-resolution scene on T1 or T2. Use that
     * input while depth sampling and the blur combiner are unavailable. */
    if (!def || def[53] != 0x00011108u || def[41] != 0xCCC120C2u || def[8] || def[9]) return 0;
    if (def[54] == 0x421u && def[34] == 0xDA20D140u && def[40] == 0x0DC8C92Du) return 1;
    if (def[54] == 0x98C1u && def[34] == 0xDB20D140u && def[40] == 0x0DC9CA2Du) return 2;
    return 0;
}

static int h_create_ps(XbCpu *c, u32 *r)
{
    const u8 *def = xbp_ram(D3A(0), XBP_PS_DEF_WORDS * sizeof(u32));
    u32 obj;
    if (!def || !xbp_ram(D3A(1), 4u)) return *r = 0x8876086Cu, 1; /* D3DERR_INVALIDCALL */
    obj = xbp_d3d_object(12u + XBP_PS_DEF_WORDS * sizeof(u32));
    wr32(obj, 1u);
    wr32(obj + 4u, 1u);
    wr32(obj + XBP_PS_DEF_PTR, obj + 12u);
    memcpy(xbp_ram(obj + 12u, XBP_PS_DEF_WORDS * sizeof(u32)), def, XBP_PS_DEF_WORDS * sizeof(u32));
    wr32(D3A(1), obj);
    return *r = 0, 1;
}

static int h_ps_constants(XbCpu *c, u32 *r)
{
    static const u32 shifts[] = {16, 8, 0, 24};
    u32 first = D3A(0), count = D3A(2);
    const u8 *p = first < 8u && count <= 8u - first ? xbp_ram(D3A(1), count * 16u) : NULL;
    if (!p) return *r = 0x8876086Cu, 1;
    for (u32 i = 0; i < count; i++) {
        u32 rgba = 0;
        for (u32 k = 0; k < 4u; k++) {
            f32x v;
            memcpy(&v, p + i * 16u + k * 4u, 4u);
            rgba |= (v >= 1.0f ? 255u : v > 0.0f ? (u32)(v * 255.0f + 0.5f) : 0u) << shifts[k];
        }
        g_xd.ps_const[first + i] = rgba;
        XBP_MARK(g_xd.ps_const[first + i]);
        g_xd.ps_written |= 1u << (first + i);
    }
    XBP_MARK(g_xd.ps_written);
    return *r = 0, 1;
}

static int h_set_ps(XbCpu *c, u32 *r)
{
    u32 handle = D3A(0);
    if (handle && !xbp_ps_definition(handle)) return *r = 0x8876086Cu, 1;
    g_xd.pshader = handle;
    XBP_MARK(g_xd.pshader);
    return *r = 0, 1;
}

/* D3D_AllocContiguousMemory(Size, Alignment): contiguous memory, seen at 0x80000000 + physical */
static int h_alloc_contig(XbCpu *c, u32 *r)
{
    u32 align = D3A(1) < 0x1000u ? 0x1000u : D3A(1), p = xbp_alloc(D3A(0) ? D3A(0) : 1u, align, 0, XBP_KRES, 0);
    *r = p == 0xFFFFFFFFu ? 0 : (XBP_KSEG | p);
    return 1;
}

static const D3dEnt DEVICE[] = {
    {"Direct3DCreate8", h_create8}, {"Direct3D_CreateDevice", h_create_device}, {"D3DDevice_GetBackBuffer2", h_backbuffer2},
    {"D3DDevice_GetBackBuffer", h_backbuffer}, {"D3DDevice_CopyRects", h_copy_rects},
    {"D3DDevice_GetRenderTarget2", h_rendertarget2}, {"D3DDevice_GetDepthStencilSurface2", h_depth2},
    {"D3DDevice_GetRenderTarget", h_rendertarget}, {"D3DDevice_GetDepthStencilSurface", h_depth},
    {"D3DDevice_GetPersistedSurface2", h_persisted2}, {"D3DDevice_GetDirect3D", h_direct3d},
    {"D3DDevice_GetDisplayMode", h_display_mode}, {"D3DDevice_Clear", h_clear},
    {"D3DDevice_CreatePixelShader", h_create_ps}, {"D3DDevice_SetPixelShaderConstant", h_ps_constants}, {"D3DDevice_SetPixelShader", h_set_ps},
    {"D3D_AllocContiguousMemory", h_alloc_contig}, {NULL, NULL}};

typedef int (*D3dTable)(const char *name, XbCpu *c, u32 *ret);

static int device_call(const char *name, XbCpu *c, u32 *ret)
{
    for (const D3dEnt *e = DEVICE; e->name; e++)
        if (!strcmp(e->name, name)) return e->h(c, ret);
    return -1;
}

static const D3dTable k_tables[] = {device_call, xbp_d3d_res_call, xbp_d3d_state_call, xbp_push_call, xbp_query_call,
                                      xbp_block_call};
#define D3D_TABLES ((u32)(sizeof k_tables / sizeof k_tables[0]))
#define D3D_UNKNOWN (D3D_TABLES + 1u)

/* A D3D8 function by name, as the replay calls it. Frame capture and the GPU pack see it. */
int xbp_d3d_call(const char *name, XbCpu *c, u32 *ret)
{
    xbp_block_sync_recording();
    xbp_push_flush();
    if (g_xbp_pack_on) xbp_pack_call(name, c);
    for (u32 k = 0; k < D3D_TABLES; k++) {
        int done = k_tables[k](name, c, ret);
        if (done >= 0) {
            if (g_fcap_on) xbp_fcap_call(name, 1);
            return done > 0;
        }
    }
    if (g_fcap_on) xbp_fcap_call(name, 0);
    return 0;
}

/* Each cut function's table, found at its first call, or D3D_UNKNOWN. */
static u8 *s_which;

int xbp_d3d_role(const XbpFn *f, XbCpu *c, u32 *ret)
{
    u32 i = (u32)(f - xbp_fn_table);
    int done;
    if (!f->name) return 0;
    if (!s_which && !(s_which = (u8 *)calloc(xbp_fn_count, 1))) xbp_stop("memory", "the D3D dispatch", 0);
    xbp_block_sync_recording();
    xbp_push_flush();
    if (g_xbp_pack_on) xbp_pack_call(f->name, c);
    if (s_which[i] == D3D_UNKNOWN) {
        if (g_fcap_on) xbp_fcap_call(f->name, 0);
        return 0;
    }
    if (s_which[i]) {
        done = k_tables[s_which[i] - 1](f->name, c, ret) > 0;
        if (g_fcap_on) xbp_fcap_call(f->name, 1);
        return done;
    }
    for (u32 k = 0; k < D3D_TABLES; k++) {
        if ((done = k_tables[k](f->name, c, ret)) >= 0) {
            s_which[i] = (u8)(k + 1);
            if (g_fcap_on) xbp_fcap_call(f->name, 1);
            return done > 0;
        }
    }
    s_which[i] = D3D_UNKNOWN;
    if (s_unknown_first++ < 64) port_log("d3d: %s answered 0 (not modelled)\n", f->name);
    if (g_fcap_on) xbp_fcap_call(f->name, 0);
    return 0;
}

void xbp_d3d_report(void)
{
    port_log("d3d: %u frames, %u draws, %u clears; not drawn: %u under a vertex shader program, %u to another target, "
             "%u in a texture format not decoded; %u functions not modelled\n", g_xd.frames, g_xd.draws, g_xd.clears,
             g_xd.skipped_vs, g_xd.skipped_rt, g_xd.skipped_fmt, s_unknown_first);
    xbp_push_report();
}
