#include "gba.h"

#include <string.h>

enum { NONE = 0xffff, OBJ = 4, BACKDROP = 5 };
typedef struct Pixel {
    unsigned color, layer, order, semi;
} Pixel;

static unsigned tile_pixel(const uint8_t *vram, unsigned base, unsigned x, unsigned y, unsigned wide)
{
    if (wide) return vram[base + y * 8 + x];
    return (vram[base + y * 4 + x / 2] >> ((x & 1u) * 4)) & 15u;
}

static unsigned text_bg(const GbaLine *l, unsigned bg, unsigned cnt, unsigned x, unsigned y)
{
    unsigned tx, ty, block, entry, index, depth = (cnt >> 7) & 1u;
    unsigned mosaic = gba_le16(l->io + 0x4c);
    if (cnt & 0x40) {
        x -= x % ((mosaic & 15u) + 1);
        y -= y % (((mosaic >> 4) & 15u) + 1);
    }
    x = (x + gba_le16(l->io + 0x10 + bg * 4)) & (cnt & 0x4000 ? 511u : 255u);
    y = (y + gba_le16(l->io + 0x12 + bg * 4)) & (cnt & 0x8000 ? 511u : 255u);
    tx = x / 8;
    ty = y / 8;
    block = tx / 32 + (ty / 32) * (cnt & 0x4000 ? 2u : 1u);
    entry = gba_le16(l->vram + ((((cnt >> 8) & 31u) * 2048 + block * 2048 +
                                  (ty % 32 * 32 + tx % 32) * 2) & 0xffff));
    if (entry & 0x400) x ^= 7;
    if (entry & 0x800) y ^= 7;
    index = ((cnt >> 2) & 3u) * 0x4000 + (entry & 1023u) * (32u << depth);
    if (index >= 0x10000) return NONE;
    index = tile_pixel(l->vram, index, x & 7u, y & 7u, depth);
    if (!index) return NONE;
    if (!depth) index += (entry >> 12) * 16;
    return gba_le16(l->pram + index * 2) & 0x7fff;
}

static unsigned affine_bg(const GbaLine *l, unsigned bg, unsigned cnt, unsigned mode, unsigned dc, unsigned x)
{
    const uint8_t *a = l->io + 0x20 + (bg - 2) * 16;
    int u, v;
    unsigned off, index;
    if (cnt & 0x40) x -= x % ((l->io[0x4c] & 15u) + 1);
    u = gba_sign28((uint32_t)(l->origin[bg - 2][0] + (int16_t)gba_le16(a) * (int)x)) >> 8;
    v = gba_sign28((uint32_t)(l->origin[bg - 2][1] + (int16_t)gba_le16(a + 4) * (int)x)) >> 8;
    if (mode < 3) {
        int size = 128 << (cnt >> 14);
        if (cnt & 0x2000) {
            u &= size - 1;
            v &= size - 1;
        } else if (u < 0 || v < 0 || u >= size || v >= size) {
            return NONE;
        }
        off = ((cnt >> 8) & 31u) * 2048 + (unsigned)((v / 8) * (size / 8) + u / 8);
        index = l->vram[off & 0xffff];
        off = ((cnt >> 2) & 3u) * 0x4000 + index * 64;
        index = tile_pixel(l->vram, off, (unsigned)u & 7u, (unsigned)v & 7u, 1);
        return index ? gba_le16(l->pram + index * 2) & 0x7fff : NONE;
    } else {
        int w = mode == 5 ? 160 : GBA_W, h = mode == 5 ? 128 : GBA_H;
        if (u < 0 || v < 0 || u >= w || v >= h) return NONE;
        off = mode != 3 && (dc & 0x10) ? 0xa000u : 0u;
        index = (unsigned)(v * w + u);
        if (mode != 4) return gba_le16(l->vram + off + index * 2) & 0x7fff;
        index = l->vram[off + index];
        return index ? gba_le16(l->pram + index * 2) & 0x7fff : NONE;
    }
}

typedef struct Object {
    int x, y, w, h, draw_w, draw_h;
    int pa, pb, pc, pd;
    unsigned a0, a1, a2, wide, tile, stride;
} Object;

static unsigned object_index(const GbaLine *l, const Object *o, int dx, int dy, unsigned mode)
{
    unsigned tile;
    int x, y;
    if (o->a0 & 0x100) {
        dx -= o->draw_w / 2;
        dy -= o->draw_h / 2;
        x = ((o->pa * dx + o->pb * dy) >> 8) + o->w / 2;
        y = ((o->pc * dx + o->pd * dy) >> 8) + o->h / 2;
    } else {
        x = o->a1 & 0x1000 ? o->w - 1 - dx : dx;
        y = o->a1 & 0x2000 ? o->h - 1 - dy : dy;
    }
    if (x < 0 || x >= o->w || y < 0 || y >= o->h) return 0;
    tile = (o->tile + (unsigned)(y / 8) * o->stride + ((unsigned)(x / 8) << o->wide)) & 1023u;
    if (mode >= 3 && tile < 512) return 0;
    if (o->wide) {
        unsigned offset = (tile * 32 + ((unsigned)y & 7u) * 8 + ((unsigned)x & 7u)) & 0x7fffu;
        return l->vram[0x10000 + offset];
    }
    return tile_pixel(l->vram, 0x10000 + tile * 32, (unsigned)x & 7u, (unsigned)y & 7u, 0);
}

static void object_row(const GbaLine *l, unsigned y, unsigned dc, Pixel *pixels, uint8_t *window)
{
    static const int widths[3][4] = {{8,16,32,64}, {16,32,32,64}, {8,8,16,32}};
    static const int heights[3][4] = {{8,16,32,64}, {8,8,16,32}, {16,32,32,64}};
    int budget = dc & 32 ? 954 : 1210;
    unsigned mx = (l->io[0x4d] & 15u) + 1, my = (l->io[0x4d] >> 4) + 1u;
    for (unsigned i = 0; i < 128 && budget > 0; ++i) {
        const uint8_t *attr = l->oam + i * 8;
        Object o = {0};
        unsigned shape, size, type;
        int dy, limit, affine;
        o.a0 = gba_le16(attr);
        o.a1 = gba_le16(attr + 2);
        o.a2 = gba_le16(attr + 4);
        shape = o.a0 >> 14;
        size = o.a1 >> 14;
        type = (o.a0 >> 10) & 3u;
        affine = (o.a0 & 0x100) != 0;
        if (shape == 3 || type == 3 || (!affine && (o.a0 & 0x200))) continue;
        o.w = widths[shape][size];
        o.h = heights[shape][size];
        o.draw_w = o.a0 & 0x200 ? o.w * 2 : o.w;
        o.draw_h = o.a0 & 0x200 ? o.h * 2 : o.h;
        o.x = (int)(o.a1 & 511u);
        if (o.x >= 256) o.x -= 512;
        o.y = (int)(o.a0 & 255u);
        dy = ((int)y - o.y) & 255;
        if (dy >= o.draw_h) continue;
        if (affine) budget -= 10;
        limit = budget / (affine ? 2 : 1);
        if (limit > o.draw_w) limit = o.draw_w;
        budget -= o.draw_w * (affine ? 2 : 1);
        if (o.a0 & 0x1000) {
            dy -= (int)(y % my);
            if (dy < 0) dy = 0;
        }
        if (affine) {
            const uint8_t *m = l->oam + ((o.a1 >> 9) & 31u) * 32 + 6;
            o.pa = (int16_t)gba_le16(m);
            o.pb = (int16_t)gba_le16(m + 8);
            o.pc = (int16_t)gba_le16(m + 16);
            o.pd = (int16_t)gba_le16(m + 24);
        }
        o.wide = (o.a0 >> 13) & 1u;
        o.tile = o.a2 & 1023u;
        o.stride = dc & 0x40 ? (unsigned)(o.w / 8) << o.wide : 32u;
        if (!(dc & 0x40) && o.wide) o.tile &= ~1u;
        for (int dx = 0; dx < limit; ++dx) {
            int x = o.x + dx, sample = dx;
            unsigned index;
            if (x < 0 || x >= GBA_W) continue;
            if (o.a0 & 0x1000) {
                sample -= x % (int)mx;
                if (sample < 0) sample = 0;
            }
            index = object_index(l, &o, sample, dy, dc & 7u);
            if (!index) continue;
            if (type == 2) {
                window[x] = 1;
            } else if (pixels[x].color == NONE) {
                if (!o.wide) index += (o.a2 >> 12) * 16;
                pixels[x].color = gba_le16(l->pram + 512 + index * 2) & 0x7fff;
                pixels[x].layer = OBJ;
                pixels[x].order = (o.a2 >> 10 & 3u) * 8;
                pixels[x].semi = type == 1;
            }
        }
    }
}

static int inside(unsigned v, unsigned bounds)
{
    unsigned first = bounds >> 8, end = bounds & 255u;
    return first <= end ? v >= first && v < end : v >= first || v < end;
}

static unsigned window_mask(const GbaLine *l, unsigned dc, unsigned x, unsigned y, unsigned obj)
{
    if (!(dc & 0xe000)) return 63;
    if ((dc & 0x2000) && inside(x, gba_le16(l->io + 0x40)) && inside(y, gba_le16(l->io + 0x44)))
        return l->io[0x48];
    if ((dc & 0x4000) && inside(x, gba_le16(l->io + 0x42)) && inside(y, gba_le16(l->io + 0x46)))
        return l->io[0x49];
    return l->io[(dc & 0x8000) && obj ? 0x4b : 0x4a];
}

static unsigned min_u(unsigned a, unsigned b)
{
    return a < b ? a : b;
}

static unsigned effect(const GbaLine *l, unsigned mask, Pixel top, Pixel second, unsigned plant)
{
    unsigned control = gba_le16(l->io + 0x50), mode = (control >> 6) & 3u;
    unsigned first = (control >> top.layer) & 1u;
    unsigned alpha = (top.semi || (mode == 1 && first)) &&
                     second.color != NONE && (control & (0x100u << second.layer));
    unsigned a = min_u(l->io[0x52] & 31u, 16), b = min_u(l->io[0x53] & 31u, 16);
    unsigned fade = min_u(l->io[0x54] & 31u, 16), color = 0;
    if ((!(mask & 32) && !top.semi) || plant == 2) return top.color;
    for (unsigned s = 0; s < 15; s += 5) {
        unsigned v = (top.color >> s) & 31u;
        if (alpha) v = min_u(31, (v * a + ((second.color >> s) & 31u) * b) >> 4);
        else if ((mask & 32) && first && mode == 2) v += ((31 - v) * fade) >> 4;
        else if ((mask & 32) && first && mode == 3) v -= (v * fade) >> 4;
        color |= v << s;
    }
    return color;
}

static uint32_t rgba8(unsigned color)
{
    unsigned r = color & 31u, g = color >> 5 & 31u, b = color >> 10 & 31u;
    r = (r << 3) | (r >> 2);
    g = (g << 3) | (g >> 2);
    b = (b << 3) | (b >> 2);
    return 0xff000000u | (b << 16) | (g << 8) | r;
}

static void insert(Pixel p, Pixel *top, Pixel *second)
{
    if (p.order < top->order) {
        *second = *top;
        *top = p;
    } else if (p.order < second->order) {
        *second = p;
    }
}

void gba_ppu_line(const GbaLine *l, unsigned y, uint32_t rgba[GBA_W], unsigned plant)
{
    static const unsigned backgrounds[8] = {15, 7, 12, 4, 4, 4, 0, 0};
    Pixel objects[GBA_W];
    uint8_t window[GBA_W] = {0};
    unsigned dc = gba_le16(l->io), mode = dc & 7u;
    unsigned enabled = (dc >> 8) & backgrounds[mode];
    unsigned cnt[4];
    Pixel backdrop = {gba_le16(l->pram) & 0x7fff, BACKDROP, 32, 0};
    if (dc & 0x80) {
        for (unsigned x = 0; x < GBA_W; ++x) rgba[x] = 0xffffffffu;
        return;
    }
    for (unsigned bg = 0; bg < 4; ++bg) cnt[bg] = gba_le16(l->io + 8 + bg * 2);
    for (unsigned x = 0; x < GBA_W; ++x) objects[x].color = NONE;
    if (dc & 0x1000) object_row(l, y, dc, objects, window);
    for (unsigned x = 0; x < GBA_W; ++x) {
        unsigned mask = plant == 1 ? 63u : window_mask(l, dc, x, y, window[x]);
        Pixel top = backdrop, second = {NONE, BACKDROP, 33, 0};
        if ((mask & 16) && objects[x].color != NONE) insert(objects[x], &top, &second);
        for (unsigned bg = 0; bg < 4; ++bg) {
            Pixel p;
            if (!(mask & enabled & (1u << bg))) continue;
            p.color = (mode == 0 || (mode == 1 && bg < 2)) ?
                      text_bg(l, bg, cnt[bg], x, y) : affine_bg(l, bg, cnt[bg], mode, dc, x);
            if (p.color == NONE) continue;
            p.layer = bg;
            p.order = (cnt[bg] & 3u) * 8 + bg + 1;
            p.semi = 0;
            insert(p, &top, &second);
        }
        rgba[x] = rgba8(effect(l, mask, top, second, plant));
    }
}
