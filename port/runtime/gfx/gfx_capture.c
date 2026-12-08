/* Frame dumps: PNGs of the frame target through WIC, for the automated checks (goldens, emulator comparisons).
 *   --dump-frames 10,250,600   those frames (0 is the first presented)
 *   --dump-every N             every Nth frame
 *   --dump-dir DIR             where (default: frames, next to the log)
 *   --dump-hashes FILE         no PNGs: a line per dump in FILE, its name and a hash of its pixels (a compare of two
 *                              runs writes and deletes no image files, which a ransomware guard can take for an attack);
 *                              read-back, copy and hash times are summed; the line that prints them is
 *                              an atexit hook, which port_exit's ExitProcess skips (not printed yet)
 *   --dump-hash-v 2            hash version 2 (default 1): hashed straight from the mapped rows, no copy; "2:" tags it
 *   --dump-watch ADDR,..       guest u32 words logged with each dump (e.g. a demo clock, to pair emulator frames)
 *   --dump-ram 1               also frame_NNNNNN.ram, the 16 MB of guest RAM (to diff against an emulator's)
 *   --dump-extra N             also the first N in-between frames (--present interp) after each dumped frame, as
 *                              frame_NNNNNN_eK.png (K from 1)
 * Each dump is frame_NNNNNN.png at the frame's size and, when that is not 640x480, frame_NNNNNN_ref.png scaled to
 * the console's 640x480 (WIC's Fant filter), the size the reference captures are compared at. No alpha. */
#include <share.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gfx.h"
#include <wincodec.h>
#include "platform.h"
#include "path_utf8.h"

#define MAX_LISTED 256
#define REF_W 640u
#define REF_H 480u
#define MAX_WATCH 4

static u32 g_listed[MAX_LISTED];
static u32 g_listed_count, g_every;
static u32 g_watch[MAX_WATCH], g_watch_count;
static int g_ram;
static u32 g_extra, g_extra_left, g_extra_of, g_extra_k; /* --dump-extra */
static const char *g_dir = "frames";
static FILE *g_hashes; /* --dump-hashes */
static int g_hash_v = 1; /* --dump-hash-v */
static u64 g_t_read, g_t_copy, g_t_hash; /* --dump-hashes: QueryPerformanceCounter ticks summed per part */
static u32 g_t_count;
static IWICImagingFactory *g_wic;
static ID3D11Texture2D *g_staging;
static u32 g_staging_w, g_staging_h;

static u64 ticks(void)
{
    LARGE_INTEGER t = {0};
    if (g_hashes) QueryPerformanceCounter(&t);
    return (u64)t.QuadPart;
}

static void hash_times(void)
{
    LARGE_INTEGER f;
    QueryPerformanceFrequency(&f);
    double ms = 1000.0 / (double)f.QuadPart;
    port_log("gfx: %u frame hashes (v%d): read-back %.0f ms, copy %.0f ms, hash %.0f ms\n", g_t_count, g_hash_v,
             (double)g_t_read * ms, (double)g_t_copy * ms, (double)g_t_hash * ms);
}

int gfx_capture_option(const char *arg, const char *value)
{
    if (!value) return 0;
    if (!strcmp(arg, "--dump-every")) {
        g_every = (u32)strtoul(value, NULL, 10);
        return 2;
    }
    if (!strcmp(arg, "--dump-dir")) {
        g_dir = value;
        return 2;
    }
    if (!strcmp(arg, "--dump-hashes")) {
        g_hashes = _fsopen(value, "w", _SH_DENYWR); /* readers allowed: replay_compare --stop-early follows it */
        if (!g_hashes) port_log("gfx: cannot write %s\n", value);
        if (g_hashes) atexit(hash_times);
        return 2;
    }
    if (!strcmp(arg, "--dump-hash-v")) {
        g_hash_v = atoi(value) == 2 ? 2 : 1;
        return 2;
    }
    if (!strcmp(arg, "--dump-extra")) {
        g_extra = (u32)strtoul(value, NULL, 10);
        return 2;
    }
    if (!strcmp(arg, "--dump-ram")) {
        g_ram = atoi(value) != 0;
        return 2;
    }
    if (!strcmp(arg, "--dump-watch")) {
        for (const char *p = value; *p && g_watch_count < MAX_WATCH;) {
            char *end;
            g_watch[g_watch_count++] = (u32)strtoul(p, &end, 16);
            p = *end == ',' ? end + 1 : end + strlen(end);
        }
        return 2;
    }
    if (strcmp(arg, "--dump-frames")) return pvr_option(arg, value);
    for (const char *p = value; *p && g_listed_count < MAX_LISTED;) {
        char *end;
        g_listed[g_listed_count++] = (u32)strtoul(p, &end, 10);
        p = *end == ',' ? end + 1 : end + strlen(end);
    }
    return 2;
}

static int wanted(u32 frame)
{
    if (g_every && frame % g_every == 0) return 1;
    for (u32 i = 0; i < g_listed_count; i++)
        if (g_listed[i] == frame) return 1;
    return 0;
}

/* Writes a source (the frame, or the frame scaled) as a 24-bit PNG. */
static int write_png(const char *path, IWICBitmapSource *src, u32 w, u32 h)
{
    wchar_t wpath[MAX_PATH];
    IWICStream *stream = NULL;
    IWICBitmapEncoder *enc = NULL;
    IWICBitmapFrameEncode *frame = NULL;
    WICPixelFormatGUID fmt = GUID_WICPixelFormat24bppBGR;
    HRESULT hr;
    if (!MultiByteToWideChar(CP_UTF8, 0, path, -1, wpath, MAX_PATH)) return 0;
    hr = IWICImagingFactory_CreateStream(g_wic, &stream);
    if (SUCCEEDED(hr)) hr = IWICStream_InitializeFromFilename(stream, wpath, GENERIC_WRITE);
    if (SUCCEEDED(hr)) hr = IWICImagingFactory_CreateEncoder(g_wic, &GUID_ContainerFormatPng, NULL, &enc);
    if (SUCCEEDED(hr)) hr = IWICBitmapEncoder_Initialize(enc, (IStream *)stream, WICBitmapEncoderNoCache);
    if (SUCCEEDED(hr)) hr = IWICBitmapEncoder_CreateNewFrame(enc, &frame, NULL);
    if (SUCCEEDED(hr)) hr = IWICBitmapFrameEncode_Initialize(frame, NULL);
    if (SUCCEEDED(hr)) hr = IWICBitmapFrameEncode_SetSize(frame, w, h);
    if (SUCCEEDED(hr)) hr = IWICBitmapFrameEncode_SetPixelFormat(frame, &fmt);
    if (SUCCEEDED(hr)) hr = IWICBitmapFrameEncode_WriteSource(frame, src, NULL);
    if (SUCCEEDED(hr)) hr = IWICBitmapFrameEncode_Commit(frame);
    if (SUCCEEDED(hr)) hr = IWICBitmapEncoder_Commit(enc);
    if (frame) IWICBitmapFrameEncode_Release(frame);
    if (enc) IWICBitmapEncoder_Release(enc);
    if (stream) IWICStream_Release(stream);
    if (FAILED(hr)) port_log("gfx: cannot write %s (%08lx)\n", path, (unsigned long)hr);
    return SUCCEEDED(hr);
}

static int capture_init(void)
{
    HRESULT hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) return 0;
    hr = CoCreateInstance(&CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER, &IID_IWICImagingFactory,
                          (void **)&g_wic);
    if (FAILED(hr)) {
        port_log("gfx: no WIC imaging factory (%08lx): frame dumps are off\n", (unsigned long)hr);
        g_every = 0;
        g_listed_count = 0;
        return 0;
    }
    port_create_directory(g_dir, NULL);
    return 1;
}

/* Copies the frame target into a CPU-readable staging texture and maps it (Unmap when done); 0 on failure. */
static int map_frame(D3D11_MAPPED_SUBRESOURCE *m)
{
    D3D11_TEXTURE2D_DESC d;
    u32 w = g_gfx.frame_w, h = g_gfx.frame_h;
    u64 t0 = ticks();
    if (!g_staging || g_staging_w != w || g_staging_h != h) {
        if (g_staging) ID3D11Texture2D_Release(g_staging);
        g_staging = NULL;
        ID3D11Texture2D_GetDesc(g_gfx.frame, &d);
        d.Usage = D3D11_USAGE_STAGING;
        d.BindFlags = 0;
        d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &g_staging))) return 0;
        g_staging_w = w;
        g_staging_h = h;
    }
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)g_staging, (ID3D11Resource *)g_gfx.frame);
    int ok = SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)g_staging, 0, D3D11_MAP_READ, 0, m));
    g_t_read += ticks() - t0;
    return ok;
}

/* The frame target's BGR pixels (malloc'd) or NULL. */
static u8 *read_frame(void)
{
    D3D11_MAPPED_SUBRESOURCE m;
    u32 w = g_gfx.frame_w, h = g_gfx.frame_h;
    if (!map_frame(&m)) return NULL;
    u64 t0 = ticks();
    u8 *bgr = malloc((size_t)w * h * 3u);
    if (bgr) {
        for (u32 y = 0; y < h; y++) {
            const u8 *s = (const u8 *)m.pData + (size_t)y * m.RowPitch;
            u8 *o = bgr + (size_t)y * w * 3u;
            for (u32 x = 0; x < w; x++, s += 4, o += 3) {
                o[0] = s[2];
                o[1] = s[1];
                o[2] = s[0];
            }
        }
    }
    ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)g_staging, 0);
    g_t_copy += ticks() - t0;
    return bgr;
}

static u32 rotl32(u32 x, int r) { return (x << r) | (x >> (32 - r)); }

static u32 mix32(u32 x)
{
    x ^= x >> 15;
    x *= 0x85ebca77u;
    x ^= x >> 13;
    x *= 0xc2b2ae3du;
    return x ^ (x >> 16);
}

/* Version 2: each pixel as a 32-bit word without its unused top byte, w*4 bytes a row (never the pitch padding),
 * pixel i into lane i%4 (four independent multiply-rotate chains), w and h folded in, a final mix: 128 bits. */
static int hash_v2(u32 w, u32 h, u32 out[4])
{
    static const u32 P1 = 0x9e3779b1u, P2 = 0x85ebca77u;
    D3D11_MAPPED_SUBRESOURCE m;
    u32 l[4] = {0x243f6a88u ^ w, 0x85a308d3u ^ h, 0x13198a2eu ^ w, 0x03707344u ^ h};
    u32 k = 0;
    if (!map_frame(&m)) return 0;
    u64 t0 = ticks();
    for (u32 y = 0; y < h; y++) {
        const u32 *s = (const u32 *)((const u8 *)m.pData + (size_t)y * m.RowPitch);
        u32 x = 0;
        for (; x + 4 <= w; x += 4) {
            l[0] = rotl32(l[0] + (s[x] & 0xffffffu) * P2, 13) * P1;
            l[1] = rotl32(l[1] + (s[x + 1] & 0xffffffu) * P2, 13) * P1;
            l[2] = rotl32(l[2] + (s[x + 2] & 0xffffffu) * P2, 13) * P1;
            l[3] = rotl32(l[3] + (s[x + 3] & 0xffffffu) * P2, 13) * P1;
        }
        for (; x < w; x++, k++) /* a width not a multiple of 4: the rest in lane order, carried across rows */
            l[k & 3] = rotl32(l[k & 3] + (s[x] & 0xffffffu) * P2, 13) * P1;
    }
    ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)g_staging, 0);
    for (u32 i = 0; i < 4; i++)
        out[i] = mix32(l[i] ^ rotl32(l[(i + 1) & 3], 7 + 6 * (int)i) ^ (w * h + i) * P1);
    g_t_hash += ticks() - t0;
    return 1;
}

/* --dump-hashes: the frame's size and two 64-bit FNV-1a hashes of its pixels (the second over every byte with its
 * offset folded in), one line per dump. */
static void dump_hash(const char *name)
{
    u32 w = g_gfx.frame_w, h = g_gfx.frame_h, v2[4];
    g_t_count++;
    if (g_hash_v == 2) {
        if (!hash_v2(w, h, v2)) {
            port_log("gfx: cannot write %s's hash: the frame could not be read\n", name);
            return;
        }
        fprintf(g_hashes, "%s %ux%u 2:%08x%08x%08x%08x\n", name, w, h, v2[0], v2[1], v2[2], v2[3]);
        fflush(g_hashes);
        return;
    }
    u8 *bgr = read_frame();
    u64 t0 = ticks(), a = 0xcbf29ce484222325ull, b = 0x84222325cbf29ce4ull;
    if (!bgr) { /* replay_compare reads "cannot write" as a failed run, not a frame both sides lack alike */
        port_log("gfx: cannot write %s's hash: the frame could not be read\n", name);
        return;
    }
    for (size_t i = 0, n = (size_t)w * h * 3u; i < n; i++) {
        a = (a ^ bgr[i]) * 0x100000001b3ull;
        b = (b ^ bgr[i] ^ (u64)i) * 0x100000001b3ull;
    }
    free(bgr);
    g_t_hash += ticks() - t0;
    fprintf(g_hashes, "%s %ux%u %016llx%016llx\n", name, w, h, (unsigned long long)a, (unsigned long long)b);
    fflush(g_hashes);
}

/* Writes the frame target as <name>.png and, when it is not 640x480, <name>_ref.png scaled to it. */
static void dump(const char *name)
{
    static int ready = -1;
    char path[MAX_PATH];
    IWICBitmap *bmp = NULL;
    IWICBitmapScaler *scaler = NULL;
    u32 w = g_gfx.frame_w, h = g_gfx.frame_h;
    if (g_hashes) {
        dump_hash(name);
        return;
    }
    if (ready < 0) ready = capture_init();
    if (!ready) return;
    u8 *bgr = read_frame();
    if (!bgr) return;
    if (SUCCEEDED(IWICImagingFactory_CreateBitmapFromMemory(g_wic, w, h, &GUID_WICPixelFormat24bppBGR, w * 3u,
                                                            w * h * 3u, bgr, &bmp))) {
        snprintf(path, sizeof path, "%s/%s.png", g_dir, name);
        write_png(path, (IWICBitmapSource *)bmp, w, h);
        if ((w != REF_W || h != REF_H) && SUCCEEDED(IWICImagingFactory_CreateBitmapScaler(g_wic, &scaler)) &&
            SUCCEEDED(IWICBitmapScaler_Initialize(scaler, (IWICBitmapSource *)bmp, REF_W, REF_H,
                                                  WICBitmapInterpolationModeFant))) {
            snprintf(path, sizeof path, "%s/%s_ref.png", g_dir, name);
            write_png(path, (IWICBitmapSource *)scaler, REF_W, REF_H);
        }
        if (scaler) IWICBitmapScaler_Release(scaler);
        IWICBitmap_Release(bmp);
    }
    free(bgr);
}

/* The scene dump's picture: the frame target as drawn, a 24-bit bottom-up BMP (no WIC needed to read it back). */
static int capture_bmp_locked(const char *path)
{
    u32 w = g_gfx.frame_w, h = g_gfx.frame_h, row = (w * 3u + 3u) & ~3u, size = 54u + row * h;
    u8 head[54] = {'B', 'M'}, pad[3] = {0};
    FILE *f = NULL;
    int ok;
    if (!g_gfx.frame || !w || !h) return 0;
    u8 *bgr = read_frame();
    if (!bgr) return 0;
    memcpy(head + 2, &size, 4);
    head[10] = 54;
    head[14] = 40;
    memcpy(head + 18, &w, 4);
    memcpy(head + 22, &h, 4);
    head[26] = 1;
    head[28] = 24;
    ok = fopen_s(&f, path, "wb") == 0 && f && fwrite(head, sizeof head, 1, f) == 1;
    for (u32 y = h; ok && y-- > 0;)
        ok = fwrite(bgr + (size_t)y * w * 3u, w * 3u, 1, f) == 1 && (row == w * 3u || fwrite(pad, row - w * 3u, 1, f) == 1);
    if (f) ok = fclose(f) == 0 && ok;
    free(bgr);
    return ok;
}

void gfx_capture_extra(void)
{
    char name[32];
    if (!g_extra_left || !g_gfx.frame) return;
    g_extra_left--;
    snprintf(name, sizeof name, "frame_%06u_e%u", g_extra_of, ++g_extra_k);
    dump(name);
}

int gfx_capture_asked(void) { return g_listed_count || g_every || g_extra; }

void gfx_capture_frame(u32 frame)
{
    char path[MAX_PATH];
    if (!wanted(frame) || !g_gfx.frame) return;
    snprintf(path, sizeof path, "frame_%06u", frame);
    dump(path);
    g_extra_left = g_extra;
    g_extra_of = frame;
    g_extra_k = 0;
    port_log("gfx: frame %u dumped (vblank %u)", frame, port_vblank_count());
    for (u32 i = 0; i < g_watch_count; i++) {
        u32 a = guest_fold(g_watch[i] & ~3u);
        if (guest_is_ram(a)) port_log(", [%08x] = %u", a, *(volatile const u32 *)(uintptr_t)a);
    }
    port_log("\n");
    if (g_ram) {
        FILE *f = NULL;
        snprintf(path, sizeof path, "%s/frame_%06u.ram", g_dir, frame);
        if (fopen_s(&f, path, "wb") == 0 && f) {
            fwrite((const void *)(uintptr_t)GUEST_RAM_BASE, 1, GUEST_RAM_SIZE, f);
            fclose(f);
        }
    }
}

int gfx_capture_bmp(const char *path)
{
    gfx_lock();
    int r = capture_bmp_locked(path);
    gfx_unlock();
    return r;
}
