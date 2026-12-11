#include "gba.h"
#include "base.h"

#include <string.h>

#include "gba_cartridge.h"

void gba_init(Gba *g, const void *rom, size_t bytes, GbaSave type, const char *name)
{
    memset(g, 0, sizeof *g);
    g->rom = rom;
    g->rom_size = bytes;
    g->save_type = type;
    g->save_name = name;
    memset(g->save, 0xff, sizeof g->save);
    g->rtc.control = 0x40;
    if (type == GBA_EEPROM) {
        if (name && host_save_read(name, g->save, 0x2000) > 0) g->eeprom.size = 0x2000;
        else if (name && host_save_read(name, g->save, 0x200) > 0) g->eeprom.size = 0x200;
        if (!g->eeprom.size) memset(g->save, 0xff, sizeof g->save);
    } else if (type != GBA_SAVE_NONE && name) {
        unsigned size = type == GBA_FLASH128 ? 0x20000u : type == GBA_FLASH64 ? 0x10000u : 0x8000u;
        if (!host_save_read(name, g->save, size)) memset(g->save, 0xff, sizeof g->save);
    }
    gba_put16(g->io, 0x80);
    gba_put16(g->io + 4, 4);
    gba_put16(g->io + 0x88, 0x200);
    gba_put16(g->io + 0x130, 0x3ff);
    for (unsigned reg = 0x20; reg <= 0x30; reg += 16) {
        gba_put16(g->io + reg, 0x100);
        gba_put16(g->io + reg + 6, 0x100);
    }
    g->noise = 0x7fff;
}

void gba_save_flush(Gba *g)
{
    unsigned size = g->save_type == GBA_FLASH128 ? 0x20000u :
                    g->save_type == GBA_FLASH64 ? 0x10000u :
                    g->save_type == GBA_EEPROM ? g->eeprom.size : 0x8000u;
    if (g->save_dirty && g->save_name && host_save_write(g->save_name, g->save, size))
        g->save_dirty = 0;
}

static unsigned vram_offset(uint32_t addr)
{
    unsigned off = addr & 0x1ffffu;
    return off >= 0x18000 ? off - 0x8000 : off;
}

const uint8_t *gba_guest_ptr(const Gba *g, uint32_t a, size_t n)
{
    const uint8_t *base;
    size_t off, size;
    switch (a >> 24) {
    case 0: base = g->bios; size = 0x4000; off = a; break;
    case 2: base = g->ewram; size = sizeof g->ewram; off = a & 0x3ffff; break;
    case 3: base = g->iwram; size = sizeof g->iwram; off = a & 0x7fff; break;
    case 4: base = g->io; size = sizeof g->io; off = a & 0xffffff; break;
    case 5: base = g->pram; size = sizeof g->pram; off = a & 0x3ff; break;
    case 6: base = g->vram; size = sizeof g->vram; off = vram_offset(a); break;
    case 7: base = g->oam; size = sizeof g->oam; off = a & 0x3ff; break;
    case 8: case 9: case 10: case 11: case 12: case 13:
        base = g->rom; size = g->rom_size; off = a & 0x1ffffff; break;
    default: return NULL;
    }
    return base && off < size && n <= size - off ? base + off : NULL;
}

static uint8_t save_read(const Gba *g, unsigned a)
{
    if (g->save_type == GBA_SAVE_NONE || g->save_type == GBA_EEPROM) return 0xff;
    if (g->save_type == GBA_SRAM) return g->save[a & 0x7fff];
    if (g->flash_id && a < 2) {
        if (g->save_type == GBA_FLASH128) return a ? 0x09 : 0xc2;
        return a ? 0x1b : 0x32;
    }
    return g->save[(g->flash_bank << 16) | a];
}

static void save_write(Gba *g, unsigned a, uint8_t v)
{
    unsigned offset = (g->flash_bank << 16) | a;
    if (g->save_type == GBA_SAVE_NONE || g->save_type == GBA_EEPROM) return;
    if (g->save_type == GBA_SRAM) {
        g->save[a & 0x7fff] = v;
        g->save_dirty = 1;
        return;
    }
    if (g->flash_command == 0xa0) {
        g->save[offset] &= v;
        g->save_dirty = 1;
        g->flash_command = 0;
        return;
    }
    if (g->flash_command == 0xb0) {
        if (!a && g->save_type == GBA_FLASH128) g->flash_bank = v & 1u;
        g->flash_command = 0;
        return;
    }
    if (v == 0xf0) {
        g->flash_id = g->flash_stage = g->flash_command = 0;
        return;
    }
    if (g->flash_stage == 2) {
        g->flash_stage = 0;
        if (g->flash_command == 0x80) {
            if (a == 0x5555 && v == 0x10) {
                memset(g->save, 0xff, sizeof g->save);
                g->save_dirty = 1;
            } else if (v == 0x30) {
                memset(g->save + (offset & ~0xfffu), 0xff, 0x1000);
                g->save_dirty = 1;
            }
            g->flash_command = 0;
        } else if (a == 0x5555) {
            if (v == 0x90) g->flash_id = 1;
            if (v == 0x80 || v == 0xa0 || v == 0xb0) g->flash_command = v;
        }
    } else if (g->flash_stage == 1 && a == 0x2aaa && v == 0x55) {
        g->flash_stage = 2;
    } else {
        g->flash_stage = a == 0x5555 && v == 0xaa;
        if (!g->flash_stage) g->flash_command = 0;
    }
}

uint8_t gba_read8(Gba *g, uint32_t a)
{
    const uint8_t *p;
    unsigned page = a >> 24;
    if (page == 4 && (a & 0xffffff) < sizeof g->io)
        return (uint8_t)(gba_io_read(g, a & 0x3fe) >> ((a & 1u) * 8));
    if (page == 14 || page == 15) return save_read(g, a & 0xffff);
    if (g->rtc.readable && (a & ~1u) >= 0x080000c4 && (a & ~1u) <= 0x080000c8)
        return a & 1u ? 0 : (uint8_t)rtc_read(&g->rtc, a & ~1u);
    p = gba_guest_ptr(g, a, 1);
    if (p) return *p;
    if (page >= 8 && page <= 13) return (uint8_t)(a & 1u ? a >> 9 : a >> 1);
    return (uint8_t)(g->bus >> ((a & 3u) * 8));
}

static uint16_t peek16(Gba *g, uint32_t a)
{
    uint16_t value;
    if (gba_eeprom_mapped(g, a)) return eeprom_read(g);
    if ((a >> 24) == 14 || (a >> 24) == 15) {
        value = (uint16_t)(gba_read8(g, a) * 0x101u);
    } else {
        a &= ~1u;
        value = (uint16_t)(gba_read8(g, a) | (gba_read8(g, a + 1) << 8));
    }
    return value;
}

uint16_t gba_read16(Gba *g, uint32_t a)
{
    uint16_t value = peek16(g, a);
    g->bus = (uint32_t)value * 0x10001u;
    return value;
}

uint32_t gba_read32(Gba *g, uint32_t a)
{
    uint32_t lo, hi;
    if ((a >> 24) == 14 || (a >> 24) == 15) {
        g->bus = gba_read8(g, a) * 0x01010101u;
        return g->bus;
    }
    a &= ~3u;
    lo = peek16(g, a);
    hi = peek16(g, a + 2);
    g->bus = lo | (hi << 16);
    return g->bus;
}

static uint8_t *writable(Gba *g, uint32_t a)
{
    switch (a >> 24) {
    case 2: return g->ewram + (a & 0x3ffff);
    case 3: return g->iwram + (a & 0x7fff);
    case 5: return g->pram + (a & 0x3ff);
    case 6: return g->vram + vram_offset(a);
    case 7: return g->oam + (a & 0x3ff);
    default: return NULL;
    }
}

void gba_write8(Gba *g, uint32_t a, uint8_t v)
{
    unsigned page = a >> 24;
    uint8_t *p;
    if (page == 4 && (a & 0xffffff) < sizeof g->io) {
        unsigned shift = (a & 1u) * 8;
        gba_io_write(g, a & 0x3fe, (unsigned)v << shift, 0xffu << shift);
    } else if (page == 14 || page == 15) {
        save_write(g, a & 0xffff, v);
    } else if (page == 5 || page == 6) {
        unsigned obj_base = (g->io[0] & 7u) >= 3 ? 0x14000u : 0x10000u;
        if (page == 5 || vram_offset(a) < obj_base)
            gba_write16(g, a, (uint16_t)(v * 0x101u));
    } else if (page != 7 && (p = writable(g, a)) != NULL) {
        *p = v;
    }
}

void gba_write16(Gba *g, uint32_t a, uint16_t v)
{
    uint8_t *p;
    unsigned page = a >> 24;
    if (page == 14 || page == 15) {
        save_write(g, a & 0xffff, (uint8_t)(v >> ((a & 1u) * 8)));
        return;
    }
    a &= ~1u;
    if (gba_eeprom_mapped(g, a)) {
        if (g->eeprom.input < g->eeprom.count)
            g->eeprom.bits[g->eeprom.input++] = (uint8_t)(v & 1);
    } else if (a >= 0x080000c4 && a <= 0x080000c8) {
        rtc_write(g, a, v);
    } else if (page == 4 && (a & 0xffffff) < sizeof g->io)
        gba_io_write(g, a & 0x3fe, v, 0xffff);
    else if ((p = writable(g, a)) != NULL)
        gba_put16(p, v);
}

void gba_write32(Gba *g, uint32_t a, uint32_t v)
{
    if ((a >> 24) == 14 || (a >> 24) == 15) {
        save_write(g, a & 0xffff, (uint8_t)(v >> ((a & 3u) * 8)));
        return;
    }
    a &= ~3u;
    gba_write16(g, a, (uint16_t)v);
    gba_write16(g, a + 2, (uint16_t)(v >> 16));
}
