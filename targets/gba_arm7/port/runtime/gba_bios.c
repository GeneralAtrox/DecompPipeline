#include "gba.h"

#include <math.h>
#include <string.h>

#include "gba_bios_data.h"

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

static int32_t atan_bios(int32_t x, uint32_t *r)
{
    static const int32_t coefficients[] = {0xa9, 0x390, 0x91c, 0xfb6, 0x16aa, 0x2081, 0x3651, 0xa2f9};
    int32_t square = -((x * x) >> 14);
    int32_t result = coefficients[0];
    for (unsigned i = 1; i < sizeof coefficients / sizeof coefficients[0]; ++i)
        result = (int32_t)(((int64_t)result * square) >> 14) + coefficients[i];
    if (r) {
        r[1] = (uint32_t)square;
        r[3] = (uint32_t)result;
    }
    return (int32_t)(((int64_t)x * result) >> 16);
}

static unsigned atan2_bios(int x, int y, uint32_t r[16])
{
    int abs_x = x < 0 ? -x : x, abs_y = y < 0 ? -y : y, angle;
    if (!y) return x < 0 ? 0x8000u : 0u;
    if (!x) return y < 0 ? 0xc000u : 0x4000u;
    if (abs_x > abs_y || (abs_x == abs_y && (x > 0 || y > 0)))
        angle = (x < 0 ? 0x8000 : 0) + atan_bios(y * 0x4000 / x, r);
    else
        angle = (y < 0 ? 0xc000 : 0x4000) - atan_bios(x * 0x4000 / y, r);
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

static void register_ram_reset(Gba *g, unsigned flags)
{
    gba_put16(g->io, 0x80);
    if (flags & 1u) memset(g->ewram, 0, sizeof g->ewram);
    if (flags & 2u) memset(g->iwram, 0, sizeof g->iwram - 0x200u);
    if (flags & 4u) memset(g->pram, 0, sizeof g->pram);
    if (flags & 8u) memset(g->vram, 0, sizeof g->vram);
    if (flags & 16u) memset(g->oam, 0, sizeof g->oam);
    if (flags & 32u) {
        memset(g->io + 0x120, 0, 0x10);
        memset(g->io + 0x134, 0, 0x2c);
        gba_put16(g->io + 0x134, 0x8000);
    }
    g->io[0x120] = 0;
    if (flags & 64u) {
        gba_io_write(g, 0x84, 0, 0xffff);
        memset(g->io + 0x60, 0, 0x48);
        memset(g->fifo, 0, sizeof g->fifo);
        memset(g->wave, 0, sizeof g->wave);
        gba_put16(g->io + 0x88, 0x200);
        g->noise = 0x7fff;
    }
    if (flags & 128u) {
        gba_io_write(g, 4, 0, 0xffff);
        for (unsigned reg = 8; reg < GBA_LCD_IO; reg += 2)
            gba_io_write(g, reg, 0, 0xffff);
        gba_put16(g->io + 0x20, 0x100);
        gba_put16(g->io + 0x26, 0x100);
        gba_put16(g->io + 0x30, 0x100);
        gba_put16(g->io + 0x36, 0x100);
        memset(g->io + 0xb0, 0, 0x30);
        memset(g->io + 0x100, 0, 0x10);
        memset(g->dma, 0, sizeof g->dma);
        memset(g->timer, 0, sizeof g->timer);
        gba_io_write(g, 0x132, 0, 0xffff);
        gba_io_write(g, 0x208, 0, 0xffff);
        gba_io_write(g, 0x200, 0, 0xffff);
        gba_io_write(g, 0x202, 0x3fff, 0xffff);
    }
}

static void sound_bias(Gba *g, unsigned on)
{
    int level = gba_le16(g->io + 0x88) & 0x3fe;
    int target = on ? 0x200 : 0;
    int step = target > level ? 2 : -2;
    while (level != target) {
        level += step;
        gba_io_write(g, 0x88, (unsigned)level, 0x3fe);
        /* Eight short BIOS delay iterations per audible step. */
        gba_step(g, 8 * 4);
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
    case 1: register_ram_reset(g, r[0]); break;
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
        int64_t q = d ? n / d : (n < 0 ? -1 : 1);
        r[0] = (uint32_t)q;
        r[1] = (uint32_t)(d ? n % d : n);
        r[3] = (uint32_t)(q < 0 ? -q : q);
        break;
    }
    case 8: r[0] = sqrt32(r[0]); break;
    case 9: r[0] = (uint32_t)atan_bios((int16_t)r[0], r); break;
    case 10:
        r[0] = atan2_bios((int16_t)r[0], (int16_t)r[1], r);
        r[3] = 0x170;
        break;
    case 11: case 12: cpu_set(g, r, swi == 12); break;
    case 14: case 15: affinity(g, r, swi == 15); break;
    case 0x10: bit_unpack(g, r); break;
    case 0x11: case 0x12: unpack(g, r[0], r[1], 0x10, swi == 0x12); break;
    case 0x13: huff_unpack(g, r[0], r[1]); break;
    case 0x14: case 0x15: unpack(g, r[0], r[1], 0x30, swi == 0x15); break;
    case 0x16: case 0x17: case 0x18: diff_unfilter(g, r[0], r[1], swi); break;
    case 0x19: sound_bias(g, r[0]); break;
    case 0x1f: {
        /* 16.16 semitone factors measured from the BIOS. Fine pitch uses
           a linear approximation of the BIOS's interpolation. */
        static const uint32_t semitone[12] = {
            65536, 69376, 73472, 77824, 82560, 87424,
            92672, 98176, 103936, 110208, 116736, 123648
        };
        unsigned key = (uint8_t)r[1], fine = (uint8_t)r[2];
        uint64_t rate = (uint64_t)gba_read32(g, r[0] + 4) * semitone[key % 12];
        rate >>= 31 - key / 12;
        rate = rate * (65536u + fine * 3896u / 256u) >> 16;
        r[0] = rate <= UINT32_MAX ? (uint32_t)rate : UINT32_MAX;
        break;
    }
    default: return 0;
    }
    return 1;
}
