#include "gba.h"

#include <math.h>
#include <string.h>

typedef struct Output {
    Gba *g;
    uint32_t start, size;
    unsigned pending, halfwords;
} Output;

static void emit(Output *o, unsigned byte)
{
    uint32_t addr = o->start + o->size;
    if (!o->halfwords) gba_write8(o->g, addr, (uint8_t)byte);
    else if (o->size & 1u) gba_write16(o->g, addr - 1, (uint16_t)(o->pending | (byte << 8)));
    else o->pending = byte;
    ++o->size;
}

static void unpack(Gba *g, uint32_t src, uint32_t dst, unsigned type, unsigned vram)
{
    uint32_t hdr = gba_read32(g, src), length = hdr >> 8;
    Output out = {g, vram ? dst & ~1u : dst, 0, 0, vram};
    if ((hdr & 0xf0) != type) return;
    src += 4;
    while (out.size < length) {
        unsigned flags = gba_read8(g, src++);
        if (type == 0x10) {
            for (unsigned mask = 128; mask && out.size < length; mask >>= 1) {
                unsigned a = gba_read8(g, src++);
                if (flags & mask) {
                    unsigned b = gba_read8(g, src++);
                    unsigned count = (a >> 4) + 3, distance = ((a & 15u) << 8) + b + 1;
                    if (distance > out.size) return;
                    while (count-- && out.size < length) {
                        uint32_t from = out.size - distance;
                        unsigned byte = out.halfwords && (out.size & 1) && distance == 1 ?
                                        out.pending : gba_read8(g, out.start + from);
                        emit(&out, byte);
                    }
                } else {
                    emit(&out, a);
                }
            }
        } else {
            unsigned repeat = flags & 0x80u;
            unsigned count = (flags & 127u) + (repeat ? 3u : 1u);
            unsigned byte = repeat ? gba_read8(g, src++) : 0;
            while (count-- && out.size < length)
                emit(&out, repeat ? byte : gba_read8(g, src++));
        }
    }
    if (vram && (out.size & 1u))
        gba_write16(g, out.start + out.size - 1, (uint16_t)out.pending);
}

static void cpu_set(Gba *g, const uint32_t r[16], unsigned fast)
{
    unsigned count = r[2] & 0x1fffffu;
    unsigned fill = r[2] & (1u << 24);
    unsigned width = fast || (r[2] & (1u << 26)) ? 4u : 2u;
    uint32_t src = r[0] & ~(width - 1), dst = r[1] & ~(width - 1);
    uint32_t v = 0;
    if (src < 0x02000000u) return;
    if (fast) count = (count + 7) & ~7u;
    for (unsigned i = 0; i < count; ++i) {
        if (!i || !fill) {
            v = width == 4 ? gba_read32(g, src) : gba_read16(g, src);
            src += width;
        }
        if (width == 4) gba_write32(g, dst, v);
        else gba_write16(g, dst, (uint16_t)v);
        dst += width;
    }
}

static uint32_t sqrt32(uint32_t n)
{
    uint32_t root = 0;
    for (uint32_t bit = 1u << 30; bit; bit >>= 2) {
        uint32_t trial = root + bit;
        root >>= 1;
        if (n >= trial) {
            n -= trial;
            root += bit;
        }
    }
    return root;
}

static int32_t atan_bios(int32_t x)
{
    static const int32_t coefficients[] = {0xa9, 0x390, 0x91c, 0xfb6, 0x16aa, 0x2081, 0x3651, 0xa2f9};
    int32_t square = -((x * x) >> 14);
    int32_t result = coefficients[0];
    for (unsigned i = 1; i < sizeof coefficients / sizeof coefficients[0]; ++i)
        result = (int32_t)(((int64_t)result * square) >> 14) + coefficients[i];
    return (int32_t)(((int64_t)x * result) >> 16);
}

static unsigned atan2_bios(int x, int y)
{
    int abs_x = x < 0 ? -x : x, abs_y = y < 0 ? -y : y, angle;
    if (!y) return x < 0 ? 0x8000u : 0u;
    if (!x) return y < 0 ? 0xc000u : 0x4000u;
    if (abs_x >= abs_y)
        angle = (x < 0 ? 0x8000 : 0) + atan_bios(y * 0x4000 / x);
    else
        angle = (y < 0 ? 0xc000 : 0x4000) - atan_bios(x * 0x4000 / y);
    return (unsigned)angle & 0xffffu;
}

static void affinity(Gba *g, const uint32_t r[16], unsigned obj)
{
    uint32_t src = r[0], dst = r[1];
    unsigned stride = obj ? r[3] : 2;
    for (uint32_t n = 0; n < r[2]; ++n) {
        uint32_t p = src + (obj ? 0 : 12);
        int sx = (int16_t)gba_read16(g, p), sy = (int16_t)gba_read16(g, p + 2);
        unsigned index = gba_read16(g, p + 4) >> 8;
        double rad = index * (6.2831853071795864769 / 256);
        int sine = (int)(4096.0 * sin(rad)), cosine = (int)(4096.0 * cos(rad));
        int a = (sx * cosine) >> 12, b = -((sx * sine) >> 12);
        int c = (sy * sine) >> 12, d = (sy * cosine) >> 12;
        gba_write16(g, dst, (uint16_t)a);
        gba_write16(g, dst + stride, (uint16_t)b);
        gba_write16(g, dst + 2 * stride, (uint16_t)c);
        gba_write16(g, dst + 3 * stride, (uint16_t)d);
        if (!obj) {
            int x = (int16_t)gba_read16(g, src + 8), y = (int16_t)gba_read16(g, src + 10);
            gba_write32(g, dst + 8, gba_read32(g, src) - (uint32_t)(a * x + b * y));
            gba_write32(g, dst + 12, gba_read32(g, src + 4) - (uint32_t)(c * x + d * y));
        }
        src += obj ? 8u : 20u;
        dst += obj ? 4 * stride : 16u;
    }
}

int gba_bios_waiting(Gba *g)
{
    unsigned flags = gba_le16(g->iwram + 0x7ff8);
    if (flags & g->wait_mask) {
        gba_put16(g->iwram + 0x7ff8, flags & ~g->wait_mask);
        g->wait_mask = 0;
        g->halted = 0;
    }
    return g->wait_mask != 0;
}

int gba_bios_swi(Gba *g, unsigned swi, uint32_t r[16], uint32_t *cpsr)
{
    switch (swi) {
    case 0: {
        unsigned in_ram = g->iwram[0x7ffa];
        memset(g->iwram + 0x7e00, 0, 0x200);
        memset(r, 0, 16 * sizeof *r);
        r[13] = 0x03007f00;
        r[15] = in_ram ? 0x02000000 : 0x08000000;
        if (cpsr) *cpsr = 0x1f;
        g->halted = 0;
        g->wait_mask = 0;
        break;
    }
    case 2: case 3:
        g->halted = !(gba_le16(g->io + 0x200) & gba_le16(g->io + 0x202));
        break;
    case 4: case 5: {
        unsigned mask = swi == 5 ? 1u : r[1] & 0x3fffu;
        if (swi == 5 || r[0])
            gba_put16(g->iwram + 0x7ff8, gba_le16(g->iwram + 0x7ff8) & ~mask);
        g->wait_mask = (uint16_t)mask;
        g->halted = (unsigned)gba_bios_waiting(g);
        gba_put16(g->io + 0x208, 1);
        if (g->halted) gba_raise_irq(g, 0);
        break;
    }
    case 6: case 7: {
        int64_t n = (int32_t)r[swi == 7], d = (int32_t)r[swi == 6];
        int64_t q = d ? n / d : (n < 0 ? 1 : -1);
        r[0] = (uint32_t)q;
        r[1] = (uint32_t)(d ? n % d : n);
        r[3] = (uint32_t)(q < 0 ? -q : q);
        break;
    }
    case 8: r[0] = sqrt32(r[0]); break;
    case 9: r[0] = (uint32_t)atan_bios((int16_t)r[0]); break;
    case 10: r[0] = atan2_bios((int16_t)r[0], (int16_t)r[1]); break;
    case 11: case 12: cpu_set(g, r, swi == 12); break;
    case 14: case 15: affinity(g, r, swi == 15); break;
    case 0x11: case 0x12: unpack(g, r[0], r[1], 0x10, swi == 0x12); break;
    case 0x14: case 0x15: unpack(g, r[0], r[1], 0x30, swi == 0x15); break;
    default: return 0;
    }
    return 1;
}
