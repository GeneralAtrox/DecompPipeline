#include "gba.h"

enum { DMA_NOW, DMA_VBLANK, DMA_HBLANK, DMA_SPECIAL };

static uint8_t *dma_regs(Gba *g, unsigned n) { return g->io + 0xb0 + n * 12; }

void gba_raise_irq(Gba *g, unsigned flags)
{
    unsigned pending = gba_le16(g->io + 0x202) | (flags & 0x3fffu);
    gba_put16(g->io + 0x202, pending);
    if (pending & gba_le16(g->io + 0x200)) g->halted = 0;
}

int gba_irq_pending(const Gba *g)
{
    return (g->io[0x208] & 1) && (gba_le16(g->io + 0x200) & gba_le16(g->io + 0x202));
}

static void dma_run(Gba *g, unsigned n, unsigned fifo)
{
    uint8_t *io = dma_regs(g, n);
    unsigned control = gba_le16(io + 10);
    GbaDma *d = &g->dma[n];
    unsigned width = fifo || (control & 0x400) ? 4u : 2u;
    unsigned src_mode = (control >> 7) & 3u, dst_mode = (control >> 5) & 3u;
    unsigned src_mask = n ? 0x0fffffffu : 0x07ffffffu;
    unsigned dst_mask = n == 3 ? 0x0fffffffu : 0x07ffffffu;
    unsigned count = fifo ? 4u : d->count;
    uint32_t src = d->src & ~(width - 1), dst = d->dst & ~(width - 1);

    unsigned eeprom = n == 3 && width == 2 && gba_eeprom_mapped(g, dst);
    if (eeprom) gba_eeprom_begin(g, count);

    /* Clear one-shot DMA before writing the bus so DMA register writes can arm it again. */
    if (!(control & 0x200) || !(control & 0x3000))
        gba_put16(io + 10, control & ~0x8000u);
    for (unsigned i = 0; i < count; ++i) {
        if (width == 4) {
            uint32_t v = src < 0x02000000 ? g->bus : gba_read32(g, src);
            gba_write32(g, dst, v);
        } else {
            uint16_t v = src < 0x02000000 ? (uint16_t)g->bus : gba_read16(g, src);
            gba_write16(g, dst, v);
        }
        if ((src >> 24) >= 8 && (src >> 24) <= 13) src += width;
        else if (!src_mode) src += width;
        else if (src_mode == 1) src -= width;
        if (!fifo) {
            if (dst_mode == 0 || dst_mode == 3) dst += width;
            else if (dst_mode == 1) dst -= width;
        }
        src &= src_mask;
        dst &= dst_mask;
    }
    if (eeprom) gba_eeprom_end(g);
    d->src = src;
    d->dst = dst_mode == 3 ? d->initial_dst : dst;
    if (control & 0x4000) gba_raise_irq(g, 0x100u << n);
}

static void dma_event(Gba *g, unsigned event)
{
    for (unsigned n = 0; n < 4; ++n) {
        unsigned c = gba_le16(dma_regs(g, n) + 10);
        if ((c & 0x8000) && ((c >> 12) & 3u) == event) dma_run(g, n, 0);
    }
}

void gba_dma_fifo(Gba *g, unsigned fifo)
{
    for (unsigned n = 1; n <= 2; ++n) {
        unsigned c = gba_le16(dma_regs(g, n) + 10);
        if ((c & 0xb000) == 0xb000 && (g->dma[n].dst & ~3u) == 0x040000a0u + fifo * 4) {
            dma_run(g, n, 1);
            return;
        }
    }
}

static void dma_arm(Gba *g, unsigned n, unsigned c)
{
    const uint8_t *io = dma_regs(g, n);
    GbaDma *d = &g->dma[n];
    unsigned span = n == 3 ? 0x10000u : 0x4000u;
    d->src = gba_le32(io) & (n ? 0x0fffffffu : 0x07ffffffu);
    d->dst = d->initial_dst = gba_le32(io + 4) & (n == 3 ? 0x0fffffffu : 0x07ffffffu);
    d->count = gba_le16(io + 8) & (span - 1);
    if (!d->count) d->count = span;
    if (!(c & 0x3000)) dma_run(g, n, 0);
}

static void key_check(Gba *g)
{
    unsigned control = gba_le16(g->io + 0x132);
    unsigned select = control & 0x3ffu;
    unsigned on = select & ~gba_le16(g->io + 0x130);
    unsigned match = (control & 0x4000) && select &&
                     (control & 0x8000 ? on == select : on != 0);
    if (match && !g->key_irq) gba_raise_irq(g, 0x1000);
    g->key_irq = match;
}

void gba_keys(Gba *g, unsigned pressed)
{
    gba_put16(g->io + 0x130, ~pressed & 0x3ff);
    key_check(g);
}

static void compare_line(Gba *g)
{
    unsigned old = gba_le16(g->io + 4);
    unsigned equal = g->line == (old >> 8) ? 4u : 0u;
    gba_put16(g->io + 4, (old & ~4u) | equal);
    if ((old & 0x24) == 0x20 && equal) gba_raise_irq(g, 4);
}

uint16_t gba_io_read(Gba *g, unsigned reg)
{
    if (reg >= 0x100 && reg < 0x110 && !(reg & 2))
        return (uint16_t)g->timer[(reg - 0x100) / 4].counter;
    if (reg >= 0x60 && reg < 0xa8) return gba_apu_read(g, reg);
    if ((reg >= 0x10 && reg < 0x40) || reg == 0x4c || reg == 0x54 ||
        (reg >= 0xb0 && reg < 0xe0 && (reg - 0xb0) % 12 != 10))
        return (uint16_t)(g->bus >> ((reg & 2) * 8));
    return gba_le16(g->io + reg);
}

void gba_io_write(Gba *g, unsigned reg, unsigned value, unsigned mask)
{
    unsigned old = gba_le16(g->io + reg);
    unsigned v = (old & ~mask) | (value & mask);
    if (reg >= 0x60 && reg < 0xa8) {
        gba_apu_write(g, reg, value, mask);
        return;
    }
    switch (reg) {
    case 4: gba_put16(g->io + 4, (v & 0xff38) | (old & 7)); compare_line(g); return;
    case 6: case 0x130: return;
    case 0x132: v &= 0xc3ff; break;
    case 0x200: v &= 0x3fff; break;
    case 0x202: v = old & ~(value & mask); break;
    case 0x208: v &= 1; break;
    case 0x300:
        if (mask & 0xff00) g->halted = !(gba_le16(g->io + 0x200) & gba_le16(g->io + 0x202));
        v = (old | v) & 1u;
        break;
    default: break;
    }
    if (reg >= 0x100 && reg < 0x110) {
        GbaTimer *t = &g->timer[(reg - 0x100) / 4];
        if (reg & 2) {
            v &= reg == 0x102 ? 0xc3u : 0xc7u;
            if (!(old & 0x80) && (v & 0x80)) {
                t->counter = t->reload;
            }
            if ((v ^ old) & 0x87) t->phase = 0;
        } else {
            t->reload = (uint16_t)v;
        }
    }
    gba_put16(g->io + reg, v);
    if (reg == 0x132) key_check(g);
    if (reg == 0x200) gba_raise_irq(g, 0);
    if (reg >= 0xb0 && reg < 0xe0 && (reg - 0xb0) % 12 == 10 &&
        !(old & 0x8000) && (v & 0x8000))
        dma_arm(g, (reg - 0xb0) / 12, v);
    if (reg >= 0x28 && reg < 0x40 && (reg & 8)) {
        unsigned bg = (reg - 0x20) / 16, axis = (reg >> 2) & 1u;
        g->affine[bg][axis] = gba_sign28(gba_le32(g->io + (reg & ~3u)));
        g->mosaic_origin[bg][axis] = g->affine[bg][axis];
    }
}

static const unsigned timer_div[4] = {1, 64, 256, 1024};

unsigned gba_next_event(const Gba *g)
{
    unsigned next = (g->dot < GBA_HDRAW ? GBA_HDRAW : GBA_LINE_CYCLES) - g->dot;
    for (unsigned n = 0; n < 4; ++n) {
        const GbaTimer *t = &g->timer[n];
        unsigned c = g->io[0x102 + n * 4];
        if ((c & 0x84) == 0x80) {
            unsigned until = (0x10000u - t->counter) * timer_div[c & 3u] - t->phase;
            if (until < next) next = until;
        }
    }
    return next;
}

static void timers_step(Gba *g, unsigned cycles)
{
    unsigned carry = 0;
    for (unsigned n = 0; n < 4; ++n) {
        GbaTimer *t = &g->timer[n];
        unsigned c = g->io[0x102 + n * 4], ticks = 0;
        if (c & 0x80) {
            if (c & 4) ticks = carry;
            else {
                unsigned div = timer_div[c & 3u];
                t->phase += cycles;
                ticks = t->phase / div;
                t->phase %= div;
            }
        }
        t->counter += ticks;
        carry = t->counter >= 0x10000u;
        if (carry) {
            t->counter = t->reload + t->counter - 0x10000u;
            if (c & 0x40) gba_raise_irq(g, 8u << n);
            if (n < 2) gba_apu_timer(g, n);
        }
    }
}

static void draw_line(Gba *g)
{
    GbaLine line = {g->vram, g->pram, g->oam, g->io, {{0}}};
    unsigned my = ((g->io[0x4c] >> 4) & 15u) + 1;
    for (unsigned b = 0; b < 2; ++b) {
        const uint8_t *r = g->io + 0x20 + b * 16;
        unsigned mosaic = g->io[0xc + b * 2] & 0x40;
        if (!mosaic || g->line % my == 0) {
            g->mosaic_origin[b][0] = g->affine[b][0];
            g->mosaic_origin[b][1] = g->affine[b][1];
        }
        line.origin[b][0] = g->mosaic_origin[b][0];
        line.origin[b][1] = g->mosaic_origin[b][1];
        g->affine[b][0] = gba_sign28((uint32_t)(g->affine[b][0] + (int16_t)gba_le16(r + 2)));
        g->affine[b][1] = gba_sign28((uint32_t)(g->affine[b][1] + (int16_t)gba_le16(r + 6)));
    }
    if (g->capture) g->capture(g->capture_user, &line, g->line);
    gba_ppu_line(&line, g->line, g->rgba[g->line], 0);
}

static void lcd_event(Gba *g)
{
    if (g->dot == GBA_HDRAW) {
        if (g->line < GBA_H) draw_line(g);
        g->io[4] |= 2;
        if (g->io[4] & 0x10) gba_raise_irq(g, 2);
        if (g->line < GBA_H) dma_event(g, DMA_HBLANK);
    } else if (g->dot == GBA_LINE_CYCLES) {
        g->dot = 0;
        g->io[4] &= 0xfdu;
        g->line = (g->line + 1) % GBA_LINES;
        g->io[6] = (uint8_t)g->line;
        if (g->line == GBA_LINES - 1) g->io[4] &= 0xfeu;
        compare_line(g);
        if (g->line == GBA_H) {
            g->io[4] |= 1;
            ++g->frames;
            if (g->io[4] & 8) gba_raise_irq(g, 1);
            dma_event(g, DMA_VBLANK);
        } else if (!g->line) {
            for (unsigned b = 0; b < 2; ++b)
                for (unsigned axis = 0; axis < 2; ++axis)
                    g->affine[b][axis] = gba_sign28(gba_le32(g->io + 0x28 + b * 16 + axis * 4));
        }
    }
}

void gba_step(Gba *g, unsigned cycles)
{
    while (cycles) {
        unsigned n = gba_next_event(g);
        if (n > cycles) n = cycles;
        gba_apu_step(g, n);
        timers_step(g, n);
        g->dot += n;
        lcd_event(g);
        cycles -= n;
    }
}
