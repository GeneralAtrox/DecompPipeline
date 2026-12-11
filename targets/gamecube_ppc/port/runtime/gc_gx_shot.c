/* Saved frames: --shot-frames N,N,... writes frame N (the Nth copy to the XFB, from 1) as frame_NNNN.png in a shots
 * folder beside the log, read back from the base's frame target, and logs how much of it is not black (a channel over 8
 * of 255) - the proof a picture is drawn. console_capture_bmp (the base's scene dump) takes the same frame as a 24-bit
 * BMP. The PNG writer is the base's (frame_capture.h, fcap_write_png).
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_gpu_fcap_img.h (the Xbox 360's frame pictures, from its own
 * targets); port/base/native_frame.c's --shot (BMP of a native game's frame). */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gc_gx_dev.h"
#include "base.h"
#include "frame_capture.h"

#define MAX_SHOTS 64u
static u32 s_want[MAX_SHOTS], s_nwant;

int gx_shot_option(const char *list)
{
    const char *p = list;
    while (*p && s_nwant < MAX_SHOTS) {
        char *end;
        unsigned long v = strtoul(p, &end, 10);
        if (end == p) break;
        s_want[s_nwant++] = (u32)v;
        p = *end == ',' ? end + 1 : end;
    }
    return s_nwant > 0;
}

/* The frame target as RGBA rows (w x h, 4w bytes a row); NULL if it cannot be read. The caller frees it. */
static u8 *read_frame(u32 *w, u32 *h)
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_MAPPED_SUBRESOURCE m;
    ID3D11Texture2D *st = NULL;
    u8 *out = NULL;
    if (!g_gfx.frame) return NULL;
    ID3D11Texture2D_GetDesc(g_gfx.frame, &d);
    d.Usage = D3D11_USAGE_STAGING, d.BindFlags = 0, d.CPUAccessFlags = D3D11_CPU_ACCESS_READ, d.MiscFlags = 0, d.MipLevels = 1;
    gfx_lock();
    if (SUCCEEDED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &st))) {
        ID3D11DeviceContext_CopySubresourceRegion(g_gfx.ctx, (ID3D11Resource *)st, 0, 0, 0, 0, (ID3D11Resource *)g_gfx.frame, 0, NULL);
        if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m))) {
            if ((out = (u8 *)malloc((size_t)d.Width * d.Height * 4u)) != NULL)
                for (u32 y = 0; y < d.Height; y++) memcpy(out + (size_t)y * d.Width * 4u, (const u8 *)m.pData + (size_t)y * m.RowPitch, d.Width * 4u);
            ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)st, 0);
        }
        ID3D11Texture2D_Release(st);
    }
    gfx_unlock();
    *w = d.Width, *h = d.Height;
    return out;
}

void gx_shot_frame(u32 frame)
{
    char dir[600], path[700];
    const char *log = port_log_path(), *slash;
    u32 w, h, lit = 0;
    u64 sum[3] = {0, 0, 0};
    u8 *px;
    size_t n;
    int want = 0;
    for (u32 i = 0; i < s_nwant; i++) want |= s_want[i] == frame;
    if (!want) return;
    slash = strrchr(log, '\\');
    if (!slash) slash = strrchr(log, '/');
    n = slash ? (size_t)(slash - log) : 0;
    sprintf_s(dir, sizeof dir, "%.*s%sshots", (int)n, log, n ? "\\" : "");
    CreateDirectoryA(dir, NULL);
    sprintf_s(path, sizeof path, "%s\\frame_%04u.png", dir, frame);
    if ((px = read_frame(&w, &h)) == NULL) {
        port_log("shot frame %u: the frame could not be read\n", frame);
        return;
    }
    for (u32 i = 0; i < w * h; i++) {
        const u8 *p = px + 4u * i;
        lit += p[0] > 8 || p[1] > 8 || p[2] > 8;
        sum[0] += p[0], sum[1] += p[1], sum[2] += p[2];
    }
    for (u32 i = 0; i < w * h; i++) px[4u * i + 3] = 255; /* the picture, not the EFB's alpha */
    port_log("shot frame %u: %s %s, %ux%u, %.1f%% not black, mean colour %u,%u,%u\n", frame, path,
             fcap_write_png(path, w, h, px, w * 4u) ? "written" : "NOT written", w, h, 100.0 * lit / (w * h ? w * h : 1),
             (unsigned)(sum[0] / (w * h)), (unsigned)(sum[1] / (w * h)), (unsigned)(sum[2] / (w * h)));
    free(px);
}

int gx_capture_bmp(const char *path)
{
    BITMAPFILEHEADER fh;
    BITMAPINFOHEADER ih;
    FILE *f = NULL;
    u32 w, h, row;
    u8 *px = read_frame(&w, &h), *line;
    if (!px) return 0;
    row = (w * 3u + 3u) & ~3u;
    if (fopen_s(&f, path, "wb") || !f || (line = (u8 *)calloc(1, row)) == NULL) {
        if (f) fclose(f);
        free(px);
        return 0;
    }
    memset(&fh, 0, sizeof fh), memset(&ih, 0, sizeof ih);
    fh.bfType = 0x4D42, fh.bfOffBits = sizeof fh + sizeof ih, fh.bfSize = fh.bfOffBits + row * h;
    ih.biSize = sizeof ih, ih.biWidth = (LONG)w, ih.biHeight = (LONG)h, ih.biPlanes = 1, ih.biBitCount = 24;
    fwrite(&fh, sizeof fh, 1, f), fwrite(&ih, sizeof ih, 1, f);
    for (u32 y = h; y-- > 0;) { /* bottom row first */
        for (u32 x = 0; x < w; x++) {
            const u8 *p = px + 4u * ((size_t)y * w + x);
            line[3 * x] = p[2], line[3 * x + 1] = p[1], line[3 * x + 2] = p[0];
        }
        fwrite(line, 1, row, f);
    }
    fclose(f);
    free(line);
    free(px);
    return 1;
}
