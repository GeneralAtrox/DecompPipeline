/* Offline-decoded PAL materials. Decompress once and draw directly into the scene DIB. */
#include <windows.h>
#include <compressapi.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include "pal_assets.h"
#include "scene.h"
#pragma comment(lib, "cabinet.lib")

PalSprite pal_sprites[PAL_COUNT];
static const PalBootAudio *boot_audio;
static int tried;
static const s16 *panel_samples[6];
static u32 panel_frames[6];
const u16 *pal_font;
const u8 *pal_editor_rom;
static const char *editor_strings[6][78];
const char *pal_editor_string(int language, int id)
{
    return editor_strings[language][id];
}

unsigned char pal_advance[95];
static u32 sky_colors[110];
static const u8 *sky_tiles;

static int unpack(const unsigned char *src, size_t bytes)
{
    if (bytes <= 12 || (memcmp(src, "SATPAL08", 8) && memcmp(src, "SATPAL09", 8) && memcmp(src, "SATPAL10", 8)))
        return 0;
    u32 size;
    memcpy(&size, src + 8, sizeof size);
    if (size < PAL_BOOT_SAMPLES * 2 || size > 3u*1024u*1024u)
        return 0;
    unsigned char *raw = malloc(size);
    if (!raw)
        return 0;
    DECOMPRESSOR_HANDLE decoder;
    SIZE_T actual = 0;
    if (CreateDecompressor(COMPRESS_ALGORITHM_XPRESS_HUFF, NULL, &decoder)) {
        if (!Decompress(decoder, src + 12, bytes - 12, raw, size, &actual))
            actual = 0;
        CloseDecompressor(decoder);
    }
    size_t off = 0;
    if (actual != size)
        goto invalid;
    int sprite_count = src[6] == '1' ? PAL_COUNT : src[7] == '9' ? PAL_LCD_WORDS : PAL_RESET_PANEL;
    for (int i = 0; i < sprite_count; ++i) {
        if (size - off < 4)
            goto invalid;
        const u16 *entry = (const u16 *)(raw + off);
        unsigned w = entry[0], h = entry[1];
        off += 4;
        if (!w || !h || w > 320 || h > 256 || w * h * 2 > size - off)
            goto invalid;
        pal_sprites[i].width = w;
        pal_sprites[i].height = h;
        pal_sprites[i].pixels = (const u16 *)(raw + off);
        off += w * h * 2;
    }
    if (src[6] == '1') {
        enum { chunk = 0xda68 - 0x94aa };
        static const unsigned table[] = {0xc7c8,0xcaec,0xd69c,0xced8,0xd2c0,0xaa88};
        if (size-off < chunk) goto invalid;
        pal_editor_rom = raw + off;
        for (int lang=0; lang<6; ++lang) {
            const u8 *word = pal_editor_rom + (table[lang]-0x94aa);
            for (int i=0; i<78; ++i) {
                const u8 *end = memchr(word,0,(size_t)(pal_editor_rom+chunk-word));
                if (!end) goto invalid;
                editor_strings[lang][i] = (const char *)word;
                word = end+1;
            }
        }
        off += chunk;
    }
    if (size - off < 95 * 16 * sizeof *pal_font)
        goto invalid;
    pal_font = (const u16 *)(raw + off);
    off += 95 * 16 * sizeof *pal_font;
    for (int i = 0; i < 95; ++i) {
        unsigned bits = 0;
        for (int row = 0; row < 16; ++row)
            bits |= pal_font[i * 16 + row];
        unsigned width = 16;
        while (width && !(bits & 1)) {
            --width;
            bits >>= 1;
        }
        pal_advance[i] = (unsigned char)(i == 0 ? 6 : width + 1);
    }
    if (size - off < sizeof *boot_audio + sizeof sky_colors + 512 * 512)
        goto invalid;
    for (int i = 0; i < 110; ++i) {
        const u8 *c = raw + off + i * 4;
        sky_colors[i] = (u32)c[3] << 16 | (u32)c[2] << 8 | c[1];
    }
    off += sizeof sky_colors;
    sky_tiles = raw + off;
    for (size_t i = 0; i < 512 * 512; ++i)
        if (sky_tiles[i] >= 110)
            goto invalid;
    off += 512 * 512;
    size_t ship_offset = off + sizeof *boot_audio;
    u32 ship_size;
    if (size - ship_offset < sizeof ship_size)
        goto invalid;
    memcpy(&ship_size, raw + ship_offset, 4);
    ship_offset += 4;
    if (ship_size > size - ship_offset || !pal_ship_load(raw + ship_offset, ship_size))
        goto invalid;
    size_t scene_offset = ship_offset + ship_size;
    size_t scene_size = size - scene_offset;
    static const char tags[][5] = {"PSEQ", "GSEQ", "USEQ"};
    for (int first = 4; first >= 0; first -= 2) {
        const u8 *end = raw + scene_offset + scene_size;
        if (scene_size < 12 || memcmp(end - 12, tags[first/2], 4)) continue;
        u32 frames[2];
        memcpy(frames, end - 8, sizeof frames);
        if (!frames[0] || !frames[1] || frames[0] > 110250 || frames[1] > 110250) goto invalid;
        size_t cue_bytes = 4u * (frames[0] + frames[1]);
        if (cue_bytes > scene_size - 12) goto invalid;
        scene_size -= cue_bytes + 12;
        /* Expand the stereo channel deltas in the pack once. Clicks then
           borrow these immutable samples for the lifetime of the player. */
        s16 *pcm=(s16 *)(raw+scene_offset+scene_size);
        for (int clip=0;clip<2;++clip) {
            panel_samples[first+clip]=pcm;
            u16 value[2]={0,0};
            for (u32 i=0;i<2*frames[clip];++i) {
                value[i&1]+=(u16)*pcm;
                *pcm++=(s16)value[i&1];
            }
        }
        memcpy(panel_frames + first, frames, sizeof frames);
    }
    if (!pal_intro_load(raw + scene_offset, scene_size))
        goto invalid;
    boot_audio = (const PalBootAudio *)(raw + off);
    return 1;
invalid:
    free(raw);
    return 0;
}
int pal_available(void)
{
    if (tried)
        return boot_audio != NULL;
    tried = 1;
    HMODULE exe = GetModuleHandleW(NULL);
    HRSRC r = FindResourceW(exe, MAKEINTRESOURCEW(201), MAKEINTRESOURCEW(10));
    if (r) {
        const void *p = LockResource(LoadResource(exe, r));
        return p && unpack(p, SizeofResource(exe, r));
    }
    wchar_t path[32768];
    DWORD len = GetModuleFileNameW(NULL, path, 32768);
    if (!len || len >= 32768)
        return 0;
    wchar_t *name = wcsrchr(path, L'\\');
    if (!name || wcscpy_s(name + 1, 32768 - (size_t)(name + 1 - path), L"SaturnPAL.dat"))
        return 0;
    FILE *file = _wfopen(path, L"rb");
    if (!file)
        return 0;
    fseek(file, 0, SEEK_END);
    long bytes = ftell(file);
    rewind(file);
    if (bytes > 12 && bytes < 2500000) {
        unsigned char *data = malloc((size_t)bytes);
        if (data && fread(data, 1, (size_t)bytes, file) == (size_t)bytes)
            unpack(data, (size_t)bytes);
        free(data);
    }
    fclose(file);
    return boot_audio != NULL;
}
const PalBootAudio *pal_boot_audio(void) { return pal_available() ? boot_audio : NULL; }
unsigned pal_panel_frames(int show) { return pal_available() ? panel_frames[show] : 0; }

const s16 *pal_panel_pcm(int sequence) { return panel_samples[sequence]; }

/* VDP2 mixes NBG1 and NBG0 before applying the top layer's color offset. */
static u16 layer_pixel(int id, int x, int y)
{
    if ((unsigned)x >= pal_sprites[id].width || (unsigned)y >= pal_sprites[id].height)
        return 0;
    return pal_sprites[id].pixels[y * pal_sprites[id].width + x];
}

void pal_flash(int frame)
{
    static const short offset[] = {0,   -61, -44, -27, -11, 5,   21,  37,  53,  68,  83,  98,
                                   112, 126, 140, 153, 166, 179, 191, 203, 215, 227, 238, 249};
    if (frame < 286) {
        int w = (frame - 280) / 2 * 6;
        if (w == 0)
            return;
        u32 *pixels = scene_draw_pixels();
        for (int y = 0; y < SCENE_H; ++y)
            for (int x = 5; x < 325; ++x) {
                u32 *d = pixels + y * SCENE_W + x;
                unsigned b = layer_pixel(PAL_SILVER, x - 85, y - 30), rgb = 0;
                for (int c = 0; c < 3; ++c, b >>= 5) {
                    int shift = 16 - 8 * c;
                    rgb |= ((((*d >> shift) & 255) * (32 - w) + (b & 31) * 8 * w) >> 5) << shift;
                }
                *d = rgb;
            }
        return;
    }
    int bias = offset[frame - 286];
    /* On the layer switch the first two scanlines still use the flare planes. */
    int height = frame == 309 ? 2 : SCENE_H;
    if (frame != 309)
        scene_clear(0);
    u32 *out = scene_draw_pixels();
    for (int y = 0; y < height; ++y) {
        for (int x = 5; x < 325; ++x) {
            unsigned a = frame == 286 ? 0 : layer_pixel(PAL_FLARE, x - 37, y + 40);
            unsigned b = layer_pixel(PAL_SILVER, x - 85, y - 30);
            u32 pixel = 0;
            for (int c = 0; c < 3; ++c, a >>= 5, b >>= 5) {
                int value = (a & 31) * 8;
                if (b)
                    value = ((b & 31) * 8 * 18 + value * 14) / 32 + (frame >= 291 ? bias : 0);
                else
                    value += bias;
                pixel |= (u32)scene_min(255, scene_max(0, value)) << (16 - 8 * c);
            }
            out[y * SCENE_W + x] = pixel;
        }
    }
}

/* RBG0 register units are 1/1024 of a pixel. The PAL player rotates around
   (160,128), with a (48,96) offset into the repeating space texture. */
void pal_space(float angle)
{
    int a = (int)floorf(1024 * cosf(angle)), b = (int)floorf(-1024 * sinf(angle));
    int c = (int)floorf(1024 * sinf(angle)), d = a;
    int dx = a * 1023 >> 10, dy = c * 1023 >> 10;
    u32 *out = scene_draw_pixels();
    for (int y = 0; y < SCENE_H; ++y) {
        int sy = 2 + y * 1023 - 128 * 1024;
        int sx = 2 - 160 * 1024;
        int u = 208 * 1024 + ((a * sx + b * sy) >> 10);
        int v = 224 * 1024 + ((c * sx + d * sy) >> 10);
        u32 *row = out + y * SCENE_W + 5;
        for (int x = 0; x < 320; ++x, u += dx, v += dy)
            row[x] = sky_colors[sky_tiles[((v >> 10) & 511) * 512 + ((u >> 10) & 511)]];
    }
}

static u32 mix16(u32 a, u32 b, unsigned f)
{
    unsigned rb = (a & 0xff00ff) * (16 - f) + (b & 0xff00ff) * f;
    unsigned g = (a & 0xff00) * (16 - f) + (b & 0xff00) * f;
    return ((rb >> 4) & 0xff00ff) | ((g >> 4) & 0xff00);
}

void pal_space_hd(float angle, u32 *out)
{
    const int scale = MENU_HD_SCALE;
    int a = (int)floorf(1024 * cosf(angle)), b = (int)floorf(-1024 * sinf(angle));
    int c = (int)floorf(1024 * sinf(angle)), d = a;
    int dx = a * 1023 >> 10, dy = c * 1023 >> 10;
    for (int y = 0; y < SCENE_H * scale; ++y) {
        int sy = 2 * scale + y * 1023 - 128 * 1024 * scale;
        int sx = (2 - 160 * 1024) * scale;
        int u = 208 * 4096 + ((a * sx + b * sy) >> 10);
        int v = 224 * 4096 + ((c * sx + d * sy) >> 10);
        u32 *row = out + (y * SCENE_W + 5) * scale;
        for (int x = 0; x < 320 * scale; ++x, u += dx, v += dy) {
            unsigned ix = (u >> 12) & 511, iy = (v >> 12) & 511, nx = (ix + 1) & 511;
            const u8 *top = sky_tiles + 512 * iy, *bottom = sky_tiles + 512 * ((iy + 1) & 511);
            unsigned fx = (u >> 8) & 15, fy = (v >> 8) & 15;
            u32 upper = mix16(sky_colors[top[ix]], sky_colors[top[nx]], fx);
            u32 lower = mix16(sky_colors[bottom[ix]], sky_colors[bottom[nx]], fx);
            row[x] = mix16(upper, lower, fy);
        }
        memset(row - 5 * scale, 0, 5 * scale * sizeof *row);
        memset(row + 320 * scale, 0, 5 * scale * sizeof *row);
    }
}

// The Saturn traverses a distorted sprite between two opposite edges.
// Each step samples one texture row across the line joining those edges.
void pal_quad(u32 *out, int scale, const int xy[8], const u16 *tex, int w, int h, u16 solid, int shade, int offset)
{
    int left = 5 * scale, right = 325 * scale, height = SCENE_H * scale, stride = SCENE_W * scale;
    int ux = xy[6] - xy[0], uy = xy[7] - xy[1], vx = xy[4] - xy[2], vy = xy[5] - xy[3];
    int rows = scene_max(1, scene_max(scene_max(abs(ux), abs(uy)), scene_max(abs(vx), abs(vy))));
    if (tex && rows < h - 1)
        rows = h - 1;
    int dr = ((shade & 31) - 16) * 8, dg = (((shade >> 5) & 31) - 16) * 8;
    int db = (((shade >> 10) & 31) - 16) * 8;
    for (int i = 0; i <= rows; ++i) {
        int ax = xy[0] + (ux * i) / rows, ay = xy[1] + (uy * i) / rows;
        int bx = xy[2] + (vx * i) / rows, by = xy[3] + (vy * i) / rows;
        if (scene_max(ax, bx) < left || scene_min(ax, bx) >= right || scene_max(ay, by) < 0 || scene_min(ay, by) >= height)
            continue;
        int dx = bx - ax, dy = by - ay, cols = scene_max(1, scene_max(abs(dx), abs(dy)));
        const u16 *row = tex ? tex + w * scene_min(h - 1, (i * h) / (rows + 1)) : NULL;
        int last_x = ax, last_y = ay;
        for (int j = 0; j <= cols; ++j) {
            int x = ax + dx * j / cols, y = ay + dy * j / cols;
            int prev_x = last_x, prev_y = last_y;
            last_x = x;
            last_y = y;
            if (x < left || x >= right || (unsigned)y >= (unsigned)height)
                continue;
            unsigned pixel = row ? row[scene_min(w - 1, j * w / (cols + 1))] : solid;
            if (!pixel)
                continue;
            int r = scene_min(248, scene_max(0, (int)(pixel & 31) * 8 + dr)) + offset;
            int g = scene_min(248, scene_max(0, (int)(pixel >> 5 & 31) * 8 + dg)) + offset;
            int b = scene_min(248, scene_max(0, (int)(pixel >> 10 & 31) * 8 + db)) + offset;
            u32 color =
                (u32)scene_min(255, scene_max(0, r)) << 16 | (u32)scene_min(255, scene_max(0, g)) << 8 | (u32)scene_min(255, scene_max(0, b));
            out[y * stride + x] = color;
            if (x != prev_x && y != prev_y) {
                int extra_x = (x > prev_x) == (y > prev_y) ? prev_x : x;
                int extra_y = extra_x == x ? prev_y : y;
                if (extra_x >= left && extra_x < right && (unsigned)extra_y < (unsigned)height)
                    out[extra_y * stride + extra_x] = color;
            }
        }
    }
}
