#define COBJMACROS
#include <windows.h>
#include <wincodec.h>
#include <stdlib.h>
#include <math.h>
#include "pal_assets.h"
#include "scene.h"
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "windowscodecs.lib")

/* Decode the optional HD material layers once per intro. */
static u32 *hd_art, *hd_metal, *hd_sega, *hd_hud_header, *hd_hud_hull;
static int tried_hd;
static u32 *load_hd_png(int id, const wchar_t *filename, UINT width, UINT height)
{
    u32 *pixels = NULL;
    HMODULE exe = GetModuleHandleW(NULL);
    HRSRC resource = FindResourceW(exe, MAKEINTRESOURCEW(id), MAKEINTRESOURCEW(10));
    HRESULT com = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (FAILED(com) && com != RPC_E_CHANGED_MODE) return NULL;
    IWICImagingFactory *factory = NULL;
    IWICStream *stream = NULL;
    IWICBitmapDecoder *decoder = NULL;
    IWICBitmapFrameDecode *frame = NULL;
    IWICBitmapSource *source = NULL;
    UINT w = 0, h = 0;
    HRESULT hr = CoCreateInstance(&CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER,
                                  &IID_IWICImagingFactory, (void **)&factory);
    if (SUCCEEDED(hr) && resource) {
        BYTE *data = LockResource(LoadResource(exe,resource));
        DWORD length = SizeofResource(exe,resource);
        hr = IWICImagingFactory_CreateStream(factory,&stream);
        if (SUCCEEDED(hr)) hr = data && length ? IWICStream_InitializeFromMemory(stream,data,length) : E_FAIL;
        if (SUCCEEDED(hr)) hr = IWICImagingFactory_CreateDecoderFromStream(factory,(IStream *)stream,NULL,
                                                                           WICDecodeMetadataCacheOnDemand,&decoder);
    } else if (SUCCEEDED(hr)) {
        wchar_t path[32768];
        DWORD len = GetModuleFileNameW(NULL,path,32768);
        wchar_t *name = len && len < 32768 ? wcsrchr(path,L'\\') : NULL;
        if (!name || wcscpy_s(name + 1,32768-(size_t)(name+1-path),filename)) hr=E_FAIL;
        else hr = IWICImagingFactory_CreateDecoderFromFilename(factory,path,NULL,GENERIC_READ,
                                                                 WICDecodeMetadataCacheOnDemand,&decoder);
    }
    if (SUCCEEDED(hr)) hr = IWICBitmapDecoder_GetFrame(decoder,0,&frame);
    if (SUCCEEDED(hr)) hr = IWICBitmapFrameDecode_GetSize(frame,&w,&h);
    if (SUCCEEDED(hr) && w == width && h == height) {
        hr = WICConvertBitmapSource(&GUID_WICPixelFormat32bppBGRA,(IWICBitmapSource *)frame,&source);
        if (SUCCEEDED(hr)) {
            pixels=malloc(w*h*4);
            if (pixels && FAILED(IWICBitmapSource_CopyPixels(source,NULL,w*4,w*h*4,(BYTE *)pixels))) {
                free(pixels);
                pixels=NULL;
            }
        }
    }
    if (source) IWICBitmapSource_Release(source);
    if (frame) IWICBitmapFrameDecode_Release(frame);
    if (decoder) IWICBitmapDecoder_Release(decoder);
    if (stream) IWICStream_Release(stream);
    if (factory) IWICImagingFactory_Release(factory);
    if (SUCCEEDED(com)) CoUninitialize();
    return pixels;
}
const u32 *pal_hd_art(void)
{
    if (!tried_hd) {
        tried_hd = 1;
        hd_art = load_hd_png(202, L"SaturnLogoHD.png", SCENE_W * INTRO_HD_SCALE, SCENE_H * INTRO_HD_SCALE);
        if (hd_art)
            hd_metal = load_hd_png(203, L"SaturnMetalHD.png", 320 * INTRO_HD_SCALE, 112 * INTRO_HD_SCALE);
    }
    return hd_art;
}
const u32 *pal_hd_metal(void) { return hd_metal; }
void pal_blend_hd(u32 *out, const u32 *src, int width, int height, int x, int y)
{
    for (int row = 0; row < height; ++row) {
        if (y + row < 0 || y + row >= SCENE_H * MENU_HD_SCALE) continue;
        for (int col = 0; col < width; ++col) {
            if (x + col < 0 || x + col >= SCENE_W * MENU_HD_SCALE) continue;
            u32 p = src[row * width + col];
            unsigned a = p >> 24;
            if (!a) continue;
            u32 *d = &out[(y + row) * SCENE_W * MENU_HD_SCALE + x + col];
            unsigned inv = 255 - a;
            unsigned r = (((p >> 16) & 255) * a + ((*d >> 16) & 255) * inv) / 255;
            unsigned g = (((p >> 8) & 255) * a + ((*d >> 8) & 255) * inv) / 255;
            unsigned b = ((p & 255) * a + (*d & 255) * inv) / 255;
            *d = r << 16 | g << 8 | b;
        }
    }
}
int pal_hd_cockpit_at(u32 *out, int top, int y)
{
    if (!hd_hud_header) hd_hud_header = load_hd_png(205, L"SaturnHeaderHD.png", 1024, 144);
    if (!hd_hud_hull) hd_hud_hull = load_hd_png(206, L"SaturnHullHD.png", 1280, 512);
    if (!out || !hd_hud_header || !hd_hud_hull) return 0;
    pal_blend_hd(out, hd_hud_header, 1024, 144, 37 * MENU_HD_SCALE, -top * MENU_HD_SCALE);
    pal_blend_hd(out, hd_hud_hull, 1280, 512, 5 * MENU_HD_SCALE, (128 + y) * MENU_HD_SCALE);
    return 1;
}
void pal_hd_sega_at(u32 *out, int x, int y)
{
    enum { W = 3840, H = 1280, DW = 178, DH = 60 };
    if (!out) return;
    if (!hd_sega && !FindResourceW(NULL, MAKEINTRESOURCEW(204), MAKEINTRESOURCEW(10)))
        hd_sega = load_hd_png(208,L"SegaWordmarkFitted.png",DW,DH);
    if (!hd_sega) {
        u32 *src = load_hd_png(204, L"SegaWordmarkHD.png", W, H);
        if (!src) return;
        hd_sega = malloc(DW * DH * sizeof *hd_sega);
        if (hd_sega) {
            for (int dy = 0; dy < DH; ++dy) for (int dx = 0; dx < DW; ++dx) {
                u64 alpha = 0, red = 0, green = 0, blue = 0;
                int x0 = dx * W / DW, x1 = (dx + 1) * W / DW;
                int y0 = dy * H / DH, y1 = (dy + 1) * H / DH;
                for (int sy = y0; sy < y1; ++sy)
                    for (int sx = x0; sx < x1; ++sx) {
                        u32 p = src[sy * W + sx];
                        unsigned a = p >> 24;
                        alpha += a;
                        red += ((p >> 16) & 255) * a;
                        green += ((p >> 8) & 255) * a;
                        blue += (p & 255) * a;
                    }
                unsigned a = (unsigned)(alpha / ((x1 - x0) * (y1 - y0)));
                unsigned r = alpha ? (unsigned)(red / alpha) : 0;
                unsigned g = alpha ? (unsigned)(green / alpha) : 0;
                unsigned b = alpha ? (unsigned)(blue / alpha) : 0;
                hd_sega[dy * DW + dx] = a << 24 | r << 16 | g << 8 | b;
            }
        }
        free(src);
        if (!hd_sega) return;
    }
    pal_blend_hd(out, hd_sega, DW, DH, x, y);
}
/* 8 x 3 cells: standard keys, advanced keys, six globe phases. */
static u32 *hd_orbs;
static int tried_orbs, has_grey_orbs;
int pal_hd_orbs_available(void)
{
    if (!tried_orbs) {
        hd_orbs = load_hd_png(207, L"SaturnOrbsHD.png", 2048, 1024);
        has_grey_orbs = hd_orbs != NULL;
        if (!hd_orbs) hd_orbs = load_hd_png(207, L"SaturnOrbsHD.png", 2048, 768);
        tried_orbs = 1;
    }
    return hd_orbs != NULL;
}

void pal_hd_orb(u32 *out, int cell, int x, int y, int size, int grey)
{
    if (grey && has_grey_orbs) {
        if (cell >= 8 && cell < 15) cell = 22 + cell - 8;
        grey = 0;
    }
    const u32 *tile = hd_orbs + (cell / 8) * 256 * 2048 + (cell % 8) * 256;
    int left = (x - (size - 1) / 2) * MENU_HD_SCALE;
    int top = (y - (size - 1) / 2) * MENU_HD_SCALE;
    int span = size * MENU_HD_SCALE, stride = SCENE_W * MENU_HD_SCALE;
    for (int j = scene_max(0, -top); j < scene_min(span, SCENE_H * MENU_HD_SCALE - top); ++j) {
        int v = ((2*j+1)*128*256/span)-128;
        const u32 *row = tile + (v >> 8) * 2048;
        int fy = v & 255;
        for (int i = scene_max(0, 5*MENU_HD_SCALE-left); i < scene_min(span, 325*MENU_HD_SCALE-left); ++i) {
            int u = ((2*i+1)*128*256/span)-128;
            const u32 *p = row + (u >> 8);
            int fx = u & 255, dx = (u >> 8) < 255, dy = (v >> 8) < 255 ? 2048 : 0;
            u32 c[4] = {p[0],p[dx],p[dy],p[dy+dx]};
            unsigned w[4] = {(256-fx)*(256-fy),fx*(256-fy),(256-fx)*fy,fx*fy};
            u32 *dst = &out[(top+j)*stride+left+i];
            unsigned a = 0, r = 0, g = 0, b = 0;
            for (int k=0;k<4;++k) {
                unsigned aw = (c[k]>>24)*w[k];
                a += aw; r += aw*((c[k]>>16)&255); g += aw*((c[k]>>8)&255); b += aw*(c[k]&255);
            }
            if (a) {
                if (grey) r = g = b = (r >> 2) + (g >> 1) + (b >> 2);
                unsigned full = 255u*65536u, inv = full-a;
                *dst = ((r+inv*((*dst>>16)&255))/full)<<16 |
                       ((g+inv*((*dst>>8)&255))/full)<<8 | (b+inv*(*dst&255))/full;
            }
        }
    }
}

/* Coverage of the two inks in the PAL LCD glyphs, relative to the cyan LCD. */
static int lcd_coverage(const u16 *src, int w, int h, int x, int y)
{
    if ((unsigned)x >= (unsigned)w || (unsigned)y >= (unsigned)h) return 0;
    unsigned p = src[y*w+x];
    return !p ? 0 : (p == 0x8000 || p == 0xa11f || p == 0xa520 || p == 0x80c5 || p == 0xa402) ? 255 : 128;
}

static u32 *lcd_tiles[PAL_COUNT - PAL_TRACK];
int pal_has_editors(void) { return pal_sprites[PAL_SETTINGS_STRIPE].pixels != NULL; }

void pal_lcd_sprite(u32 *hd, int id, int x, int y)
{
    if (!hd) {
        pal_sprite(id, x, y, 0, 0);
        return;
    }
    const int scale = MENU_HD_SCALE;
    int w = pal_sprites[id].width, h = pal_sprites[id].height;
    u32 **tile = &lcd_tiles[id - PAL_TRACK];
    if (!*tile) {
        *tile = malloc(w*h*scale*scale*sizeof **tile);
        if (!*tile) {
            pal_sprite(id, x, y, 0, 0);
            return;
        }
        const u16 *src = pal_sprites[id].pixels;
        for (int j = 0; j < h*scale; ++j)
            for (int i = 0; i < w*scale; ++i) {
                /* Interpolate the original ink mask at HD pixel centres. Keep
                   the antialiased transition to about one output pixel. */
                int u = 2*i+1-scale, v = 2*j+1-scale;
                int sx = (u+2*scale)/(2*scale)-1, sy = (v+2*scale)/(2*scale)-1;
                int fx = u-sx*2*scale, fy = v-sy*2*scale;
                int tl = lcd_coverage(src,w,h,sx,sy), tr = lcd_coverage(src,w,h,sx+1,sy);
                int bl = lcd_coverage(src,w,h,sx,sy+1), br = lcd_coverage(src,w,h,sx+1,sy+1);
                int step = 2*scale;
                int coverage = ((tl*(step-fx)+tr*fx)*(step-fy) +
                                (bl*(step-fx)+br*fx)*fy)/(step*step);
                /* Carry one-pixel diagonal strokes across touching corners. */
                if (tl == br && tr == bl && tl != tr) {
                    int diagonal = tl > tr ? abs(fx-fy) : abs(step-fx-fy);
                    coverage = scene_max(tl,tr) - abs(tl-tr)*diagonal/step;
                }
                unsigned alpha = scene_min(255,scene_max(0,(coverage-128)*3+128));
                u32 ink = id >= PAL_LCD_PURPLE ? 0x100048u : id >= PAL_LCD_YELLOW ? 0x283000u : 0x004848u;
                if (id >= PAL_TIME_CAPTION) {
                    ink = 0;
                    for (int j1=scene_max(0,sy); j1<=scene_min(h-1,sy+1); ++j1)
                        for (int i1=scene_max(0,sx); i1<=scene_min(w-1,sx+1); ++i1)
                            if (src[j1*w+i1]==0xa11f) ink=0xf84040u;
                }
                (*tile)[j*w*scale+i] = alpha << 24 | ink;
            }
    }
    pal_blend_hd(hd, *tile, w*scale, h*scale, x*scale, y*scale);
}

void pal_close_hd_art(void)
{
    for (size_t i = 0; i < sizeof lcd_tiles / sizeof *lcd_tiles; ++i) {
        free(lcd_tiles[i]);
        lcd_tiles[i] = NULL;
    }
    free(hd_orbs); hd_orbs=NULL; tried_orbs=0;
    free(hd_art);
    free(hd_metal);
    free(hd_sega);
    free(hd_hud_header);
    free(hd_hud_hull);
    hd_art = hd_metal = hd_sega = hd_hud_header = hd_hud_hull = NULL;
    tried_hd=0;
}
