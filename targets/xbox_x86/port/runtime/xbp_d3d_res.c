/* D3D8's resources (xbp_d3d.h): textures and surfaces made, locked and described, references counted, types told. A
 * resource is the title's struct in guest memory and its pixels are contiguous memory at the physical address in its
 * Data word, as on the console, so a texture the title builds itself is read the same way as one made here.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_d3d.c (the 360's texture headers, another layout). */
#include <windows.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"

#define COMMON_CREATED 0x01000000u
#define SURF_CACHE 1024u
static u32 s_sl_tex[SURF_CACHE], s_sl_surf[SURF_CACHE];
static u32 s_backing[XBP_RAM_SIZE >> 12];

/* Bits per pixel and kind of each format code: 0 not a texture format here; swz 1 swizzled, 0 linear; dxt 1/3/5 */
typedef struct FmtInfo {
    u8 bpp, swz, dxt;
} FmtInfo;

static FmtInfo fmt_info(u32 code)
{
    FmtInfo f = {0, 0, 0};
    switch (code) {
    case 0x00: case 0x01: case 0x0B: case 0x19: f.bpp = 8, f.swz = 1; break;        /* L8 AL8 P8 A8 */
    case 0x02: case 0x03: case 0x04: case 0x05: case 0x1A: case 0x27: case 0x28: case 0x29: case 0x2C: case 0x2D:
    case 0x32: case 0x38: case 0x39: f.bpp = 16, f.swz = 1; break;
    case 0x06: case 0x07: case 0x2A: case 0x2B: case 0x33: case 0x3A: case 0x3B: case 0x3C: f.bpp = 32, f.swz = 1; break;
    case 0x0C: f.bpp = 4, f.dxt = 1; break;
    case 0x0E: f.bpp = 8, f.dxt = 3; break;
    case 0x0F: f.bpp = 8, f.dxt = 5; break;
    case 0x13: case 0x1B: case 0x1F: f.bpp = 8; break;                               /* LIN_L8 LIN_AL8 LIN_A8 */
    case 0x10: case 0x11: case 0x16: case 0x17: case 0x1C: case 0x1D: case 0x20: case 0x24: case 0x25: case 0x30:
    case 0x31: case 0x35: case 0x37: case 0x3D: case 0x3E: f.bpp = 16; break;
    case 0x12: case 0x1E: case 0x2E: case 0x2F: case 0x36: case 0x3F: case 0x40: case 0x41: f.bpp = 32; break;
    default: break;
    }
    return f;
}

u32 xbp_res_type(u32 res) { return res ? (rd32(res) >> 16) & 7u : 0xFFu; }

static u32 log2u(u32 v)
{
    u32 n = 0;
    while ((1u << n) < v && n < 15u) n++;
    return n;
}

int xbp_tex_info(u32 res, XbpTexInfo *t)
{
    u32 fmt, size;
    FmtInfo fi;
    memset(t, 0, sizeof *t);
    if (!res || (xbp_res_type(res) != XR_TEX && xbp_res_type(res) != XR_SURF)) return 0;
    t->data = rd32(res + 4u) & XBP_RAM_MASK, fmt = rd32(res + 12u), size = rd32(res + 16u);
    t->fmt = (fmt >> 8) & 0xFFu, t->levels = (fmt >> 16) & 0xFu, t->cube = (fmt >> 2) & 1u;
    fi = fmt_info(t->fmt);
    t->bpp = fi.bpp, t->swizzled = fi.swz, t->dxt = fi.dxt;
    if (size) {
        t->w = (size & 0xFFFu) + 1u, t->h = ((size >> 12) & 0xFFFu) + 1u, t->pitch = ((size >> 24) + 1u) * 64u;
    } else {
        t->w = 1u << ((fmt >> 20) & 0xFu), t->h = 1u << ((fmt >> 24) & 0xFu);
        t->pitch = t->dxt ? ((t->w + 3u) / 4u) * (t->dxt == 1 ? 8u : 16u) : t->w * t->bpp / 8u;
    }
    if (!t->levels) t->levels = 1;
    return t->bpp != 0;
}

/* Bytes of level L and the offset of level L from level 0, for a swizzled or block texture */
static u32 level_bytes(const XbpTexInfo *t, u32 l)
{
    u32 w = t->w >> l, h = t->h >> l;
    if (!w) w = 1;
    if (!h) h = 1;
    if (t->dxt) return ((w + 3u) / 4u) * ((h + 3u) / 4u) * (t->dxt == 1 ? 8u : 16u);
    return w * h * t->bpp / 8u;
}

static u32 level_offset(const XbpTexInfo *t, u32 l)
{
    u32 off = 0;
    for (u32 i = 0; i < l && i < t->levels; i++) off += level_bytes(t, i);
    return off;
}

static u32 level_pitch(const XbpTexInfo *t, u32 l)
{
    u32 w = t->w >> l;
    if (!t->swizzled && !t->dxt) return t->pitch;
    if (!w) w = 1;
    return t->dxt ? ((w + 3u) / 4u) * (t->dxt == 1 ? 8u : 16u) : w * t->bpp / 8u;
}

static u32 contig(u32 bytes)
{
    u32 p = xbp_alloc(bytes ? bytes : 1u, 0x1000u, 0, XBP_KRES, 0);
    if (p == 0xFFFFFFFFu) {
        port_log("d3d: no contiguous memory for %u bytes\n", bytes);
        return 0;
    }
    memset(xbp_ram(XBP_KSEG | p, bytes ? bytes : 1u), 0, bytes ? bytes : 1u);
    return p;
}

static u32 alloc_backing(u32 res, u32 bytes)
{
    u32 data = contig(bytes);
    if (data) s_backing[data >> 12] = res;
    wr32(res + 4u, data);
    return data;
}

/* Device colour and depth surfaces render into host targets. Give them guest
 * storage on the first CPU lock, as for any CPU-accessible surface. */
u32 xbp_surface_new(u32 w, u32 h, u32 fmt)
{
    u32 s = xbp_d3d_object(0x20u), pitch = (w * 4u + 63u) & ~63u;
    wr32(s, COMMON_CREATED | ((u32)XR_SURF << 16) | 1u), wr32(s + 4u, 0), wr32(s + 8u, 0);
    wr32(s + 12u, 1u | (2u << 4) | (fmt << 8) | (1u << 16));
    wr32(s + 16u, (w - 1u) | ((h - 1u) << 12) | ((pitch / 64u - 1u) << 24)), wr32(s + 20u, 0);
    return s;
}

/* D3DDevice_CreateTexture2(Width, Height, Depth, Levels, Usage, Format, D3DRESOURCETYPE): the texture */
static u32 create_texture(u32 w, u32 h, u32 levels, u32 format, u32 rtype)
{
    FmtInfo fi = fmt_info(format & 0xFFu);
    XbpTexInfo t;
    u32 tex = xbp_d3d_object(0x14u), lw, lh, word, size = 0, bytes = 0, faces = rtype == 5u ? 6u : 1u;
    if (!w) w = 1;
    if (!h) h = 1;
    if (w > 4096u || h > 4096u) return 0;
    if (!fi.bpp) port_log("d3d: a texture in format %02x, not known here\n", format);
    if (fi.swz || fi.dxt || !fi.bpp) {
        lw = log2u(w), lh = log2u(h);
        if (!levels) levels = (lw > lh ? lw : lh) + 1u;
        if (levels > 15u) levels = 15u;
        word = 1u | (faces == 6u ? 4u : 0) | (2u << 4) | ((format & 0xFFu) << 8) | (levels << 16) | (lw << 20) | (lh << 24);
    } else {
        u32 pitch = (w * fi.bpp / 8u + 63u) & ~63u;
        levels = 1, word = 1u | (2u << 4) | ((format & 0xFFu) << 8) | (1u << 16);
        size = (w - 1u) | ((h - 1u) << 12) | ((pitch / 64u - 1u) << 24);
    }
    wr32(tex, COMMON_CREATED | ((u32)XR_TEX << 16) | 1u), wr32(tex + 8u, 0), wr32(tex + 12u, word), wr32(tex + 16u, size);
    wr32(tex + 4u, 0);
    if (xbp_tex_info(tex, &t)) {
        bytes = size ? t.pitch * t.h : level_offset(&t, t.levels);
        bytes = ((bytes + 127u) & ~127u) * faces;
    } else {
        bytes = w * h * 4u;
    }
    return bytes <= XBP_RAM_SIZE && alloc_backing(tex, bytes) ? tex : 0;
}

static int h_create_texture2(XbCpu *c, u32 *r) { *r = create_texture(D3A(0), D3A(1), D3A(3), D3A(5), D3A(6)); return 1; }

/* D3DDevice_CreateTexture(Width, Height, Levels, Usage, Format, Pool, ppTexture) */
static int h_create_texture(XbCpu *c, u32 *r)
{
    u32 out = D3A(6), tex;
    if (!out) return *r = 0x8876086Cu, 1;
    tex = create_texture(D3A(0), D3A(1), D3A(2), D3A(4), 3u);
    wr32(out, tex);
    *r = tex ? 0 : 0x8007000Eu;
    return 1;
}

/* Both SDK entry points share the surface for each texture level. */
static u32 surface_level(u32 tex, u32 l)
{
    u32 k = ((tex >> 4) * 31u + l) % SURF_CACHE, idle = SURF_CACHE, s, w, h;
    XbpTexInfo t;
    if (!tex || !xbp_tex_info(tex, &t) || !t.data || l >= t.levels) return 0;
    for (u32 i = 0; i < SURF_CACHE; i++, k = (k + 1u) % SURF_CACHE) {
        if (s_sl_tex[k] == tex && s_sl_surf[k] && rd32(s_sl_surf[k] + 20u) == tex && (rd32(s_sl_surf[k] + 12u) >> 28) == l) {
            s = s_sl_surf[k];
            if (!(rd32(s) & 0xFFFFu)) wr32(tex, rd32(tex) + 1u);
            wr32(s, rd32(s) + 1u);
            return s;
        }
        if (!s_sl_tex[k]) break;
        if (idle == SURF_CACHE && !(rd32(s_sl_surf[k]) & 0xFFFFu)) idle = k;
    }
    if (s_sl_tex[k]) {
        if (idle == SURF_CACHE) return 0;
        k = idle;
    }
    s = xbp_d3d_object(0x20u), w = t.w >> l, h = t.h >> l;
    if (!w) w = 1;
    if (!h) h = 1;
    wr32(s, COMMON_CREATED | ((u32)XR_SURF << 16) | 1u), wr32(s + 4u, t.data + level_offset(&t, l)), wr32(s + 8u, 0);
    wr32(s + 12u, (rd32(tex + 12u) & 0x0000FFFFu) | (1u << 16) | (log2u(w) << 20) | (log2u(h) << 24) | (l << 28));
    wr32(s + 16u, rd32(tex + 16u)), wr32(s + 20u, tex);
    s_sl_tex[k] = tex, s_sl_surf[k] = s;
    wr32(tex, rd32(tex) + 1u);
    return s;
}

static int h_surface_level2(XbCpu *c, u32 *r)
{
    *r = surface_level(D3A(0), D3A(1));
    return 1;
}

static int h_surface_level(XbCpu *c, u32 *r)
{
    u32 out = D3A(2), s;
    if (!out) return *r = 0x8876086Cu, 1;
    s = surface_level(D3A(0), D3A(1));
    wr32(out, s);
    *r = s ? 0 : 0x8876086Cu;
    return 1;
}

/* D3DTexture_LockRect(this, Level, pLockedRect {Pitch, pBits}, pRect, Flags) */
static int h_tex_lock(XbCpu *c, u32 *r)
{
    XbpTexInfo t;
    u32 l = D3A(1), pr = D3A(3), pitch, bits;
    if (!xbp_tex_info(D3A(0), &t) || !t.data || l >= t.levels) return *r = 0x8876086Cu, 1;
    pitch = level_pitch(&t, l), bits = XBP_KSEG | (t.data + level_offset(&t, l));
    if (pr && !t.swizzled && !t.dxt) bits += rd32(pr + 4u) * pitch + rd32(pr) * (t.bpp / 8u);
    wr32(D3A(2), pitch), wr32(D3A(2) + 4u, bits);
    *r = 0;
    return 1;
}

/* D3DSurface_LockRect(this, pLockedRect, pRect, Flags) */
static int h_surf_lock(XbCpu *c, u32 *r)
{
    XbpTexInfo t;
    u32 res = D3A(0), pr = D3A(2), bits;
    if (!xbp_tex_info(res, &t)) return *r = 0x8876086Cu, 1;
    if (!t.data && (res == g_xd.backbuffer || res == g_xd.depth)) {
        t.data = alloc_backing(res, t.pitch * t.h);
        if (!t.data) return *r = 0x8007000Eu, 1;
    }
    if (!t.data) return *r = 0x8876086Cu, 1;
    if (t.swizzled || t.dxt) t.pitch = level_pitch(&t, 0);
    bits = XBP_KSEG | t.data;
    if (pr && !t.swizzled && !t.dxt) bits += rd32(pr + 4u) * t.pitch + rd32(pr) * (t.bpp / 8u);
    wr32(D3A(1), t.pitch), wr32(D3A(1) + 4u, bits);
    *r = 0;
    return 1;
}

/* D3DSURFACE_DESC: Format, Type, Usage, Size, MultiSampleType, Width, Height */
static void desc(u32 p, const XbpTexInfo *t, u32 l, u32 type)
{
    u32 w = t->w >> l, h = t->h >> l;
    if (!w) w = 1;
    if (!h) h = 1;
    wr32(p, t->fmt), wr32(p + 4u, type), wr32(p + 8u, 0), wr32(p + 12u, l ? level_bytes(t, l) : t->pitch * t->h);
    wr32(p + 16u, 0x0011u), wr32(p + 20u, w), wr32(p + 24u, h);
}

static int h_level_desc(XbCpu *c, u32 *r)
{
    XbpTexInfo t;
    xbp_tex_info(D3A(0), &t);
    desc(D3A(2), &t, D3A(1), 1u);
    *r = 0;
    return 1;
}

static int h_surf_desc(XbCpu *c, u32 *r)
{
    XbpTexInfo t;
    xbp_tex_info(D3A(0), &t);
    desc(D3A(1), &t, 0, 1u);
    *r = 0;
    return 1;
}

static int h_level_count(XbCpu *c, u32 *r) { *r = (rd32(D3A(0) + 12u) >> 16) & 0xFu; return 1; }

static int h_addref(XbCpu *c, u32 *r)
{
    u32 res = D3A(0), v = rd32(res);
    wr32(res, (v & 0xFFFF0000u) | ((v + 1u) & 0xFFFFu));
    *r = (v + 1u) & 0xFFFFu;
    return 1;
}

static u32 release_ref(u32 res)
{
    u32 v = rd32(res), n = v & 0xFFFFu, data;
    if (!n) return 0;
    n--;
    wr32(res, (v & 0xFFFF0000u) | n);
    if (n) return n;
    data = rd32(res + 4u) & XBP_RAM_MASK;
    if (data && s_backing[data >> 12] == res) {
        s_backing[data >> 12] = 0;
        wr32(res + 4u, 0);
        xbp_free(data);
    }
    if (xbp_res_type(res) == XR_SURF) {
        for (u32 i = 0; i < SURF_CACHE; i++) {
            if (s_sl_surf[i] != res) continue;
            release_ref(s_sl_tex[i]);
            break;
        }
    }
    return 0;
}

static int h_release(XbCpu *c, u32 *r)
{
    *r = release_ref(D3A(0));
    return 1;
}

/* Packed resources store an offset from the file's data block until registered. */
static int h_register(XbCpu *c, u32 *r)
{
    u32 res = D3A(0), data = rd32(res + 4u) + D3A(1);
    if (xbp_res_type(res) != XR_PUSH) data &= 0x0FFFFFFFu;
    wr32(res + 4u, data);
    *r = data;
    return 1;
}

/* D3DRESOURCETYPE: SURFACE 1, VOLUME 2, TEXTURE 3, VOLUMETEXTURE 4, CUBETEXTURE 5, VERTEXBUFFER 6, INDEXBUFFER 7,
 * PUSHBUFFER 8, PALETTE 9 */
static int h_get_type(XbCpu *c, u32 *r)
{
    static const u32 by_common[8] = {6u, 7u, 8u, 9u, 3u, 1u, 10u, 0};
    u32 res = D3A(0), t = xbp_res_type(res);
    *r = by_common[t & 7u];
    if (t == XR_TEX) {
        u32 fmt = rd32(res + 12u);
        if ((fmt >> 2) & 1u) *r = 5u;
        else if (((fmt >> 4) & 0xFu) == 3u) *r = 4u;
    }
    return 1;
}

typedef struct ResEnt {
    const char *name;
    int (*h)(XbCpu *c, u32 *r);
} ResEnt;

/* LTCG buffer lock returns the resource's backing address directly in EAX.
 * EDI holds the buffer header; the flags only affect hardware synchronization. */
static int h_lock_buffer(XbCpu *c, u32 *r)
{
    u32 data = rd32(c->edi + 4u);
    *r = data ? data | XBP_KSEG : 0;
    return 1;
}

/* D3DDevice_CreateVertexBuffer(Length, Usage, FVF, Pool, ppVertexBuffer) */
static int h_create_vertex_buffer(XbCpu *c, u32 *r)
{
    u32 out = D3A(4), buffer;
    if (!out) return *r = 0x8876086Cu, 1;
    buffer = xbp_d3d_object(12u);
    wr32(out, 0);
    if (D3A(0) > XBP_RAM_SIZE || !alloc_backing(buffer, D3A(0))) return *r = 0x8007000Eu, 1;
    wr32(buffer, COMMON_CREATED | ((u32)XR_VB << 16) | 1u);
    wr32(out, buffer);
    *r = 0;
    return 1;
}

/* D3DDevice_CreateIndexBuffer2(Length) returns the resource directly. */
static int h_create_index_buffer2(XbCpu *c, u32 *r)
{
    u32 length = D3A(0), buffer;
    *r = 0;
    if (length > XBP_RAM_SIZE) return 1;
    buffer = xbp_d3d_object(12u);
    if (alloc_backing(buffer, length)) {
        wr32(buffer, COMMON_CREATED | ((u32)XR_IB << 16) | 1u);
        *r = buffer;
    }
    return 1;
}

/* D3DVertexBuffer_Lock(this, Offset, Size, ppData, Flags) */
static int h_lock_vertex_buffer(XbCpu *c, u32 *r)
{
    u32 res = D3A(0), offset = D3A(1), out = D3A(3), data;
    if (!res || !out || xbp_res_type(res) != XR_VB) return *r = 0x8876086Cu, 1;
    data = rd32(res + 4u) & XBP_RAM_MASK;
    if (!data || offset >= XBP_RAM_SIZE - data) return *r = 0x8876086Cu, 1;
    xbp_push_flush();
    wr32(out, XBP_KSEG | (data + offset));
    *r = 0;
    return 1;
}

static const ResEnt RES[] = {
    {"D3DDevice_CreateTexture2", h_create_texture2}, {"D3DDevice_CreateTexture", h_create_texture},
    {"D3DTexture_GetSurfaceLevel", h_surface_level}, {"D3DTexture_GetSurfaceLevel2", h_surface_level2},
    {"D3DTexture_LockRect", h_tex_lock}, {"D3DSurface_LockRect", h_surf_lock},
    {"D3DTexture_GetLevelDesc", h_level_desc}, {"D3DSurface_GetDesc", h_surf_desc}, {"D3DBaseTexture_GetLevelCount", h_level_count},
    {"D3DResource_AddRef", h_addref}, {"D3DResource_Release", h_release}, {"D3DResource_GetType", h_get_type},
    {"D3DResource_Register", h_register},
    {"D3DDevice_CreateVertexBuffer", h_create_vertex_buffer}, {"D3DVertexBuffer_Lock", h_lock_vertex_buffer},
    {"D3DDevice_CreateIndexBuffer2", h_create_index_buffer2},
    {"D3D::LockBuffer", h_lock_buffer}, {NULL, NULL}};

int xbp_d3d_res_call(const char *name, XbCpu *c, u32 *ret)
{
    for (const ResEnt *e = RES; e->name; e++)
        if (!strcmp(e->name, name)) return e->h(c, ret);
    return -1;
}
