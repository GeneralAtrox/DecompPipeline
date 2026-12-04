/* A single top-down drawing surface. Coordinates match the PAL control layout. */
#include <windows.h>
#include <string.h>
#include <math.h>
#include "scene.h"
static HDC dc;
static HBITMAP surface;
static HGDIOBJ previous;
static HFONT fonts[2][32];
enum { MASK_W = SCENE_W * MENU_HD_SCALE, MASK_H = 48 * MENU_HD_SCALE };
static HDC mask_dc;
static HBITMAP mask_surface;
static u32 *mask_pixels;
static int hd_text, label_count;
static struct Label {
    int x, y, size, plate;
    u32 color;
    WCHAR text[160];
} labels[40];
static u32 *pixels;
static COLORREF rgb(u32 color)
{
    return RGB(color >> 16, color >> 8, color);
}
int scene_open(void)
{
    BITMAPINFO info = {0};
    info.bmiHeader.biSize = sizeof info.bmiHeader;
    info.bmiHeader.biWidth = SCENE_W;
    info.bmiHeader.biHeight = -SCENE_H;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    dc = CreateCompatibleDC(NULL);
    surface = CreateDIBSection(dc, &info, DIB_RGB_COLORS, (void **)&pixels, NULL, 0);
    if (!dc || !surface) {
        scene_close();
        return 0;
    }
    previous = SelectObject(dc, surface);
    SelectObject(dc, GetStockObject(DC_BRUSH));
    SelectObject(dc, GetStockObject(NULL_PEN));
    SetBkMode(dc, TRANSPARENT);
    SetTextAlign(dc, TA_CENTER | TA_TOP);
    return 1;
}
void scene_close(void)
{
    if (dc && previous)
        SelectObject(dc, previous);
    if (dc)
        DeleteDC(dc);
    if (surface)
        DeleteObject(surface);
    if (mask_dc) DeleteDC(mask_dc);
    if (mask_surface) DeleteObject(mask_surface);
    mask_dc = NULL; mask_surface = NULL; mask_pixels = NULL;
    hd_text = label_count = 0;
    for (unsigned scale = 0; scale < 2; ++scale)
        for (unsigned i = 0; i < 32; ++i)
            if (fonts[scale][i]) DeleteObject(fonts[scale][i]);
    memset(fonts, 0, sizeof fonts);
    dc = NULL;
    surface = NULL;
    previous = NULL;
    pixels = NULL;
}
u32 *scene_draw_pixels(void)
{
    GdiFlush();
    return pixels;
}
const u32 *scene_pixels(void)
{
    return scene_draw_pixels();
}
void scene_box(int x, int y, int w, int h, u32 color)
{
    RECT r = {x, y, x + w, y + h};
    SetDCBrushColor(dc, rgb(color));
    FillRect(dc, &r, (HBRUSH)GetStockObject(DC_BRUSH));
}
void scene_clear(u32 color)
{
    scene_box(0, 0, SCENE_W, SCENE_H, color);
}
void scene_oval(int x, int y, int rx, int ry, u32 color)
{
    SetDCBrushColor(dc, rgb(color));
    Ellipse(dc, x - rx, y - ry, x + rx + 1, y + ry + 1);
}
void scene_text_begin(int hd)
{
    if (hd && !mask_dc) {
        BITMAPINFO info = {0};
        info.bmiHeader.biSize = sizeof info.bmiHeader;
        info.bmiHeader.biWidth = MASK_W;
        info.bmiHeader.biHeight = -MASK_H;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        mask_dc = CreateCompatibleDC(NULL);
        mask_surface = CreateDIBSection(mask_dc, &info, DIB_RGB_COLORS, (void **)&mask_pixels, NULL, 0);
        if (mask_dc && mask_surface) {
            SelectObject(mask_dc, mask_surface);
            SetTextColor(mask_dc, RGB(255,255,255));
            SetBkColor(mask_dc, RGB(0,0,0));
        }
    }
    hd_text = hd && mask_dc && mask_pixels;
    label_count = 0;
}
static HFONT menu_font(int size)
{
    HFONT *font = &fonts[hd_text][size];
    if (!*font)
        *font = CreateFontW(-size * (hd_text ? MENU_HD_SCALE : 1), 0, 0, 0,
                            hd_text ? FW_BOLD : FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
                            ANTIALIASED_QUALITY, 0, hd_text ? L"Tahoma" : L"Segoe UI");
    return *font;
}
static void label(int x, int y, int size, u32 color, const char *text, int plate)
{
    if (!*text || size < 1 || size >= 32 || label_count >= 40) return;
    struct Label *l = &labels[label_count];
    if (!MultiByteToWideChar(CP_UTF8, 0, text, -1, l->text, 160)) return;
    if (hd_text) {
        l->x = x; l->y = y; l->size = size; l->plate = plate; l->color = color;
        ++label_count;
    } else {
        SelectObject(dc, menu_font(size));
        SetTextColor(dc, rgb(color));
        TextOutW(dc, x, y, l->text, lstrlenW(l->text));
    }
}
void scene_text(int x, int y, int size, u32 color, const char *text)
{
    label(x,y,size,color,text,0);
}
void scene_caption(int x, int y, int size, u32 color, const char *text)
{
    label(x,y,size,color,text,1);
}
static void flush_labels(u32 *out)
{
    for (int i = 0; i < label_count; ++i) {
        const struct Label *l = &labels[i];
        SelectObject(mask_dc, menu_font(l->size));
        SIZE extent;
        int length = lstrlenW(l->text);
        if (!GetTextExtentPoint32W(mask_dc, l->text, length, &extent)) continue;
        int w = scene_min(MASK_W, extent.cx+2), h = scene_min(MASK_H, extent.cy+1);
        RECT rect = {0,0,w,h};
        ExtTextOutW(mask_dc, 0, 0, ETO_OPAQUE | ETO_CLIPPED, &rect, l->text, length, NULL);
        GdiFlush();
        int left = l->x * MENU_HD_SCALE - w/2, top = l->y * MENU_HD_SCALE;
        int pad = l->plate ? 2 * MENU_HD_SCALE : 0;
        for (int y = scene_max(0,-top); y < scene_min(h,SCENE_H*MENU_HD_SCALE-top); ++y) {
            for (int x = scene_max(-pad,-left); x < scene_min(w+pad,MASK_W-left); ++x) {
                u32 *dst = out + (top+y)*MASK_W + left+x;
                if (l->plate) *dst = scene_blend(*dst,0xffffff,.58f);
                if (x >= 0 && x < w) {
                    unsigned ink = mask_pixels[y*MASK_W+x] & 255;
                    if (ink) *dst = scene_blend(*dst,l->color,ink/255.f);
                }
            }
        }
    }
    label_count = 0;
}
u32 scene_blend(u32 a, u32 b, float f)
{
    unsigned k = (unsigned)(f < 0 ? 0 : f > 1 ? 256 : f * 256);
    unsigned rb = ((a & 0xff00ff) * (256 - k) + (b & 0xff00ff) * k) >> 8;
    unsigned g = ((a & 0xff00) * (256 - k) + (b & 0xff00) * k) >> 8;
    return (rb & 0xff00ff) | (g & 0xff00);
}

/* Reconstruct the decoded 2D artwork between texel centres. Choose the diagonal
   with the closest endpoint colours at contours. Flat areas need no filtering. */
static int color_distance(u32 a, u32 b)
{
    if (a == b) return 0;
    if (a == MENU_CLEAR || b == MENU_CLEAR) return 1024;
    return abs((int)(a >> 16) - (int)(b >> 16)) +
           2 * abs((int)(a >> 8 & 255) - (int)(b >> 8 & 255)) +
           abs((int)(a & 255) - (int)(b & 255));
}

void scene_composite_hd(u32 *out)
{
    static unsigned char weights[3][4][4][4];
    if (!weights[0][0][0][0]) {
        for (int y = 0; y < 4; ++y) for (int x = 0; x < 4; ++x) {
            int u = 2*x + 1, v = 2*y + 1;
            for (int diagonal = 0; diagonal < 3; ++diagonal) {
                int d = diagonal == 1 ? 8 * scene_min(u, v) : diagonal == 2 ? 8 * scene_max(0, u + v - 8) : u * v;
                unsigned char *w = weights[diagonal][y][x];
                w[0] = (u8)(64 - 8*u - 8*v + d);
                w[1] = (u8)(8*u - d);
                w[2] = (u8)(8*v - d);
                w[3] = (u8)d;
            }
        }
    }
    const u32 *src = scene_pixels();
    const int stride = SCENE_W * 4;
    for (int y = -1; y < SCENE_H; ++y) {
        const u32 *p = src + scene_max(y, 0) * SCENE_W;
        const u32 *q = src + scene_min(y+1, SCENE_H-1) * SCENE_W;
        for (int x = -1; x < SCENE_W; ++x) {
            int left = scene_max(x, 0), right = scene_min(x+1, SCENE_W-1);
            u32 c[] = {p[left], p[right], q[left], q[right]};
            int flat = c[0] == c[1] && c[0] == c[2] && c[0] == c[3];
            if (flat && c[0] == MENU_CLEAR) continue;
            int x0 = x * 4 + 2, y0 = y * 4 + 2;
            int first = scene_max(0, -x0), last = scene_min(4, stride - x0);
            int delta = flat ? 0 : color_distance(c[0],c[3]) - color_distance(c[1],c[2]);
            int diagonal = delta < -24 ? 1 : delta > 24 ? 2 : 0;
            unsigned mask = 0;
            for (int k = 0; k < 4; ++k)
                if (c[k] == MENU_CLEAR) { mask |= 1u << k; c[k] = 0; }
            for (int j = scene_max(0, -y0); j < scene_min(4, SCENE_H * 4 - y0); ++j) {
                u32 *dst = out + (y0+j) * stride + (x0+first);
                for (int i = first; i < last; ++i, ++dst) {
                    if (flat) { *dst = c[0]; continue; }
                    const u8 *w = weights[diagonal][j][i];
                    unsigned rb = 0, g = 0, clear = 0;
                    for (int k = 0; k < 4; ++k) {
                        rb += (c[k] & 0xff00ff) * w[k];
                        g += (c[k] & 0xff00) * w[k];
                        if (mask & (1u << k)) clear += w[k];
                    }
                    if (clear) { rb += (*dst & 0xff00ff) * clear; g += (*dst & 0xff00) * clear; }
                    *dst = ((rb >> 6) & 0xff00ff) | ((g >> 6) & 0xff00);
                }
            }
        }
    }
    flush_labels(out);
}
