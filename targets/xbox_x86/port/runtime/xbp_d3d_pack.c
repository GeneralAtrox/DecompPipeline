/* XBP_WRITE_GPUPACK=DIR: one frame of the title's D3D8 calls as a self-contained gpu_pack_v1 that xbp_gpu_replay draws
 * again with none of the title's code (XBP_GPUPACK_FRAME=N, default 60: the frame ending at the Nth Swap;
 * XBP_GPUPACK_SCENE names it). At the Swap before that frame the D3D8 state, the vertex programs and their constants are
 * kept; then each call is kept by name with its ecx, edx and eight stack arguments, and the guest memory it reads (matrices,
 * viewports, constants, programs, vertices, indices, texture and palette headers and texels, at each draw the bound
 * streams and textures). A byte first read becomes part of a memory blob loaded before the frame; a byte read again with
 * another value goes into that call's patch. stream.bin (little-endian): "XBGPU1\0\0", version 1, frame, back buffer
 * width and height, the state's size (0: none), the programs' count (~0: none), the calls' count, three zero words; then
 * the state, 192x4 constants and the programs; then each call: name length, name (padded to 4), ecx, edx, 8 arguments,
 * patch count, and each patch's physical address, length and bytes (padded to 4).
 *
 * Nearest existing: port/pvr/pvr_gpu_pack.c - the Dreamcast's pack holds its TA lists and VRAM, not D3D8 calls and RAM. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"

int g_xbp_pack_on, g_xbp_pack_armed;
char g_xbp_pack_game[64] = "xbox";

typedef struct Page { /* what the replay's memory holds at this point of the frame, per 4 KB of guest RAM */
    u8 cur[4096], init[4096], seen[512];
} Page;
static Page *s_pg[XBP_RAM_SIZE >> 12];
static char s_dir[400], s_scene[64] = "frame";
static u32 s_want = 60u, s_frame, s_ncalls, s_np, s_xd_size, s_vsh_count;
static u8 *s_buf;
static size_t s_n, s_cap;
static int s_failed;

static void put(const void *p, size_t n)
{
    size_t pad = (n + 3u) & ~(size_t)3u, cap = s_cap ? s_cap : (size_t)1 << 20;
    u8 *b;
    if (s_failed) return;
    if (s_n + pad > s_cap) {
        while (cap < s_n + pad) cap *= 2u;
        if (!(b = (u8 *)realloc(s_buf, cap))) {
            s_failed = 1;
            return;
        }
        s_buf = b, s_cap = cap;
    }
    memcpy(s_buf + s_n, p, n), memset(s_buf + s_n + n, 0, pad - n), s_n += pad;
}

static void put32(u32 v) { put(&v, 4); }

static void patch(u32 phys, const u8 *p, u32 n) { put32(phys), put32(n), put(p, n), s_np++; }

/* n bytes the call reads at a title or kernel address: new bytes join the blobs, changed ones are patched */
static void grab(u32 addr, u32 n)
{
    const u8 *p;
    u32 phys = addr & XBP_RAM_MASK, d0 = ~0u, d1 = 0;
    if (!n || n > (48u << 20) || !(p = xbp_ram(addr, n)) || phys + n > XBP_RAM_SIZE) return;
    for (u32 i = 0; i < n; i++) {
        u32 a = phys + i, o = a & 4095u;
        Page *g = s_pg[a >> 12];
        u8 bit = (u8)(1u << (o & 7u));
        if (!g && !(g = s_pg[a >> 12] = (Page *)calloc(1, sizeof *g))) {
            s_failed = 1;
            return;
        }
        if (!(g->seen[o >> 3] & bit)) g->seen[o >> 3] |= bit, g->init[o] = g->cur[o] = p[i];
        else if (g->cur[o] != p[i]) {
            g->cur[o] = p[i];
            if (d0 == ~0u) d0 = i;
            d1 = i + 1u;
        } else if (d0 != ~0u && i - d1 > 16u) patch(phys + d0, p + d0, d1 - d0), d0 = ~0u;
    }
    if (d0 != ~0u) patch(phys + d0, p + d0, d1 - d0);
}

static void textures(void)
{
    XbpTexInfo t;
    if (g_xd.tss_guest) grab(g_xd.tss_guest, sizeof g_xd.tss);
    for (u32 s = 0; s < 4u; s++) {
        u32 res = g_xd.tex[s], pal = g_xd.pal[s];
        if (!res || !xbp_ram(res, 24u)) continue;
        grab(res, 24u);
        if (xbp_tex_info(res, &t) && (t.data || (res != g_xd.backbuffer && res != g_xd.depth)))
            grab(XBP_KSEG | t.data, xbp_tex_bytes(&t));
        if (t.fmt == 0x0Bu && pal && xbp_ram(pal, 12u)) grab(pal, 12u), grab(XBP_KSEG | (rd32(pal + 4u) & XBP_RAM_MASK), 1024u);
    }
}

static void streams(u32 first, u32 n)
{
    for (u32 k = 0; k < 16u; k++) {
        u32 vb = g_xd.stream[k], stride = g_xd.stride[k] ? g_xd.stride[k] : 64u, at, len;
        if (!vb || !xbp_ram(vb, 12u)) continue;
        grab(vb, 12u);
        at = (rd32(vb + 4u) & XBP_RAM_MASK) + first * stride, len = n * stride + 64u;
        if (at < XBP_RAM_SIZE) grab(XBP_KSEG | at, len < XBP_RAM_SIZE - at ? len : XBP_RAM_SIZE - at);
    }
}

#define IS(x) (!strcmp(name, x))

static void reads(const char *name, const XbCpu *c, const u32 *a)
{
    if (IS("D3DDevice_CreatePixelShader")) grab(a[0], XBP_PS_DEF_WORDS * sizeof(u32));
    else if (IS("D3DDevice_SetPixelShader") && xbp_ps_definition(a[0])) grab(a[0], 12u + XBP_PS_DEF_WORDS * sizeof(u32));
    else if (IS("D3DDevice_SetPixelShaderConstant") && a[2] <= 8u) grab(a[1], a[2] * 16u);
    else if (IS("D3DDevice_SetTransform")) grab(a[1], 64u);
    else if (IS("D3DDevice_SetViewport")) grab(a[0], 24u);
    else if (IS("D3DDevice_SetVertexShaderConstant1")) grab(c->edx, 16u);
    else if (IS("D3DDevice_SetVertexShaderConstant4")) grab(c->edx, 64u);
    else if (IS("D3DDevice_SetVertexShaderConstantNotInlineFast") || IS("D3DDevice_SetVertexShaderConstantNotInline"))
        grab(c->edx, a[0] / 4u * 16u);
    else if (IS("D3DDevice_SetVertexShaderConstant") || IS("D3DDevice::SetVertexShaderConstant")) grab(a[1], a[2] * 16u);
    else if (IS("D3DDevice_CreateVertexShader")) {
        u32 k = 0;
        while (a[0] && k < 1024u && xbp_ram(a[0] + 4u * k, 4u) && rd32(a[0] + 4u * k) != 0xFFFFFFFFu) k++;
        if (a[0]) grab(a[0], 4u * (k + 1u));
        if (a[1] && xbp_ram(a[1], 4u)) grab(a[1], 4u + 16u * (rd32(a[1]) >> 16));
    } else if (IS("D3DDevice_SetTexture") || IS("D3DDevice_SetStreamSource") || IS("D3DDevice_SetPalette")) {
        if (a[1]) grab(a[1], IS("D3DDevice_SetTexture") ? 24u : 12u);
    } else if (IS("D3DDevice_SetRenderTarget")) {
        if (a[0]) grab(a[0], 24u);
        if (a[1]) grab(a[1], 24u);
    } else if (IS("D3DDevice_CopyRects")) {
        u32 count = a[1] ? a[2] : 1u;
        if (a[0]) grab(a[0], 24u);
        if (a[3]) grab(a[3], 24u);
        if (count <= XBP_RAM_SIZE / 16u) {
            if (a[1]) grab(a[1], count * 16u);
            if (a[4]) grab(a[4], count * 8u);
        }
    } else if (IS("Direct3D_CreateDevice")) {
        if (a[4]) grab(a[4], 8u);
    } else if (IS("D3DDevice_DrawVerticesUP")) grab(a[2], a[1] * (a[3] ? a[3] : 64u)), textures();
    else if (IS("D3DDevice_DrawVertices")) streams(a[1], a[2]), textures();
    else if (IS("D3DDevice_DrawIndexedVertices") || IS("D3DDevice_DrawIndexedVerticesUP")) {
        const u16 *ix = a[1] <= XBP_RAM_SIZE / 2u ? (const u16 *)xbp_ram(a[2], a[1] * 2u) : NULL;
        u32 vertices = 0;
        if (!a[1] || !ix) return;
        grab(a[2], a[1] * 2u);
        for (u32 i = 0; i < a[1]; i++)
            if (ix[i] >= vertices) vertices = ix[i] + 1u;
        if (IS("D3DDevice_DrawIndexedVertices")) streams(g_xd.base_vertex, vertices);
        else {
            u32 stride = a[4] ? a[4] : 64u;
            if (stride <= XBP_RAM_SIZE / vertices) grab(a[3], vertices * stride);
        }
        textures();
    } else if (IS("D3DDevice_End")) textures();
}

void xbp_pack_call(const char *name, const XbCpu *c)
{
    u32 a[8] = {0}, n = (u32)strlen(name);
    const u8 *s = xbp_ram(c->esp + 4u, 32u);
    size_t at;
    if (!g_xbp_pack_on || n > 200u || IS("D3DDevice_Swap") || IS("D3DDevice_BlockUntilVerticalBlank")) return;
    if (s) memcpy(a, s, sizeof a);
    put32(n), put(name, n), put32(c->ecx), put32(c->edx), put(a, sizeof a);
    at = s_n, put32(0), s_np = 0;
    reads(name, c, a);
    if (!s_failed) memcpy(s_buf + at, &s_np, 4);
    s_ncalls++;
}

void xbp_pack_init(void)
{
    static int done;
    char v[64];
    DWORD n;
    if (done++) return;
    n = GetEnvironmentVariableA("XBP_WRITE_GPUPACK", s_dir, sizeof s_dir);
    if (!n || n >= sizeof s_dir) return;
    if (GetEnvironmentVariableA("XBP_GPUPACK_FRAME", v, sizeof v) - 1u < sizeof v - 1u) s_want = (u32)strtoul(v, NULL, 10);
    if (s_want < 2u) s_want = 2u;
    n = GetEnvironmentVariableA("XBP_GPUPACK_SCENE", v, sizeof v);
    if (n && n < sizeof v) {
        u32 k = 0;
        for (const char *p = v; *p && k + 1u < sizeof s_scene; p++)
            if ((*p >= '0' && *p <= '9') || (*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z') || *p == '-' || *p == '_') s_scene[k++] = *p;
        if (k) s_scene[k] = 0;
    }
    g_xbp_pack_armed = 1;
    port_log("gpupack: frame %u will be written to %s\n", s_want, s_dir);
}

void xbp_pack_begin(u32 frame, int with_state)
{
    static const XbpVsh none = {0};
    s_frame = frame, s_n = 0, s_ncalls = 0, s_failed = 0, s_xd_size = 0, s_vsh_count = ~0u;
    if (with_state) {
        s_xd_size = (u32)sizeof g_xd, s_vsh_count = g_xbp_nvsh;
        put(&g_xd, sizeof g_xd), put(g_xbp_vc, sizeof g_xbp_vc);
        if (xbp_ps_definition(g_xd.pshader)) grab(g_xd.pshader, 12u + XBP_PS_DEF_WORDS * sizeof(u32));
        for (u32 i = 0; i < g_xbp_nvsh; i++) put(g_xbp_vsh[i] ? g_xbp_vsh[i] : &none, sizeof none);
    }
    g_xbp_pack_on = 1;
}

static int write_file(const char *leaf, const void *p, size_t n, const void *q, size_t m)
{
    char path[600];
    FILE *f;
    int ok;
    sprintf_s(path, sizeof path, "%s\\%s", s_dir, leaf);
    if (!(f = port_fopen(path, "wb"))) return 0;
    ok = fwrite(p, 1, n, f) == n && (!m || fwrite(q, 1, m, f) == m);
    return (fclose(f) == 0) & ok;
}

/* The blobs: the bytes first read, as runs (gaps up to 4 KB carried as the zeros the replay's memory starts with) */
static int write_blobs(FILE *mf)
{
    u32 a = 0, first = 1;
    int ok = 1;
    while (a < XBP_RAM_SIZE) {
        u32 b, end, gap = 0;
        char name[40], sha[65];
        u8 *data;
        if (!s_pg[a >> 12] || !(s_pg[a >> 12]->seen[(a & 4095u) >> 3] & (1u << (a & 7u)))) {
            a = s_pg[a >> 12] ? a + 1u : (a | 4095u) + 1u;
            continue;
        }
        for (b = end = a; b < XBP_RAM_SIZE && gap <= 4096u; b++) {
            Page *g = s_pg[b >> 12];
            if (g && (g->seen[(b & 4095u) >> 3] & (1u << (b & 7u)))) end = b + 1u, gap = 0;
            else gap += g ? 1u : 4096u - (b & 4095u), b = g ? b : (b | 4095u);
        }
        if (!(data = (u8 *)calloc(end - a, 1))) return 0;
        for (b = a; b < end; b++) {
            Page *g = s_pg[b >> 12];
            if (g && (g->seen[(b & 4095u) >> 3] & (1u << (b & 7u)))) data[b - a] = g->init[b & 4095u];
        }
        sprintf_s(name, sizeof name, "mem\\%08x.bin", a);
        ok &= write_file(name, data, end - a, NULL, 0) && xbp_sha256(data, end - a, sha);
        ok &= fprintf(mf, "%s{\"name\":\"mem/%08x.bin\",\"addr\":\"0x%08x\",\"size\":%u,\"sha256\":\"%s\"}", first ? "" : ",", a, a,
                      end - a, sha) > 0;
        free(data), first = 0, a = end;
    }
    return ok;
}

void xbp_pack_swap(u32 frames)
{
    u32 hdr[12] = {0x50474258u, 0x00003155u, 1u, s_frame, g_xd.bb_w, g_xd.bb_h, s_xd_size, s_vsh_count, s_ncalls, 0, 0, 0};
    char path[600];
    FILE *mf = NULL;
    int ok;
    if (!g_xbp_pack_on) {
        if (g_xbp_pack_armed && frames + 1u == s_want) xbp_pack_begin(s_want, 1);
        return;
    }
    if (frames < s_frame) return;
    g_xbp_pack_on = g_xbp_pack_armed = 0;
    sprintf_s(path, sizeof path, "%s\\mem", s_dir);
    port_create_directory(s_dir, NULL), port_create_directory(path, NULL);
    sprintf_s(path, sizeof path, "%s\\manifest.json", s_dir);
    ok = !s_failed && write_file("stream.bin", hdr, sizeof hdr, s_buf, s_n) && (mf = port_fopen(path, "wb")) != NULL;
    if (ok) {
        fprintf(mf, "{\"format\":\"gpu_pack_v1\",\"console\":\"xbox\",\"game\":\"%s\",\"scene\":\"%s\",\"frame\":%u,\"width\":%u,"
                "\"height\":%u,\"stream\":\"stream.bin\",\"calls\":%u,\"blobs\":[", g_xbp_pack_game, s_scene, s_frame, g_xd.bb_w,
                g_xd.bb_h, s_ncalls);
        ok = write_blobs(mf);
        ok &= fputs("]}\n", mf) >= 0;
        ok &= fclose(mf) == 0;
    }
    port_log("gpupack: frame %u, %u calls %s %s\n", s_frame, s_ncalls, ok ? "written to" : "NOT written to", s_dir);
    for (u32 i = 0; i < XBP_RAM_SIZE >> 12; i++) free(s_pg[i]), s_pg[i] = NULL;
    free(s_buf), s_buf = NULL, s_n = s_cap = 0;
}
