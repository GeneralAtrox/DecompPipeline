#include <math.h>
#include <stdlib.h>
#include "pal_assets.h"
#include "scene.h"

static unsigned channel(unsigned c, int offset)
{
    int value = (int)((c & 31) << 3) + offset;
    return value < 0 ? 0u : value > 255 ? 255u : (unsigned)value;
}
void pal_sprite(int id, int x, int y, int mirror, int offset)
{
    if (!pal_boot_audio() || (unsigned)id >= PAL_COUNT)
        return;
    int w = (int)pal_sprites[id].width, h = (int)pal_sprites[id].height;
    u32 *dst = scene_draw_pixels();
    for (int row = scene_max(0, -y); row < scene_min(h, SCENE_H - y); ++row) {
        const u16 *src = pal_sprites[id].pixels + row * w;
        for (int col = scene_max(0, 5 - x); col < scene_min(w, 325 - x); ++col) {
            unsigned p = src[mirror ? w - col - 1 : col];
            if (p)
                dst[(row + y) * SCENE_W + x + col] =
                    channel(p, offset) << 16 | channel(p >> 5, offset) << 8 | channel(p >> 10, offset);
        }
    }
}

int pal_has_reset_panel(void)
{
    return pal_available() && pal_sprites[PAL_RESET_PANEL].pixels != NULL;
}

void pal_panel_quad(int id, const int xy[8])
{
    pal_quad(scene_draw_pixels(), 1, xy, pal_sprites[id].pixels, pal_sprites[id].width,
             pal_sprites[id].height, 0, 0x4210, 0);
}

/* The VDP1 centered zoom anchor rounds toward the upper-left on even sizes. */
void pal_button(int id, int x, int y, int size)
{
    if (size == 32) {
        pal_sprite(id, x - 15, y - 15, 0, 0);
        return;
    }
    const u16 *src = pal_sprites[id].pixels;
    u32 *out = scene_draw_pixels();
    x -= (size - 1) / 2;
    y -= (size - 1) / 2;
    for (int row = scene_max(0, -y); row < scene_min(size, SCENE_H - y); ++row)
        for (int col = scene_max(0, 5 - x); col < scene_min(size, 325 - x); ++col) {
            unsigned p = src[(row * 32 / size) * 32 + col * 32 / size];
            if (p) out[(y + row) * SCENE_W + x + col] = ((p & 31) << 19) | ((p & 992) << 6) | ((p >> 7) & 248);
        }
}

/* VDP1 half translucency averages the five-bit RGB channels independently. */
static u32 half_rgb(u32 a, u32 b) { return (((a & 0xf8f8f8u) + (b & 0xf8f8f8u)) >> 1) & 0xf8f8f8u; }
/* The PAL cursor advances two positions per display update. Its two orbits
   use 78 projected points, but the red head wraps on the 77th step. */
static const signed char cursor_orbit[2][78][2] = {
    {
        {-16,4}, {-17,5}, {-17,6}, {-18,7}, {-18,8}, {-18,9}, {-19,10}, {-19,11}, {-19,12}, {-19,13},
        {-18,14}, {-18,14}, {-18,14}, {-17,15}, {-16,15}, {-15,15}, {-14,15}, {-13,14}, {-12,14}, {-11,14},
        {-10,13}, {-9,13}, {-8,12}, {-6,11}, {-5,10}, {-3,9}, {-2,8}, {-1,7}, {0,6}, {1,5},
        {2,4}, {3,3}, {4,2}, {5,1}, {6,0}, {7,-1}, {8,-2}, {9,-3}, {10,-4}, {11,-6},
        {12,-7}, {13,-9}, {14,-11}, {14,-12}, {14,-13}, {15,-14}, {15,-15}, {15,-16}, {15,-17}, {14,-18},
        {14,-18}, {13,-19}, {12,-19}, {11,-19}, {10,-19}, {9,-18}, {8,-18}, {7,-18}, {6,-17}, {5,-17},
        {4,-16}, {3,-15}, {1,-14}, {0,-13}, {-2,-12}, {-3,-11}, {-4,-10}, {-5,-9}, {-6,-8}, {-7,-7},
        {-8,-6}, {-9,-5}, {-10,-4}, {-11,-3}, {-12,-2}, {-13,-1}, {-14,1}, {-15,2},
    },
    {
        {14,14}, {13,15}, {12,15}, {11,15}, {10,15}, {9,14}, {8,14}, {7,14}, {6,13}, {5,13},
        {4,12}, {2,11}, {1,10}, {-1,9}, {-2,8}, {-3,7}, {-4,6}, {-5,5}, {-6,4}, {-7,3},
        {-8,2}, {-9,1}, {-10,0}, {-11,-1}, {-12,-2}, {-13,-3}, {-14,-5}, {-15,-6}, {-16,-8}, {-17,-9},
        {-17,-10}, {-18,-11}, {-18,-12}, {-18,-13}, {-19,-14}, {-19,-15}, {-19,-16}, {-19,-17}, {-18,-18}, {-18,-18},
        {-17,-19}, {-16,-19}, {-15,-19}, {-14,-19}, {-13,-18}, {-12,-18}, {-11,-18}, {-10,-17}, {-9,-17}, {-8,-16},
        {-6,-15}, {-5,-14}, {-4,-13}, {-1,-11}, {0,-10}, {1,-9}, {2,-8}, {3,-7}, {4,-6}, {5,-5},
        {6,-4}, {7,-3}, {8,-2}, {10,1}, {11,2}, {12,4}, {13,5}, {13,6}, {14,7}, {14,8},
        {14,9}, {15,10}, {15,11}, {15,12}, {15,13}, {14,14}, {14,14}, {-2,-2},
    },
};

/* The six 8x5 PAL cursor pal_sprites have 5x5 circular footprints. All pixels
   at a given squared radius have the same colour. Zero is transparent. */
static const u32 cursor_ink[2][3][6] = {
    {
        {0xf8f8f8, 0xf8f8f8, 0xe0a8f8, 0, 0xb838f8, 0xa800f8},
        {0xf8f8f8, 0xe0a8f8, 0xb838f8, 0, 0, 0},
        {0xb838f8, 0xb838f8, 0, 0, 0, 0},
    },
    {
        {0xf8f8f8, 0xf8f8f8, 0xf8b8b8, 0, 0xf86878, 0xf82850},
        {0xf8f0f0, 0xf89898, 0xf85068, 0, 0, 0},
        {0xf85068, 0xf85068, 0, 0, 0, 0},
    },
};

void pal_cursor_at(u32 *pixels, int scale, int x, int y, unsigned tick, int front)
{
    for (int orbit = 0; orbit < 2; ++orbit) {
        int head = orbit ? (2 * (tick % 77) + 7) % 77 : 2 * (tick % 39);
        for (int age = 40; age >= 0; --age) {
            int phase = (head + 78 - age) % 78;
            int visible_in_front = orbit ? phase < 39 : phase >= 11 && phase < 50;
            if (visible_in_front != front)
                continue;
            const signed char *point = cursor_orbit[orbit][phase];
            const u32 *ink = cursor_ink[orbit][age == 0 ? 0 : age <= 20 ? 1 : 2];
            for (int row = 0; row < 5; ++row) {
                int py = y + point[1] + row;
                if ((unsigned)py >= SCENE_H)
                    continue;
                for (int col = 0; col < 5; ++col) {
                    int r = (row - 2) * (row - 2) + (col - 2) * (col - 2);
                    int px = x + point[0] + col;
                    if (r > 5 || !ink[r] || (unsigned)(px - 5) >= 320)
                        continue;
                    for (int sy=0; sy<scale; ++sy) for (int sx=0; sx<scale; ++sx) {
                    u32 *dst = pixels + (py*scale+sy)*SCENE_W*scale + px*scale+sx;
                    /* The transparent VDP1 surface shows the PAL sky through it.
                       Its RGB888 palette ends in seven, apart from black. */
                    int sky = !*dst || *dst == MENU_CLEAR || (*dst & 0x070707) == 0x070707;
                    *dst = age && !sky ? half_rgb(*dst, ink[r]) : ink[r];
                    }
                }
            }
        }
    }
}

/* PAL averages the shadow ink with the hull already visible at each pixel. */
void pal_shadow_row(u32 *hd, int spacing, int top, int middle)
{
    const u16 *src = pal_sprites[PAL_SHADOW].pixels;
    int width = middle ? 22 : 24, height = middle ? 15 : 16;
    int left = (middle ? 155 : 153) - spacing;
    if (!hd) {
        u32 *out = scene_draw_pixels();
        for (int j = 0; j < height; ++j)
            for (int i = 0; i < width; ++i) {
                unsigned p = src[(j*16/height)*24 + i*24/width];
                if (!p) continue;
                u32 ink = channel(p,0)<<16 | channel(p>>5,0)<<8 | channel(p>>10,0);
                for (int n = 0; n < 3; ++n) {
                    u32 *dst = out + (top+j)*SCENE_W + left+n*spacing+i;
                    *dst = half_rgb(*dst, ink);
                }
            }
        return;
    }

    /* Filter each fixed-size tile once, weighting ink by coverage at the rim. */
    static u32 tiles[2][24*16*MENU_HD_SCALE*MENU_HD_SCALE];
    static int ready[2];
    int w = width * MENU_HD_SCALE, h = height * MENU_HD_SCALE;
    if (!ready[middle]) {
        for (int j = 0; j < h; ++j) {
            int v = (2*j+1)*16*128/h - 128;
            for (int i = 0; i < w; ++i) {
                int u = (2*i+1)*24*128/w - 128;
                unsigned coverage = 0, r = 0, g = 0, b = 0;
                for (int k = 0; k < 4; ++k) {
                    int x = (u >> 8) + (k & 1), y = (v >> 8) + (k >> 1);
                    if ((unsigned)x >= 24 || (unsigned)y >= 16) continue;
                    unsigned p = src[y*24+x];
                    if (!p) continue;
                    unsigned weight = (k & 1 ? u & 255 : 256-(u & 255)) *
                                      (k & 2 ? v & 255 : 256-(v & 255));
                    coverage += weight;
                    r += weight*channel(p,0);
                    g += weight*channel(p>>5,0);
                    b += weight*channel(p>>10,0);
                }
                if (coverage)
                    tiles[middle][j*w+i] = ((coverage+256)/512)<<24 |
                                           (r/coverage)<<16 | (g/coverage)<<8 | b/coverage;
            }
        }
        ready[middle] = 1;
    }
    for (int n = 0; n < 3; ++n)
        pal_blend_hd(hd, tiles[middle], w, h, (left+n*spacing)*MENU_HD_SCALE, top*MENU_HD_SCALE);
}
/* Draw the system editor's ROM character stream (Latin-1 or Shift JIS).
   Return the pal_advance even when only measuring a label for its selection bar. */
int pal_editor_text(const char *text, int japanese, int x, int y, u32 color, int draw)
{
    const u8 *p = (const u8 *)text;
    int start = x;
    while (*p) {
        unsigned c = *p++;
        int bytes = 2, fixed = 0;
        const u8 *glyph;
        if (japanese && c >= 0xa1 && c <= 0xdf) {
            glyph = pal_editor_rom + (0xa698-0x94aa) + (c-0xa1)*16;
            bytes = 1; fixed = 8;
        } else if (japanese && c >= 0x80 && *p) {
            unsigned code = c*256 + *p++;
            int i = 0;
            while (i < 135 && (unsigned)(pal_editor_rom[2*i]*256+pal_editor_rom[2*i+1]) != code) ++i;
            if (i == 135) { x+=16; continue; }
            glyph = pal_editor_rom + (0x95b8-0x94aa) + i*32;
            fixed = 16;
        } else {
            if (c < 32 || (c>=127 && c<160)) c = '?';
            int index = c < 160 ? (int)c-32 : (int)c-64;
            glyph = pal_editor_rom + (0xafc8-0x94aa) + index*32;
        }
        unsigned used=0;
        for (int j=0; j<16; ++j) {
            unsigned row = glyph[j*bytes]<<8;
            if (bytes == 2) row |= glyph[j*2+1];
            used |= row;
            if (!draw || (unsigned)(y+j)>=SCENE_H) continue;
            for (int k=0; row; ++k,row=(row<<1)&65535)
                if ((row&32768) && (unsigned)(x+k-5)<320)
                    scene_draw_pixels()[(y+j)*SCENE_W+x+k] = color;
        }
        int width=16;
        while (used && !(used & 1)) { used >>= 1; --width; }
        x += fixed ? fixed : used ? width+1 : 6;
    }
    return x-start;
}
static void caption_plate(u32 *pixels, int scale, int center, int y, int width)
{
    int half = (width + 4) / 2;
    int left = scene_max(5, center - half) * scale;
    int right = scene_min(325, center + half + 1) * scale;
    for (int row = scene_max(0, y - 2) * scale; row < scene_min(SCENE_H, y + 19) * scale; ++row)
        for (int col = left; col < right; ++col) {
            u32 *dst = pixels + row * SCENE_W * scale + col;
            *dst = half_rgb(*dst, 0xf8f8f8);
        }
}

void pal_time_caption(u32 *hd, int language, int remaining, int y)
{
    int id = PAL_TIME_CAPTION + 2 * language + (remaining >= 2);
    int width = pal_sprites[id].width;
    caption_plate(hd ? hd : scene_draw_pixels(), hd ? MENU_HD_SCALE : 1, 165, y, width);
    pal_lcd_sprite(hd,id,165-width/2,y);
}
int pal_text(u32 *hd, const char *text, int center, int y, u32 color, int plate)
{
    if (!pal_boot_audio() || !*text)
        return 0;
    int width = 0;
    for (const unsigned char *p = (const unsigned char *)text; *p; ++p) {
        if (*p < 32 || *p > 126)
            return 0;
        width += pal_advance[*p - 32];
    }
    int x = center - width / 2;
    u32 *out = scene_draw_pixels();
    if (plate)
        caption_plate(hd ? hd : out, hd ? MENU_HD_SCALE : 1, center, y, width);
    /* The HD compositor smooths this same ink mask over the full-resolution plate. */
    for (; *text; ++text) {
        int c = (unsigned char)*text - 32;
        for (int row = scene_max(0, -y); row < scene_min(16, SCENE_H - y); ++row) {
            unsigned bits = pal_font[c * 16 + row];
            for (int col = 0; bits; ++col, bits = (bits << 1) & 65535)
                if ((bits & 32768) && (unsigned)(x + col - 5) < 320)
                    out[(y + row) * SCENE_W + x + col] = color;
        }
        x += pal_advance[c];
    }
    return 1;
}
