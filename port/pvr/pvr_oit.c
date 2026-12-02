/* Autosorted translucency (pvr_oit.hlsl): a per-pixel list head image, a fragment pool, and a copy of the opaque
 * picture the resolve blends over. pvr_draw.c draws a pass's translucent batches between pvr_oit_begin and
 * pvr_oit_resolve, then binds its own pipeline again. Adapted from Lodoss's render_d3d_transparency (MIT, the
 * user's own), without its bands and peeling: a pixel keeps at most OIT_MAX fragments (pvr_oit.hlsl) and the pool
 * is sized when the picture's size is set: OIT_PER_PIXEL per pixel on average, up to OIT_POOL_MAX (times the samples
 * per pixel with --ssaa, halved until the device takes it). Fragments past the pool's end are dropped, and which ones
 * depends on the order the GPU appended them. So each pass's fragment count is read back (a few frames late, never
 * waiting on the GPU). A pass that filled OIT_GROW_AT percent of the pool grows it at the next loading screen
 * (play_stats_loading), never in play: a new pool is a large allocation the driver clears, and the frames after one
 * took up to 35 ms on an RTX 5080 at 2560x1600. A pass that overflowed it grows it at once, as the fallback, and says
 * so. A growth makes that pass fill OIT_GROW_FILL percent, up to OIT_POOL_GROW_MAX (or what the device takes), and
 * makes only the pool again. The pool never shrinks, except that a new picture size starts again. Each sizing is
 * logged with its cost and the time of the frames from it on; the exit report gives the peak and any overflow. */
#include <string.h>
#include "pvr_int.h"
#include "platform.h"
#include "pvr_gather.h"
#include "pvr_full.h"
#include "pvr_resolve.h"
#include "play_stats.h"

#define OIT_NODE_BYTES 20u
/* the busiest passes measured drew 8.8 a pixel at 640x480 (2.69 M), 8.4 at 1920x1440 and 8.3 at 2560x1600 (33.95 M):
 * 11 a pixel leaves a quarter more, and keeps each under OIT_GROW_AT. 860 MB at 2560x1600. */
#define OIT_PER_PIXEL 11u
#define OIT_POOL_MAX (48u * 1024u * 1024u)      /* 960 MB: the most the pool starts at (11 a pixel up to 2860x1600) */
#define OIT_POOL_GROW_MAX (60u * 1024u * 1024u) /* 1.2 GB: the most the pool grows to */
#define OIT_GROW_AT 85u   /* percent of the pool a pass may fill before the pool grows at the next loading screen */
#define OIT_GROW_FILL 70u /* percent of the grown pool that pass fills */

static ID3D11PixelShader *g_gather, *g_resolve;
static ID3D11VertexShader *g_full;
static ID3D11Texture2D *g_heads, *g_copy;
static ID3D11UnorderedAccessView *g_heads_uav, *g_nodes_uav;
static ID3D11ShaderResourceView *g_heads_srv, *g_nodes_srv, *g_copy_srv;
static ID3D11Buffer *g_nodes;
static u32 g_w, g_h;
static int g_broken;
#define OIT_COUNTS 4u
static ID3D11Buffer *g_counts[OIT_COUNTS]; /* staging copies of the pool's counter, read back in turn */
static int g_counted[OIT_COUNTS];
static u32 g_count_next, g_count_read;
static u32 g_pool, g_grow, g_peak, g_overflows; /* the pool's size; a filling pass's count; the largest count */
static u32 g_over;                              /* an overflowing pass's count: the pool grows at once */
static u32 g_pool_max;                          /* the most it may grow to (lowered if the device refuses more) */
static u32 g_logged;                            /* the largest overflowing count logged */
#define OIT_AFTER 4u                            /* frames timed after a sizing, for the log */
static LARGE_INTEGER g_after_t;                 /* a sizing's start, then each later frame's first pass */
static int g_after_loading;                     /* the sizing was on a loading screen */
static u32 g_after_frame, g_after_n;            /* the frame of the last of those; how many are timed */
static double g_after_ms[OIT_AFTER];

static void release_all(IUnknown **all[], u32 n)
{
    for (u32 i = 0; i < n; i++)
        if (*all[i]) {
            IUnknown_Release(*all[i]);
            *all[i] = NULL;
        }
}

static void release_nodes(void)
{
    IUnknown **all[] = {(IUnknown **)&g_nodes_uav, (IUnknown **)&g_nodes_srv, (IUnknown **)&g_nodes};
    release_all(all, sizeof all / sizeof all[0]);
}

static void release(void)
{
    IUnknown **all[] = {(IUnknown **)&g_heads_uav, (IUnknown **)&g_heads_srv, (IUnknown **)&g_heads,
                        (IUnknown **)&g_copy_srv, (IUnknown **)&g_copy};
    release_all(all, sizeof all / sizeof all[0]);
    release_nodes();
    for (u32 i = 0; i < OIT_COUNTS; i++) {
        if (g_counts[i]) ID3D11Buffer_Release(g_counts[i]);
        g_counts[i] = NULL;
        g_counted[i] = 0;
    }
    g_count_next = g_count_read = 0;
}

static int make_heads(ID3D11Device *dev)
{
    D3D11_TEXTURE2D_DESC d;
    memset(&d, 0, sizeof d);
    d.Width = g_w;
    d.Height = g_h;
    d.MipLevels = 1;
    d.ArraySize = 1;
    d.Format = DXGI_FORMAT_R32_UINT;
    d.SampleDesc.Count = 1;
    d.BindFlags = D3D11_BIND_UNORDERED_ACCESS | D3D11_BIND_SHADER_RESOURCE;
    return SUCCEEDED(ID3D11Device_CreateTexture2D(dev, &d, NULL, &g_heads)) &&
           SUCCEEDED(ID3D11Device_CreateUnorderedAccessView(dev, (ID3D11Resource *)g_heads, NULL, &g_heads_uav)) &&
           SUCCEEDED(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)g_heads, NULL, &g_heads_srv));
}

/* the pool: OIT_PER_PIXEL fragments a pixel up to OIT_POOL_MAX, or at least `least` (from a filling or overflowing
 * pass) up to OIT_POOL_GROW_MAX (both times the samples per pixel). Nothing clears it: the heads image says which
 * fragments a pass drew, and the counter starts at 0 each pass (pvr_oit_begin). */
static int make_nodes(ID3D11Device *dev, u64 least)
{
    D3D11_BUFFER_DESC d;
    D3D11_UNORDERED_ACCESS_VIEW_DESC u;
    u64 samples = (u64)(g_w / g_gfx.frame_w) * (g_h / g_gfx.frame_h);
    u64 want = (u64)g_w * g_h * OIT_PER_PIXEL, cap = OIT_POOL_MAX * samples;
    u32 count;
    if (want > cap) want = cap;
    if (want < least) want = least;
    if (!g_pool_max) {
        u64 most = OIT_POOL_GROW_MAX * samples;
        g_pool_max = most > 0xffffffffu / OIT_NODE_BYTES ? 0xffffffffu / OIT_NODE_BYTES : (u32)most;
    }
    count = want > g_pool_max ? g_pool_max : (u32)want;
    memset(&d, 0, sizeof d);
    d.BindFlags = D3D11_BIND_UNORDERED_ACCESS | D3D11_BIND_SHADER_RESOURCE;
    d.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
    d.StructureByteStride = OIT_NODE_BYTES;
    memset(&u, 0, sizeof u);
    u.Format = DXGI_FORMAT_UNKNOWN;
    u.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
    u.Buffer.Flags = D3D11_BUFFER_UAV_FLAG_COUNTER;
    for (;;) {
        d.ByteWidth = count * OIT_NODE_BYTES;
        if (SUCCEEDED(ID3D11Device_CreateBuffer(dev, &d, NULL, &g_nodes))) break;
        if (least && count > g_pool) { /* the device refuses more: keep the size it had, and stop growing */
            port_log("pvr: the device refused an autosort pool of %u fragments\n", count);
            count = g_pool_max = g_pool;
            continue;
        }
        if ((u64)count <= (u64)g_w * g_h) return 0; /* not even one fragment a pixel */
        count /= 2u;
    }
    port_log("pvr: autosort pool of %u fragments for %ux%u (%.1f a pixel, %u MB)\n", count, g_w, g_h,
             (double)count / ((double)g_w * g_h), (u32)((u64)count * OIT_NODE_BYTES >> 20));
    g_pool = count;
    u.Buffer.NumElements = count;
    return g_nodes &&
           SUCCEEDED(ID3D11Device_CreateUnorderedAccessView(dev, (ID3D11Resource *)g_nodes, &u, &g_nodes_uav)) &&
           SUCCEEDED(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)g_nodes, NULL, &g_nodes_srv));
}

static int make_counts(ID3D11Device *dev)
{
    D3D11_BUFFER_DESC d;
    memset(&d, 0, sizeof d);
    d.ByteWidth = 16;
    d.Usage = D3D11_USAGE_STAGING;
    d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    for (u32 i = 0; i < OIT_COUNTS; i++)
        if (FAILED(ID3D11Device_CreateBuffer(dev, &d, NULL, &g_counts[i]))) return 0;
    return 1;
}

/* Reads back the pass counts the GPU has finished, oldest first, without waiting. */
static void read_counts(void)
{
    D3D11_MAPPED_SUBRESOURCE m;
    while (g_counted[g_count_read]) {
        ID3D11Resource *r = (ID3D11Resource *)g_counts[g_count_read];
        u32 n;
        if (ID3D11DeviceContext_Map(g_gfx.ctx, r, 0, D3D11_MAP_READ, D3D11_MAP_FLAG_DO_NOT_WAIT, &m) != S_OK) return;
        n = *(const u32 *)m.pData;
        ID3D11DeviceContext_Unmap(g_gfx.ctx, r, 0);
        g_counted[g_count_read] = 0;
        g_count_read = (g_count_read + 1u) % OIT_COUNTS;
        if (n > g_peak) g_peak = n;
        if (n > g_pool) {
            if (n > g_logged)
                port_log("pvr: a pass drew %u translucent fragments, past the autosort pool of %u (frame %u)\n", n,
                         g_pool, g_gfx.frames);
            if (n > g_logged) g_logged = n;
            if (n > g_over && g_pool < g_pool_max) g_over = n;
            g_overflows++;
        }
        if ((u64)n * 100u >= (u64)g_pool * OIT_GROW_AT && n > g_grow && g_pool < g_pool_max) g_grow = n;
    }
}

void pvr_oit_report(void)
{
    if (g_pool)
        port_log("pvr: autosort pool of %u fragments; the largest pass drew %u; %u pass(es) overflowed\n", g_pool,
                 g_peak, g_overflows);
}

static int make_copy(ID3D11Device *dev)
{
    D3D11_TEXTURE2D_DESC d;
    ID3D11Texture2D_GetDesc(g_gfx.draw, &d);
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    d.MiscFlags = 0;
    return SUCCEEDED(ID3D11Device_CreateTexture2D(dev, &d, NULL, &g_copy)) &&
           SUCCEEDED(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)g_copy, NULL, &g_copy_srv));
}

ID3D11VertexShader *pvr_full_vs(void)
{
    if (!g_full && FAILED(ID3D11Device_CreateVertexShader(g_gfx.dev, g_pvr_full, sizeof g_pvr_full, NULL, &g_full)))
        g_full = NULL;
    return g_full;
}

static int ready(void)
{
    ID3D11Device *dev = g_gfx.dev;
    if (g_broken) return 0;
    if (!g_gather &&
        (FAILED(ID3D11Device_CreatePixelShader(dev, g_pvr_gather, sizeof g_pvr_gather, NULL, &g_gather)) ||
         !pvr_full_vs() ||
         FAILED(ID3D11Device_CreatePixelShader(dev, g_pvr_resolve, sizeof g_pvr_resolve, NULL, &g_resolve))))
        g_broken = 1;
    if (!g_broken && g_heads) read_counts();
    if (g_after_t.QuadPart && g_gfx.frames != g_after_frame) { /* a sizing's cost: the frame it was in, and the next */
        LARGE_INTEGER t, hz;
        QueryPerformanceCounter(&t);
        QueryPerformanceFrequency(&hz);
        g_after_ms[g_after_n++] = (double)(t.QuadPart - g_after_t.QuadPart) * 1000.0 / (double)hz.QuadPart;
        g_after_t = t;
        g_after_frame = g_gfx.frames;
        if (g_after_n == OIT_AFTER) {
            port_log("pvr: from the pool's sizing on%s, frames took %.2f, %.2f, %.2f, %.2f ms (to frame %u)\n",
                     g_after_loading ? " (a loading screen)" : "", g_after_ms[0], g_after_ms[1], g_after_ms[2],
                     g_after_ms[3], g_gfx.frames);
            g_after_t.QuadPart = 0;
        }
    }
    if (!g_broken && g_heads && g_w == g_gfx.draw_w && g_h == g_gfx.draw_h && (g_over || g_grow)) {
        /* a growth: a filling pass waits for a loading screen; an overflowing one (fragments dropped) does not */
        int loading = play_stats_loading();
        u32 n = g_over > g_grow ? g_over : g_grow, was = g_pool;
        if (g_over || loading) {
            LARGE_INTEGER t0, t1, hz;
            QueryPerformanceCounter(&t0);
            release_nodes();
            if (!make_nodes(dev, (u64)n * 100u / OIT_GROW_FILL)) {
                release();
                g_broken = 1;
            } else {
                QueryPerformanceCounter(&t1);
                QueryPerformanceFrequency(&hz);
                port_log("pvr: a pass drew %u of the autosort pool's %u: grown to %u %s in %.2f ms (frame %u)\n", n, was,
                         g_pool, g_over ? "at once, as the fallback (an overflow)" : "on a loading screen",
                         (double)(t1.QuadPart - t0.QuadPart) * 1000.0 / (double)hz.QuadPart, g_gfx.frames);
                g_after_t = t0;
                g_after_frame = g_gfx.frames;
                g_after_n = 0;
                g_after_loading = loading;
            }
            g_over = g_grow = 0;
        }
    }
    if (!g_broken && (!g_heads || g_w != g_gfx.draw_w || g_h != g_gfx.draw_h)) { /* the first frame, or a new size */
        g_pool_max = 0; /* make_nodes sets it again for the new size */
        release();
        g_w = g_gfx.draw_w;
        g_h = g_gfx.draw_h;
        QueryPerformanceCounter(&g_after_t);
        if (!make_heads(dev) || !make_nodes(dev, 0) || !make_counts(dev) || !make_copy(dev)) {
            release();
            g_broken = 1;
            g_after_t.QuadPart = 0;
        } else {
            g_after_frame = g_gfx.frames;
            g_after_n = 0;
            g_after_loading = play_stats_loading();
        }
        g_over = g_grow = 0;
    }
    if (g_broken) port_log("pvr: no autosort resources; translucent polygons are drawn in submission order\n");
    return !g_broken;
}

int pvr_oit_begin(ID3D11DepthStencilView *dsv)
{
    static const UINT none[4] = {0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu};
    ID3D11ShaderResourceView *unbind[3] = {NULL, NULL, NULL};
    ID3D11UnorderedAccessView *uav[2];
    UINT zero[2] = {0, 0};
    u64 t;
    if (!ready()) return 0;
    t = perf_timer_begin();
    uav[0] = g_heads_uav;
    uav[1] = g_nodes_uav;
    ID3D11DeviceContext_PSSetShaderResources(g_gfx.ctx, 2, 3, unbind);
    ID3D11DeviceContext_ClearUnorderedAccessViewUint(g_gfx.ctx, g_heads_uav, none);
    ID3D11DeviceContext_OMSetRenderTargetsAndUnorderedAccessViews(g_gfx.ctx, 0, NULL, dsv, 0, 2, uav, zero);
    ID3D11DeviceContext_PSSetShader(g_gfx.ctx, g_gather, NULL, 0);
    perf_timer_end(PVR_T_PASSES, t);
    return 1;
}

void pvr_oit_resolve(void)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    ID3D11ShaderResourceView *srv[3], *unbind[3] = {NULL, NULL, NULL};
    D3D11_RECT all = {0, 0, (LONG)g_gfx.draw_w, (LONG)g_gfx.draw_h};
    srv[0] = g_heads_srv;
    srv[1] = g_nodes_srv;
    srv[2] = g_copy_srv;
    if (!g_counted[g_count_next]) {
        ID3D11DeviceContext_CopyStructureCount(cx, g_counts[g_count_next], 0, g_nodes_uav);
        g_counted[g_count_next] = 1;
        g_count_next = (g_count_next + 1u) % OIT_COUNTS;
    }
    ID3D11DeviceContext_OMSetRenderTargets(cx, 1, &g_gfx.draw_rtv, NULL);
    ID3D11DeviceContext_CopyResource(cx, (ID3D11Resource *)g_copy, (ID3D11Resource *)g_gfx.draw);
    ID3D11DeviceContext_OMSetBlendState(cx, NULL, NULL, 0xffffffffu);
    ID3D11DeviceContext_RSSetScissorRects(cx, 1, &all);
    ID3D11DeviceContext_IASetInputLayout(cx, NULL);
    ID3D11DeviceContext_VSSetShader(cx, g_full, NULL, 0);
    ID3D11DeviceContext_PSSetShader(cx, g_resolve, NULL, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 2, 3, srv);
    ID3D11DeviceContext_Draw(cx, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 2, 3, unbind);
}
