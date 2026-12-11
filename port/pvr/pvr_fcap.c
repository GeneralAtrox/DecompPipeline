/* PowerVR batch state and resolved RGBA capture.
 * Nearest existing: frame_capture.c - writes records and PNGs but has no PowerVR state or target readback. */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "pvr_fcap.h"
#include "platform.h"

int g_pvr_pack_pending = 1;
int g_pvr_capture_request, g_pvr_capture_ok, g_pvr_fcap_scene;
u32 g_pvr_max_draw = UINT32_MAX;
static u32 g_scene_pass, g_list, g_scene, g_attempts;
static u32 *g_modes, g_mode_cap, g_mode_n;

void pvr_capture_scene(const PvrPass *passes, u32 count)
{
    if (g_pvr_pack_pending) {
        static char dir[520];
        size_t n = 0;
        if (!*dir && (getenv_s(&n, dir, sizeof dir, "PVR_WRITE_GPUPACK") != 0 || n <= 1)) *dir = '\0';
        if (!*dir) g_pvr_pack_pending = 0;
        else if (!g_pvr_capture_request || g_fcap_on) {
            g_pvr_pack_pending = 0;
            port_log("pvr: GPU pack %s at %s\n", pvr_gpu_pack_write(dir, passes, count) ? "written" : "failed", dir);
        }
    }
    if (!g_fcap_on) return;
    g_pvr_fcap_scene = 1;
    g_pvr_capture_ok = 0;
    if (!fcap_next()) g_scene = g_attempts = 0;
    g_mode_n = 0;
    pvr_capture_list(0, PVRX_LIST_OPAQUE);
    if (g_pvr_keep) pvr_capture_skip("scene keeps the prior frame target", 0);
    if (g_pvr.bg_argb[0] != g_pvr.bg_argb[1] || g_pvr.bg_argb[0] != g_pvr.bg_argb[2] ||
        g_pvr.bg_xyz[0][2] != g_pvr.bg_xyz[1][2] || g_pvr.bg_xyz[0][2] != g_pvr.bg_xyz[2][2])
        pvr_capture_skip("ISP_BACKGND_T: varying background plane rendered as a clear", 0);
}

void pvr_capture_list(u32 pass, u32 list)
{
    g_scene_pass = pass;
    g_list = list;
}

static u32 mode_hash(const u32 words[4])
{
    u32 hash = 2166136261u;
    for (u32 i = 0; i < 4; i++)
        for (u32 bit = 0; bit < 32; bit += 8)
            hash = (hash ^ ((words[i] >> bit) & 255u)) * 16777619u;
    return hash;
}

void pvr_capture_header(const PvrScene *s, const u32 *words)
{
    if (s->nbatch == g_mode_n) return; /* adjacent headers can share one D3D batch */
    if (s->nbatch > g_mode_cap) {
        u32 cap = g_mode_cap ? g_mode_cap * 2u : 256u;
        if (cap < s->nbatch) cap = s->nbatch;
        void *next = realloc(g_modes, (size_t)cap * sizeof *g_modes);
        if (!next) return;
        g_modes = next;
        g_mode_cap = cap;
    }
    while (g_mode_n + 1u < s->nbatch) g_modes[g_mode_n++] = 0;
    g_modes[s->nbatch - 1u] = mode_hash(words);
    g_mode_n = s->nbatch;
    const PvrBatch *b = &s->batch[s->nbatch - 1u];
    if (((b->tsp >> 22) & 3u) == 1u)
        pvr_capture_skip("FOG_COL_VERT: uses the table fog colour", 0);
}

void pvr_capture_clear(const char *kind, u32 pass, const f32 *rgba, f32 depth)
{
    if (rgba)
        fcap_rec("\"k\":\"clear\",\"pass_id\":0,\"scene_pass\":%u,\"kind\":\"%s\",\"rgba\":[%.8g,%.8g,%.8g,%.8g]",
                 pass, kind, rgba[0], rgba[1], rgba[2], rgba[3]);
    else
        fcap_rec("\"k\":\"clear\",\"pass_id\":0,\"scene_pass\":%u,\"kind\":\"%s\",\"depth\":%.8g",
                 pass, kind, isfinite(depth) ? depth : 0.0f);
}

/* GpuOracle counts both draw and skip records when choosing a replay prefix. */
static int capture_attempt(void)
{
    if (g_attempts >= g_pvr_max_draw) return 0;
    g_attempts++;
    return 1;
}

void pvr_capture_skip(const char *reason, int expected)
{
    char escaped[512];
    unsigned n = 0;
    if (!capture_attempt()) return;
    for (; *reason && n + 2u < sizeof escaped; reason++) {
        if (*reason == '"' || *reason == '\\') escaped[n++] = '\\';
        escaped[n++] = (u8)*reason < 32u ? ' ' : *reason;
    }
    escaped[n] = 0;
    fcap_rec("\"k\":\"skip\",\"pass_id\":%u,\"scene_pass\":%u,\"reason\":\"%s\",\"expected\":%s",
             g_list, g_scene_pass, escaped, expected ? "true" : "false");
}

static u32 bounds(const PvrScene *s, const PvrBatch *b, double box[4])
{
    u32 bad = 0, n = 0;
    double ox = g_gfx.draw_w / 2.0, oy = g_gfx.draw_h / 2.0;
    double sx = ox / (320.0 * port_widescreen()), sy = oy / (240.0 * port_tallscreen());
    for (u32 i = 0; i < b->count; i++) {
        const PvrVtx *v = &s->vtx[b->first + i];
        double x = ox + (v->x - 320.0) * sx, y = oy + (v->y - 240.0) * sy;
        if (!(isfinite(x) && isfinite(y) && isfinite(v->z) && isfinite(v->u) && isfinite(v->v))) bad++;
        if (!(isfinite(x) && isfinite(y))) continue;
        if (!n++ || x < box[0]) box[0] = x;
        if (n == 1 || y < box[1]) box[1] = y;
        if (n == 1 || x > box[2]) box[2] = x;
        if (n == 1 || y > box[3]) box[3] = y;
    }
    return bad;
}

int pvr_capture_draw(const PvrScene *s, const PvrBatch *b, int textured, int autosort)
{
    double box[4] = {0};
    D3D11_RECT clip = {0};
    UINT nclip = 1;
    static const char *const depth[] = {"never", "less", "equal", "less_equal", "greater", "not_equal", "greater_equal", "always"};
    static const char *const cull[] = {"none", "none", "back", "front"};
    static const char *const src[] = {"zero", "one", "dst_color", "inv_dst_color", "src_alpha", "inv_src_alpha", "dst_alpha", "inv_dst_alpha"};
    static const char *const dst[] = {"zero", "one", "src_color", "inv_src_color", "src_alpha", "inv_src_alpha", "dst_alpha", "inv_dst_alpha"};
    static const char *const sa[] = {"zero", "one", "dst_alpha", "inv_dst_alpha", "src_alpha", "inv_src_alpha", "dst_alpha", "inv_dst_alpha"};
    static const char *const da[] = {"zero", "one", "src_alpha", "inv_src_alpha", "src_alpha", "inv_src_alpha", "dst_alpha", "inv_dst_alpha"};
    char tex[320] = "";
    u32 index = (u32)(b - s->batch), bad, mode = pvr_depth_mode(b->list, b->isp, autosort);
    u32 fallback[4] = {b->flags, b->isp, b->tsp, b->tcw};
    int trans = b->list == PVRX_LIST_TRANSLUCENT, punch = b->list == PVRX_LIST_PUNCH;
    u32 sf = trans ? b->tsp >> 29 : 1u, df = trans ? (b->tsp >> 26) & 7u : 0u;
    g_list = b->list;
    if (!capture_attempt()) return 0;
    if (textured) pvr_capture_texture(tex, sizeof tex, b);
    bad = bounds(s, b, box);
    ID3D11DeviceContext_RSGetScissorRects(g_gfx.ctx, &nclip, &clip);
    fcap_rec("\"k\":\"draw\",\"pass_id\":%u,\"scene_pass\":%u,\"draw\":%u,\"prim\":\"triangle_list\",\"vtx_count\":%u,"
             "\"target\":{\"w\":%u,\"h\":%u,\"fmt\":\"RGBA8\"},\"viewport\":[0,0,%u,%u,0,1],\"scissor\":[%ld,%ld,%ld,%ld],"
             "\"blend\":{\"enable\":%s,\"src_rgb\":\"%s\",\"dst_rgb\":\"%s\",\"op_rgb\":\"add\","
             "\"src_a\":\"%s\",\"dst_a\":\"%s\",\"op_a\":\"add\",\"logic_op\":\"none\",\"write_mask\":%u,\"autosort\":%s},"
             "\"depth\":{\"enable\":true,\"func\":\"%s\",\"write\":%s,\"bias\":0},"
             "\"alpha_test\":{\"enable\":%s,\"func\":\"greater_equal\",\"ref\":1},\"cull\":\"%s\",\"prog_hash\":\"%08x\",\"textures\":[%s],"
             "\"bbox_px\":[%.8g,%.8g,%.8g,%.8g],\"nan_inf\":%u",
             b->list, g_scene_pass, g_attempts, b->count, g_gfx.draw_w, g_gfx.draw_h, g_gfx.draw_w, g_gfx.draw_h,
             clip.left, clip.top, clip.right, clip.bottom, trans ? "true" : "false", src[sf], dst[df], sa[sf], da[df],
             b->list == PVRX_LIST_OPAQUE_MOD || b->list == PVRX_LIST_TRANS_MOD ? 0u : 15u, autosort ? "true" : "false",
             depth[g_pvr_debug & PVR_DBG_NODEPTH ? 7u : mode], !trans && !(b->isp & (1u << 26)) ? "true" : "false",
             punch ? "true" : "false", cull[g_pvr_debug & PVR_DBG_NOCULL ? 0u : b->isp >> 27 & 3u],
             index < g_mode_n && g_modes[index] ? g_modes[index] : mode_hash(fallback), tex, box[0], box[1], box[2], box[3], bad);
    return 1;
}

static int write_picture(const D3D11_MAPPED_SUBRESOURCE *m)
{
    u32 w = g_gfx.frame_w, h = g_gfx.frame_h;
    u64 total = 0, zeros = 0, n = (u64)w * h * 4u;
    unsigned lo = 255, hi = 0;
    char name[32];
    snprintf(name, sizeof name, "pass_%03u", g_scene++);
    for (u32 y = 0; y < h; y++) {
        const u8 *p = (const u8 *)m->pData + (size_t)y * m->RowPitch;
        for (u32 x = 0; x < w * 4u; x++) {
            unsigned v = p[x];
            lo = v < lo ? v : lo;
            hi = v > hi ? v : hi;
            total += v;
            zeros += v == 0;
        }
    }
    if (!fcap_png(name, w, h, m->pData, m->RowPitch)) return 0;
    fcap_rec("\"k\":\"copy\",\"pass_id\":0,\"kind\":\"present\",\"dst_png\":\"%s.png\","
             "\"stats\":{\"min\":%.8g,\"max\":%.8g,\"mean\":%.8g,\"pct_zero\":%.8g,\"pct_over_1\":0,\"nan_inf\":0}",
             name, lo / 255.0, hi / 255.0, (double)total / ((double)n * 255.0), 100.0 * (double)zeros / (double)n);
    fcap_rec("\"k\":\"present\",\"pass_id\":0,\"dst_png\":\"%s.png\"", name);
    return fcap_final_rgba(w, h, m->pData, m->RowPitch);
}

int pvr_capture_present(void)
{
    D3D11_TEXTURE2D_DESC d;
    ID3D11Texture2D *staging;
    D3D11_MAPPED_SUBRESOURCE m;
    int ok = 0;
    ID3D11Texture2D_GetDesc(g_gfx.frame, &d);
    d.BindFlags = d.MiscFlags = 0;
    d.Usage = D3D11_USAGE_STAGING;
    d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &staging))) return 0;
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)staging, (ID3D11Resource *)g_gfx.frame);
    if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)staging, 0, D3D11_MAP_READ, 0, &m))) {
        ok = write_picture(&m);
        ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)staging, 0);
    }
    ID3D11Texture2D_Release(staging);
    return ok;
}
