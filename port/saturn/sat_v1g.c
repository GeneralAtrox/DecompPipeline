/* VDP1 on the GPU (--vdp1 gpu; soft unless chosen), at the window's resolution (--vdp1-scale 1|2|4|screen, the menu's
 * Display > VDP1 resolution; Screen: the 4:3 screen's size in the window). The list is walked on the CPU as before
 * (sat_vdp1_list.c, ground shadows included); each command becomes one record with the clip and local-coordinate state
 * at that point, and the records are drawn by sat_gpu_hlsl.c's ps_v1 into an R16_UINT target per guest framebuffer,
 * holding the chip's own words. The shader inverts the chip's walk (lines between two edge walkers, the "no holes"
 * pixel, the polygon Bresenham), so at scale 1 the target holds what sat_vdp1.c writes; at scale N the corners are
 * mapped to target dots (a corner below the quad's centre to the first dot of its Saturn dot, above it to the last), so a
 * sprite covers the target dots of the Saturn dots it covers and the same walk runs on finer lines. Lines and polylines
 * stay one Saturn dot thick. Shadow and half-transparent read a copy of their box; the others are drawn in runs.
 *  Back to the CPU's VDP1: for the run when the game reads or writes a VDP1 framebuffer (sat_vdp.c; logged), for a
 *  list when the screen is high resolution or VDP1 is in an 8-bit or rotation mode. VDP2 then shows the CPU's.
 *  Design: C:\Projects\SegaSaturn\Robopit\.work\gpu\DESIGN.md.
 *
 * The commands become records in sat_v1g_rec.c; this file holds the targets, the draws and the switches.
 *
 * Nearest existing: sat_vdp1.c (the software VDP1: the same commands drawn on the CPU at the Saturn's resolution);
 * pvr/ draws the Dreamcast's lists on D3D11, another chip. */
#include <stdlib.h>
#include <string.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_gpu.h"
#include "work_count.h"

enum { MAXREC = 32768 };
typedef struct { int kmap[4], kmisc[4]; float krt[4]; int kfill[4]; } Konst;

int sat_v1g_listing;
SatGpuMap sat_gpu_map;
static int g_want, g_choice = -1, g_fine = 1, g_plant, g_fail, g_ready, g_check; /* --vdp1 check: both drawn, compared, the CPU's shown */
static u32 g_lists, g_fail_vb, g_bad;
u32 sat_v1g_cmds, sat_v1g_big;
static SatV1gRec *g_rec;
static int g_nrec, g_cur;
static struct { ID3D11Texture2D *tex; ID3D11RenderTargetView *rtv; ID3D11ShaderResourceView *srv; int valid, stale, ahead; u32 vb; } g_rt[3]; /* [2]: a save; stale/ahead: the CPU/GPU drew last */
static ID3D11Texture2D *g_stage;
static int g_saved_valid;
static ID3D11Texture2D *g_copy;
static ID3D11ShaderResourceView *g_copy_srv, *g_vram_srv, *g_rec_srv;
static ID3D11Buffer *g_vram, *g_recb, *g_kb;
static ID3D11VertexShader *g_vs, *g_vsf;
static ID3D11PixelShader *g_ps, *g_psf;
static ID3D11RasterizerState *g_rs;

int sat_v1g_option(const char *a, const char *v)
{
    if (!v) return 0;
    if (!strcmp(a, "--vdp1")) {
        g_want = !strcmp(v, "gpu") || !strcmp(v, "check"), g_check = !strcmp(v, "check"), g_choice = g_check ? 0 : g_choice;
        if (g_want) sat_gpu_warm();
    }
    else if (!strcmp(a, "--vdp1-scale")) g_choice = !strcmp(v, "screen") ? 3 : atoi(v) >= 4 ? 2 : atoi(v) >= 2 ? 1 : 0;
    else if (!strcmp(a, "--vdp1-mesh")) g_fine = strcmp(v, "original") != 0;
    else if (!strcmp(a, "--vdp1-plant")) g_plant = atoi(v);
    else return sat_v2p_option(a, v); /* --vdp2, --vdp2-plant */
    return 2;
}

int sat_v1g_wanted(void) { return g_want; }
int sat_v1g_on(void) { return g_want && !g_fail && g_ready >= 0 && g_gfx.dev; }
int sat_v1g_scale_get(void) { return g_choice < 0 ? 3 : g_choice; }
void sat_v1g_scale_set(int choice) { g_choice = choice; } /* the next list's targets are made at it */
int sat_v1g_mesh_fine(void) { return g_fine; }
int sat_v1g_plant(void) { return g_plant; }

/* target i into the CPU's framebuffer when the GPU drew lists the CPU did not (ahead), at a 1:1 map (no wide view): before the
 * targets are made again, a list goes to the CPU or the game touches its framebuffer. Other scales: left as is. Under gfx_lock. */
static void sync_cpu(int i)
{
    const SatGpuMap *m = &sat_gpu_map;
    D3D11_TEXTURE2D_DESC t;
    D3D11_MAPPED_SUBRESOURCE s;
    ID3D11Texture2D *st = NULL;
    if (!g_rt[i].ahead || !g_rt[i].tex || m->ox || m->nx != m->dx || m->ny != m->dy) return;
    g_rt[i].ahead = 0;
    ID3D11Texture2D_GetDesc(g_rt[i].tex, &t);
    t.BindFlags = 0, t.Usage = D3D11_USAGE_STAGING, t.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &st))) return;
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)st, (ID3D11Resource *)g_rt[i].tex);
    if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &s))) {
        for (u32 y = 0; y < m->vh && y < 256u; y++)
            for (u32 x = 0; x < m->vw && x < 512u; x++) {
                u16 c = ((const u16 *)((const u8 *)s.pData + y * s.RowPitch))[x];
                sat_v1_fb[i][(y * 512u + x) * 2u] = (u8)(c >> 8), sat_v1_fb[i][(y * 512u + x) * 2u + 1u] = (u8)c;
            }
        ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)st, 0);
    }
    ID3D11Texture2D_Release(st);
}

void sat_v1g_fb_touched(int write)
{
    if (!g_want || g_fail || !g_lists) return;
    g_fail = 1, g_fail_vb = sat_vblank_count();
    gfx_lock(), sync_cpu(0), sync_cpu(1), gfx_unlock(); /* the game sees the GPU's dots (1:1) */
    port_log("vdp1: the game %s its framebuffer: drawn on the CPU from vertical blank %u\n", write ? "writes" : "reads", g_fail_vb);
}

static int make(void)
{
    D3D11_BUFFER_DESC b;
    D3D11_SHADER_RESOURCE_VIEW_DESC v;
    D3D11_RASTERIZER_DESC r;
    ID3D11Device *d = g_gfx.dev;
    if (g_ready) return g_ready > 0;
    if (sat_gpu_pending()) return 0; /* the shaders are still compiling: this list on the CPU */
    g_ready = -1;
    g_rec = (SatV1gRec *)malloc(sizeof(SatV1gRec) * MAXREC);
    if (!d || !g_rec || !(g_vs = sat_gpu_vs("vs_v1")) || !(g_ps = sat_gpu_ps("ps_v1")) || !(g_vsf = sat_gpu_vs("vs_fill")) || !(g_psf = sat_gpu_ps("ps_fill"))) return 0;
    memset(&b, 0, sizeof b), memset(&v, 0, sizeof v);
    b.ByteWidth = sizeof sat_v1_vram, b.Usage = D3D11_USAGE_DEFAULT, b.BindFlags = D3D11_BIND_SHADER_RESOURCE, b.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_ALLOW_RAW_VIEWS;
    if (FAILED(ID3D11Device_CreateBuffer(d, &b, NULL, &g_vram))) return 0;
    v.Format = DXGI_FORMAT_R32_TYPELESS, v.ViewDimension = D3D11_SRV_DIMENSION_BUFFEREX, v.BufferEx.NumElements = sizeof sat_v1_vram / 4u, v.BufferEx.Flags = D3D11_BUFFEREX_SRV_FLAG_RAW;
    if (FAILED(ID3D11Device_CreateShaderResourceView(d, (ID3D11Resource *)g_vram, &v, &g_vram_srv))) return 0;
    b.ByteWidth = sizeof(SatV1gRec) * MAXREC, b.Usage = D3D11_USAGE_DYNAMIC, b.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
    b.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED, b.StructureByteStride = sizeof(SatV1gRec);
    if (FAILED(ID3D11Device_CreateBuffer(d, &b, NULL, &g_recb))) return 0;
    memset(&v, 0, sizeof v);
    v.Format = DXGI_FORMAT_UNKNOWN, v.ViewDimension = D3D11_SRV_DIMENSION_BUFFER, v.Buffer.NumElements = MAXREC;
    if (FAILED(ID3D11Device_CreateShaderResourceView(d, (ID3D11Resource *)g_recb, &v, &g_rec_srv))) return 0;
    memset(&b, 0, sizeof b);
    b.ByteWidth = sizeof(Konst), b.Usage = D3D11_USAGE_DEFAULT, b.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    if (FAILED(ID3D11Device_CreateBuffer(d, &b, NULL, &g_kb))) return 0;
    memset(&r, 0, sizeof r);
    r.FillMode = D3D11_FILL_SOLID, r.CullMode = D3D11_CULL_NONE, r.DepthClipEnable = TRUE;
    if (FAILED(ID3D11Device_CreateRasterizerState(d, &r, &g_rs))) return 0;
    g_ready = 1;
    port_log("vdp1 gpu: on (scale %s, mesh %s%s)\n", sat_v1g_scale_get() == 3 ? "screen" : sat_v1g_scale_get() == 2 ? "4" : sat_v1g_scale_get() ? "2" : "1",
             g_fine ? "fine" : "original", g_plant ? ", a planted fault" : "");
    return 1;
}

static void drop(void)
{
    for (int i = 0; i < 3; i++) {
        if (g_rt[i].srv) ID3D11ShaderResourceView_Release(g_rt[i].srv);
        if (g_rt[i].rtv) ID3D11RenderTargetView_Release(g_rt[i].rtv);
        if (g_rt[i].tex) ID3D11Texture2D_Release(g_rt[i].tex);
        memset(&g_rt[i], 0, sizeof g_rt[i]);
    }
    if (g_stage) ID3D11Texture2D_Release(g_stage);
    if (g_copy_srv) ID3D11ShaderResourceView_Release(g_copy_srv);
    if (g_copy) ID3D11Texture2D_Release(g_copy);
    g_copy_srv = NULL, g_copy = NULL, g_stage = NULL;
}

/* the targets for this mapping, made again (cleared) when it changes */
static int targets(u32 sw, u32 h, int ox)
{
    SatGpuMap m;
    D3D11_TEXTURE2D_DESC t;
    u32 r[4];
    int c = sat_v1g_scale_get();
    memset(&m, 0, sizeof m);
    if (c == 3 && g_gfx.frame_w && g_gfx.frame_h) {
        gfx_screen_rect(g_gfx.frame_w, g_gfx.frame_h, g_gfx.wide_k, g_gfx.tall_k, r);
        m.nx = (int)r[2], m.dx = (int)sw, m.ny = (int)r[3], m.dy = (int)h;
        if (m.nx < m.dx || m.ny < m.dy) m.nx = m.dx = m.ny = m.dy = 1; /* never under the Saturn's own size */
    } else {
        m.nx = m.ny = c == 3 ? 1 : 1 << c, m.dx = m.dy = 1;
    }
    m.ox = ox;
    m.vw = (u32)sat_gpu_fdiv((int)(sw + 2u * (u32)ox) * m.nx, m.dx), m.vh = (u32)sat_gpu_fdiv((int)h * m.ny, m.dy);
    if (m.vw > 16384u || m.vh > 16384u) return 0;
    if (g_rt[0].tex && !memcmp(&m, &sat_gpu_map, sizeof m)) return 1;
    sync_cpu(0), sync_cpu(1), drop(); /* the new targets start from the CPU's framebuffer */
    sat_gpu_map = m;
    memset(&t, 0, sizeof t);
    t.Width = m.vw, t.Height = m.vh, t.MipLevels = t.ArraySize = 1, t.Format = DXGI_FORMAT_R16_UINT, t.SampleDesc.Count = 1, t.Usage = D3D11_USAGE_DEFAULT;
    t.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    for (int i = 0; i < 3; i++) {
        static const FLOAT zero[4] = {0, 0, 0, 0};
        if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &g_rt[i].tex)) ||
            FAILED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)g_rt[i].tex, NULL, &g_rt[i].rtv)) ||
            FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)g_rt[i].tex, NULL, &g_rt[i].srv))) return drop(), 0;
        ID3D11DeviceContext_ClearRenderTargetView(g_gfx.ctx, g_rt[i].rtv, zero);
        g_rt[i].stale = 1; /* filled from the CPU's framebuffer before its first list */
    }
    t.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &g_copy)) ||
        FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)g_copy, NULL, &g_copy_srv))) return drop(), 0;
    t.BindFlags = 0, t.Usage = D3D11_USAGE_STAGING, t.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (g_check && FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &g_stage))) return drop(), 0;
    port_log("vdp1 gpu: targets %ux%u for %u dots at %d/%d x %d/%d (vertical blank %u)\n", m.vw, m.vh, sw + 2u * (u32)ox, m.nx, m.dx, m.ny, m.dy, sat_vblank_count());
    return 1;
}

static void konst(int base, int fill, const int *box)
{
    Konst k;
    memset(&k, 0, sizeof k);
    k.kmap[0] = sat_gpu_map.nx, k.kmap[1] = sat_gpu_map.dx, k.kmap[2] = sat_gpu_map.ny, k.kmap[3] = sat_gpu_map.dy;
    k.kmisc[0] = base, k.kmisc[1] = sat_gpu_map.ox, k.kmisc[2] = g_fine | (g_plant == 1 ? 2 : 0) | (g_plant == 2 ? 4 : 0), k.kmisc[3] = fill;
    k.krt[0] = (float)sat_gpu_map.vw, k.krt[1] = (float)sat_gpu_map.vh;
    if (box) memcpy(k.kfill, box, sizeof k.kfill);
    ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)g_kb, 0, NULL, &k, 0, 0);
}

static void bind(int i, int fill)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    D3D11_VIEWPORT vp = {0, 0, (FLOAT)sat_gpu_map.vw, (FLOAT)sat_gpu_map.vh, 0, 1};
    ID3D11ShaderResourceView *srv[3] = {g_vram_srv, g_rec_srv, g_copy_srv};
    ID3D11DeviceContext_OMSetRenderTargets(cx, 1, &g_rt[i].rtv, NULL);
    ID3D11DeviceContext_RSSetViewports(cx, 1, &vp);
    ID3D11DeviceContext_RSSetState(cx, g_rs);
    ID3D11DeviceContext_OMSetBlendState(cx, NULL, NULL, 0xffffffffu);
    ID3D11DeviceContext_IASetInputLayout(cx, NULL);
    ID3D11DeviceContext_IASetPrimitiveTopology(cx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_VSSetShader(cx, fill ? g_vsf : g_vs, NULL, 0);
    ID3D11DeviceContext_PSSetShader(cx, fill ? g_psf : g_ps, NULL, 0);
    ID3D11DeviceContext_VSSetConstantBuffers(cx, 0, 1, &g_kb);
    ID3D11DeviceContext_PSSetConstantBuffers(cx, 0, 1, &g_kb);
    ID3D11DeviceContext_VSSetShaderResources(cx, 1, 1, &srv[1]);
    ID3D11DeviceContext_PSSetShaderResources(cx, 0, 3, srv);
}

static void unbind(void)
{
    ID3D11ShaderResourceView *none[3] = {NULL, NULL, NULL};
    ID3D11DeviceContext_PSSetShaderResources(g_gfx.ctx, 0, 3, none);
    ID3D11DeviceContext_VSSetShaderResources(g_gfx.ctx, 1, 1, none);
    ID3D11DeviceContext_OMSetRenderTargets(g_gfx.ctx, 0, NULL, NULL);
    ID3D11DeviceContext_RSSetState(g_gfx.ctx, NULL);
}

static int imin(int a, int b) { return a < b ? a : b; }

/* target i from the CPU's framebuffer fb (512 dots a line, big-endian words), each target pixel from the dot it maps to:
 * what the lists drawn on the CPU since the GPU's last (or before the target was made) left there. In the wide view the dots
 * left and right of the Saturn's screen start as 0. */
static void upload(int i, const u8 *fb)
{
    const SatGpuMap *m = &sat_gpu_map;
    u16 *px = (u16 *)malloc((size_t)m->vw * m->vh * 2u);
    if (!px) return;
    for (u32 y = 0; y < m->vh; y++)
        for (u32 x = 0, sy = (u32)((int)y * m->dy / m->ny); x < m->vw; x++) {
            int sx = (int)x * m->dx / m->nx - m->ox;
            px[y * m->vw + x] = sy < 256u && sx >= 0 && sx < 512 ? (u16)(fb[(sy * 512u + (u32)sx) * 2u] << 8 | fb[(sy * 512u + (u32)sx) * 2u + 1u]) : 0;
        }
    ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)g_rt[i].tex, 0, NULL, px, m->vw * 2u, 0);
    free(px);
    g_rt[i].stale = 0;
}

static int reads(const SatV1gRec *r) { u32 cc = r->pmod & 7u; return cc == 1u || cc == 3u || cc == 7u; } /* shadow, half-transparent */

/* the records into target i: runs of those that do not read the framebuffer in one draw, each that does after a copy of its box */
static void flush(int i)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    D3D11_MAPPED_SUBRESOURCE m;
    int a = 0, b;
    if (!g_nrec) return;
    if (FAILED(ID3D11DeviceContext_Map(cx, (ID3D11Resource *)g_recb, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) return;
    memcpy(m.pData, g_rec, sizeof(SatV1gRec) * (size_t)g_nrec);
    ID3D11DeviceContext_Unmap(cx, (ID3D11Resource *)g_recb, 0);
    bind(i, 0);
    while (a < g_nrec) {
        if (reads(&g_rec[a])) {
            const int *x = g_rec[a].box;
            D3D11_BOX box = {(UINT)x[0], (UINT)x[1], 0, (UINT)x[2] + 1u, (UINT)x[3] + 1u, 1};
            ID3D11DeviceContext_CopySubresourceRegion(cx, (ID3D11Resource *)g_copy, 0, (UINT)x[0], (UINT)x[1], 0, (ID3D11Resource *)g_rt[i].tex, 0, &box);
            konst(a, 0, NULL);
            ID3D11DeviceContext_DrawInstanced(cx, 6, 1, 0, 0);
            a++;
            continue;
        }
        for (b = a; b < g_nrec && !reads(&g_rec[b]); b++) {}
        konst(a, 0, NULL);
        ID3D11DeviceContext_DrawInstanced(cx, 6, (UINT)(b - a), 0, 0);
        a = b;
    }
    unbind();
    g_nrec = 0;
}

SatV1gRec *sat_v1g_rec_add(void)
{
    if (g_nrec == MAXREC) flush(g_cur);
    return (SatV1gRec *)memset(&g_rec[g_nrec++], 0, sizeof(SatV1gRec));
}

void sat_v1g_rec_drop(void) { g_nrec--; }

/* the screen's width and height from VDP2's TVMD; 0 when this list stays on the CPU */
static int frame_ok(u32 *sw, u32 *h)
{
    u32 tvmd = ((u32)sat_v2_reg[0] << 8) | sat_v2_reg[1], hres = tvmd & 7u, vres = (tvmd >> 4) & 3u;
    u32 tvmr = ((u32)sat_v1_reg[0] << 8) | sat_v1_reg[1], fbcr = ((u32)sat_v1_reg[2] << 8) | sat_v1_reg[3];
    *sw = (hres & 2u ? 640u : 320u) + ((hres & 1u) ? (hres & 2u ? 64u : 32u) : 0u);
    *h = vres == 0 ? 224u : vres == 1 ? 240u : 256u;
    return *sw <= 352u && !(tvmr & 7u) && !(fbcr & 8u);
}

int sat_v1g_draw(u8 *fb, u8 *wfb)
{
    u32 sw, h;
    int i = fb == sat_v1_fb[0] ? 0 : 1, ok;
    if (!sat_v1g_on()) return g_rt[i].stale = 1, 0;
    if (sat_v2g_declines()) return gfx_lock(), sync_cpu(i), gfx_unlock(), g_rt[i].valid = 0, g_rt[i].stale = 1, 0; /* a feature the GPU's picture cannot carry yet (sat_v2g.c) */
    gfx_lock();
    ok = make() && frame_ok(&sw, &h) && targets(sw, h, wfb ? sat_wide_ox : 0);
    if (ok) {
        if (g_rt[i].stale) upload(i, fb);
        ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)g_vram, 0, NULL, sat_v1_vram, 0, 0);
        g_nrec = 0, g_cur = i;
        sat_v1g_listing = 1;
        (void)sat_v1_run(wfb ? wfb : fb);
        sat_v1g_listing = 0;
        flush(i);
        g_lists++, g_rt[i].ahead = !g_check;
    } else {
        sync_cpu(i);
    }
    g_rt[i].valid = ok, g_rt[i].vb = sat_vblank_count(), g_rt[i].stale |= !ok;
    gfx_unlock();
    return ok && !g_check; /* check: the CPU draws it too */
}

void sat_v1g_erase(const u8 *fb, u32 data, u32 x0, u32 y0, u32 x1, u32 y1)
{
    int i = fb == sat_v1_fb[0] ? 0 : fb == sat_v1_fb[1] ? 1 : -1, b[4];
    u32 ox = (u32)sat_gpu_map.ox, a = ox && !x0 ? 0 : x0 + ox, e = x1 + ox;
    if (i < 0 || !sat_v1g_on() || !g_rt[i].tex) return;
    if (ox && x1 >= sat_wide_sw && e < sat_wide_sw + 2u * ox) e = sat_wide_sw + 2u * ox;
    if (!ox && e > 512u) e = 512u;
    if (a >= e || y0 > y1 || y0 >= 256u) return;
    b[0] = sat_gpu_lox((int)a), b[1] = sat_gpu_loy((int)y0), b[2] = imin(sat_gpu_lox((int)e) - 1, (int)sat_gpu_map.vw - 1);
    b[3] = imin(sat_gpu_loy((int)(y1 < 255u ? y1 : 255u) + 1) - 1, (int)sat_gpu_map.vh - 1);
    if (b[0] > b[2] || b[1] > b[3]) return;
    gfx_lock();
    bind(i, 1);
    konst(0, (int)(data & 0xffffu), b);
    ID3D11DeviceContext_Draw(g_gfx.ctx, 6, 0);
    unbind();
    gfx_unlock();
}

void sat_v1g_save(const u8 *fb)
{
    int i = fb == sat_v1_fb[0] ? 0 : 1;
    if (!g_rt[2].tex) return;
    gfx_lock();
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)g_rt[2].tex, (ID3D11Resource *)g_rt[i].tex);
    g_saved_valid = g_rt[i].valid, g_rt[2].stale = g_rt[i].stale, g_rt[2].ahead = g_rt[i].ahead;
    gfx_unlock();
}

void sat_v1g_restore(const u8 *fb)
{
    int i = fb == sat_v1_fb[0] ? 0 : 1;
    if (!g_rt[2].tex) return;
    gfx_lock();
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)g_rt[i].tex, (ID3D11Resource *)g_rt[2].tex);
    g_rt[i].valid = g_saved_valid, g_rt[i].stale = g_rt[2].stale, g_rt[i].ahead = g_rt[2].ahead;
    gfx_unlock();
}

/* --vdp1 check (scale 1): target i against the CPU's framebuffer, the first differing dots logged with the list's vertical
 * blank (--v1dump that number lists its commands); once per list */
static void check(int i, const u8 *fb)
{
    D3D11_MAPPED_SUBRESOURCE m;
    u32 n = 0, w = sat_gpu_map.vw < 512u ? sat_gpu_map.vw : 512u, h = sat_gpu_map.vh < 256u ? sat_gpu_map.vh : 256u;
    if (!g_stage || sat_gpu_map.ox) return;
    gfx_lock();
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)g_stage, (ID3D11Resource *)g_rt[i].tex);
    if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)g_stage, 0, D3D11_MAP_READ, 0, &m))) {
        for (u32 y = 0; y < h; y++)
            for (u32 x = 0; x < w; x++) {
                u32 c = ((u32)fb[(y * 512u + x) * 2u] << 8) | fb[(y * 512u + x) * 2u + 1u], g = ((const u16 *)((const u8 *)m.pData + y * m.RowPitch))[x];
                if (c != g && n++ < 4u) port_log("vdp1 check: the list of vertical blank %u, dot %u,%u: cpu %04x gpu %04x\n", g_rt[i].vb, x, y, c, g);
            }
        ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)g_stage, 0);
    }
    gfx_unlock();
    if (n) g_bad++, port_log("vdp1 check: the list of vertical blank %u: %u dots differ\n", g_rt[i].vb, n);
    g_rt[i].valid = 0;
}

ID3D11ShaderResourceView *sat_v1g_shown(const u8 *fb, int *ox)
{
    int i = fb == sat_v1_fb[0] ? 0 : fb == sat_v1_fb[1] ? 1 : -1;
    if (i < 0 || !sat_v1g_on() || !g_rt[i].valid) return NULL;
    if (g_check) return check(i, fb), NULL;
    *ox = sat_gpu_map.ox;
    return g_rt[i].srv;
}

void sat_v1g_report(void)
{
    if (g_want) sat_v2g_report();
    if (g_want && g_check) port_log("vdp1 check: %u lists differ from the CPU's\n", g_bad);
    if (g_want)
        port_log("vdp1 gpu: %u lists, %u commands drawn on the GPU, %u too large for its walk%s\n", g_lists, sat_v1g_cmds, sat_v1g_big,
                 g_fail ? " (then the CPU's: the game touched its framebuffer)" : g_ready < 0 ? " (no device or shaders: the CPU's)" : "");
}
