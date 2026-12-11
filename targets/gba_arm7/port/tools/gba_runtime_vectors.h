/* Additional headless hardware vectors, included by gba_runtime_check.c. */
static unsigned vectors;

#define VECTOR(expression) do { assert(expression); ++vectors; } while (0)

static const uint32_t cart = 0x0d000000, work = 0x02000000, out = 0x03000000;
static const uint32_t gpio = 0x080000c4;

static void eeprom_command(unsigned width, unsigned address, const uint8_t *payload)
{
    unsigned count = 0;
    gba_write16(&g, work + 2 * count++, 1);
    gba_write16(&g, work + 2 * count++, (uint16_t)(payload == NULL));
    for (unsigned bit = width; bit; --bit)
        gba_write16(&g, work + 2 * count++, (uint16_t)((address >> (bit - 1)) & 1));
    if (payload) {
        for (unsigned bit = 0; bit < 64; ++bit)
            gba_write16(&g, work + 2 * count++,
                        (uint16_t)((payload[bit / 8] >> (7 - bit % 8)) & 1));
    }
    gba_write16(&g, work + 2 * count++, 0);
    dma3(work, cart, count, 0x8040);
}

static int eeprom_matches(unsigned width, unsigned address, const uint8_t data[8])
{
    eeprom_command(width, address, NULL);
    dma3(cart, out, 68, 0x8100);
    for (unsigned i = 0; i < 68; ++i) {
        unsigned bit = i < 4 ? 0u : (unsigned)(data[(i - 4) / 8] >> (7 - (i - 4) % 8)) & 1u;
        if (gba_read16(&g, out + i * 2) != bit) return 0;
    }
    return gba_read16(&g, cart) == 1;
}

static void rtc_send(unsigned byte, unsigned msb_first)
{
    for (unsigned bit = 0; bit < 8; ++bit) {
        unsigned data = ((byte >> (msb_first ? 7 - bit : bit)) & 1u) << 1;
        gba_write16(&g, gpio, (uint16_t)(4 | data));
        gba_write16(&g, gpio, (uint16_t)(5 | data));
    }
}

static void rtc_start(unsigned command, unsigned msb_first)
{
    gba_write16(&g, gpio + 2, 7);
    gba_write16(&g, gpio, 1);
    gba_write16(&g, gpio, 5);
    rtc_send(command, msb_first);
}

static void rtc_receive(uint8_t *data, unsigned length)
{
    gba_write16(&g, gpio + 2, 5);
    for (unsigned i = 0; i < length; ++i) {
        data[i] = 0;
        for (unsigned bit = 0; bit < 8; ++bit) {
            gba_write16(&g, gpio, 4);
            gba_write16(&g, gpio, 5);
            data[i] |= (uint8_t)(((gba_read16(&g, gpio) >> 1) & 1u) << bit);
        }
    }
}

static int64_t fake_clock(void) { return INT64_C(951827696); } /* 2000-02-29 12:34:56 */

static void cartridge_vectors(void)
{
    const uint8_t pattern[8] = {0x12, 0x34, 0x56, 0x78, 0xff, 0, 0xaa, 0x55};
    const uint8_t blank[8] = {255, 255, 255, 255, 255, 255, 255, 255};
    for (unsigned width = 6; width <= 14; width += 8) {
        unsigned size = width == 6 ? 512u : 8192u, address = size / 8 - 1;
        save_size = 0;
        gba_init(&g, NULL, 0, GBA_EEPROM, "test.sav");
        VECTOR(eeprom_matches(width, address, blank));
        eeprom_command(width, address, pattern);
        VECTOR(eeprom_matches(width, address, pattern));
        VECTOR(eeprom_matches(width, 0, blank));
        gba_save_flush(&g);
        VECTOR(save_size == size && !g.save_dirty && !memcmp(saved + size - 8, pattern, 8));
        gba_init(&g, NULL, 0, GBA_EEPROM, "test.sav");
        VECTOR(eeprom_matches(width, address, pattern));
    }
    g.rom_size = 0x2000000;
    VECTOR(!gba_eeprom_mapped(&g, cart) && gba_eeprom_mapped(&g, 0x0dffff00));

    static uint8_t rom[0xcc] = {[0xc4] = 0x12, [0xc5] = 0x34};
    uint8_t date[7];
    gba_init(&g, rom, sizeof rom, GBA_SAVE_NONE, NULL);
    VECTOR(gba_read16(&g, gpio) == 0x3412);
    gba_write16(&g, gpio + 4, 1);
    rtc_start(0x65, 1);
    rtc_receive(date, 7);
    VECTOR(!memcmp(date, (uint8_t[]){0, 1, 1, 6, 0x12, 0, 0}, 7));
    g.rtc_clock = fake_clock;
    rtc_start(0xa6, 0);
    rtc_receive(date, 7);
    VECTOR(!memcmp(date, (uint8_t[]){0, 2, 0x29, 2, 0x12, 0x34, 0x56}, 7));
    rtc_start(0x68, 1);
    rtc_send(0, 0);
    rtc_start(0x69, 1);
    rtc_receive(date, 1);
    VECTOR(date[0] == 0);
    rtc_start(0x6d, 1);
    rtc_receive(date, 3);
    VECTOR(!memcmp(date, (uint8_t[]){0x80, 0x34, 0x56}, 3));
    rtc_start(0x6c, 1);
    rtc_send(0x01, 0); rtc_send(0x23, 0); rtc_send(0x45, 0);
    rtc_start(0x6d, 1);
    rtc_receive(date, 3);
    VECTOR(!memcmp(date, (uint8_t[]){1, 0x23, 0x45}, 3));
    rtc_start(0x60, 1);
    rtc_start(0x65, 1);
    rtc_receive(date, 7);
    VECTOR(!memcmp(date, (uint8_t[]){0, 1, 1, 0, 0, 0, 0}, 7));
    gba_write16(&g, gpio + 4, 0);
    VECTOR(gba_read16(&g, gpio) == 0x3412);
}

static void sw(unsigned swi, uint32_t r[16])
{
    assert(gba_bios_swi(&g, swi, r, NULL));
}

static void bios_vectors(void)
{
    uint32_t r[16] = {0xff};
    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    g.ewram[0] = g.iwram[0] = g.iwram[0x7dff] = g.iwram[0x7e00] = 0xff;
    g.vram[0] = g.pram[0] = g.oam[0] = 0xff;
    gba_write32(&g, 0x04000100, 0x0080ffff);
    gba_write16(&g, 0x04000084, 0x80);
    gba_write16(&g, 0x04000134, 0xffff);
    sw(1, r);
    VECTOR(!g.ewram[0] && !g.iwram[0] && !g.iwram[0x7dff] && g.iwram[0x7e00] == 0xff &&
           !g.vram[0] && !g.pram[0] && !g.oam[0] && gba_le16(g.io) == 0x80 &&
           !g.timer[0].counter && gba_le16(g.io + 0x134) == 0x8000 &&
           gba_le16(g.io + 0x88) == 0x200 && !g.io[0x84]);
    r[0] = (uint32_t)-321; r[1] = (uint32_t)-10;
    sw(6, r);
    VECTOR(r[0] == 32 && r[1] == UINT32_MAX && r[3] == 32);
    r[1] = (uint32_t)-321; r[0] = 10;
    sw(7, r);
    VECTOR(r[0] == (uint32_t)-32 && r[1] == UINT32_MAX && r[3] == 32);
    r[0] = 0xfffe0000;
    sw(8, r);
    VECTOR(r[0] == 65534);
    r[0] = 0x4000;
    sw(9, r);
    VECTOR(r[0] == 0x2000 && r[1] == (uint32_t)-0x4000 && r[3] == 0x8000);
    r[0] = (uint32_t)-100; r[1] = (uint32_t)-100;
    sw(10, r);
    VECTOR(r[0] == 0xa000 && r[1] == (uint32_t)-0x4000 && r[3] == 0x170);

    const uint32_t vram = 0x06000000;
    gba_write32(&g, work, 0x12300);
    gba_write32(&g, work + 4, 0x23400);
    gba_write32(&g, work + 8, 0x00050003);
    gba_write32(&g, work + 12, 0x01800200);
    gba_write16(&g, work + 16, 0x40ff);
    r[0] = work; r[1] = out; r[2] = 1;
    sw(0x0e, r);
    VECTOR(gba_read32(&g, out) == 0xfe000000 && gba_read32(&g, out + 4) == 0x0180 &&
           gba_read32(&g, out + 8) == 0x12d00 && gba_read32(&g, out + 12) == 0x22f80);
    r[0] = work + 12; r[3] = 8;
    memset(g.iwram, 0x55, 32);
    sw(0x0f, r);
    VECTOR(!gba_read16(&g, out) && gba_read16(&g, out + 8) == 0xfe00 &&
           gba_read16(&g, out + 16) == 0x0180 && !gba_read16(&g, out + 24) &&
           gba_read16(&g, out + 2) == 0x5555);

    r[0] = work; r[1] = out; r[2] = work + 4;
    gba_write8(&g, work, 0x81);
    gba_write32(&g, work + 4, 0x04010001);
    gba_write32(&g, work + 8, 2);
    sw(0x10, r);
    VECTOR(gba_read32(&g, out) == 0x30000003);
    gba_write32(&g, work + 8, 0x80000002);
    sw(0x10, r);
    VECTOR(gba_read32(&g, out) == 0x32222223);

    static const uint8_t lz[] = {0x10, 8, 0, 0, 0x20, 'A', 'B', 0x30, 0x01};
    static const uint8_t rl[] = {0x30, 8, 0, 0, 0x83, 'X', 1, 'Y', 'Z'};
    static const uint8_t huff[] = {0x28, 4, 0, 0, 1, 0xc0, 'A', 'B', 0, 0, 0, 0x50};
    r[0] = work; r[1] = out;
    memcpy(g.ewram, lz, sizeof lz);
    sw(0x11, r);
    VECTOR(!memcmp(g.iwram, "ABABABAB", 8));
    r[1] = vram;
    sw(0x12, r);
    VECTOR(!memcmp(g.vram, "ABABABAB", 8));
    memcpy(g.ewram, (uint8_t[]){0x10, 1, 0, 0, 0, 'X'}, 6);
    gba_write16(&g, vram, 0x5555);
    sw(0x12, r);
    VECTOR(gba_read16(&g, vram) == 0x5555);
    memcpy(g.ewram, huff, sizeof huff);
    sw(0x13, r);
    VECTOR(!memcmp(g.vram, "ABAB", 4));
    g.ewram[0] = 0x24; g.ewram[6] = 3; g.ewram[7] = 9;
    g.ewram[11] = 0x55;
    sw(0x13, r);
    VECTOR(gba_read32(&g, vram) == 0x93939393);
    memcpy(g.ewram, (uint8_t[]){0x28, 4, 0, 0, 2, 0xc0, 'A', 'B', 0, 0x50, 0, 0}, 12);
    sw(0x13, r);
    VECTOR(!memcmp(g.vram, "ABAB", 4));
    memcpy(g.ewram, rl, sizeof rl);
    r[1] = out;
    sw(0x14, r);
    VECTOR(!memcmp(g.iwram, "XXXXXXYZ", 8));
    r[1] = vram;
    sw(0x15, r);
    VECTOR(!memcmp(g.vram, "XXXXXXYZ", 8));

    gba_write32(&g, work, 0x481);
    gba_write32(&g, work + 4, 0xfffb08fa);
    r[1] = out;
    sw(0x16, r);
    VECTOR(gba_read32(&g, out) == 0xfcfd02fa);
    r[1] = vram;
    sw(0x17, r);
    VECTOR(gba_read32(&g, vram) == 0xfcfd02fa);
    gba_write32(&g, work, 0x682);
    gba_write32(&g, work + 4, 0x0002ffff);
    gba_write16(&g, work + 8, 0xfffe);
    sw(0x18, r);
    VECTOR(gba_read32(&g, vram) == 0x0001ffff && gba_read16(&g, vram + 4) == 0xffff);
    gba_write16(&g, 0x04000088, 0xc200);
    r[0] = 0; sw(0x19, r);
    VECTOR(gba_read16(&g, 0x04000088) == 0xc000 && g.line > 0);
    r[0] = 1; sw(0x19, r);
    VECTOR(gba_read16(&g, 0x04000088) == 0xc200);
    gba_write32(&g, work + 4, 0x10000);
    r[0] = work; r[1] = 168; r[2] = 0;
    sw(0x1f, r);
    VECTOR(r[0] == 0x8000);
    r[0] = work; r[1] = 169;
    sw(0x1f, r);
    VECTOR(r[0] == 34688);
}

static int16_t mix_l, mix_r;
static void stereo(void *unused, int16_t l, int16_t r)
{
    (void)unused;
    mix_l = l;
    mix_r = r;
}

static void apu_vectors(void)
{
    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    gba_write16(&g, 0x04000084, 0x80);
    gba_write16(&g, 0x04000060, 0x11);
    gba_write16(&g, 0x04000062, 0xf13c);
    gba_write16(&g, 0x04000064, 0xc200);
    gba_apu_step(&g, 3 * GBA_CLOCK / 512);
    VECTOR(g.sweep_freq == 0x300 && g.psg[0].length == 2 && g.psg[0].enabled);
    gba_apu_step(&g, 4 * GBA_CLOCK / 512);
    VECTOR(!g.psg[0].enabled);
    gba_write16(&g, 0x04000068, 0x4900);
    gba_write16(&g, 0x0400006c, 0x8000);
    gba_apu_step(&g, GBA_CLOCK / 512);
    VECTOR(g.psg[1].volume == 5);

    gba_write16(&g, 0x04000090, 0xaaaa);
    gba_write16(&g, 0x04000070, 0x40);
    gba_write16(&g, 0x04000090, 0x3333);
    gba_write16(&g, 0x04000070, 0xa0);
    gba_write16(&g, 0x04000074, 0x87ff);
    VECTOR(gba_read16(&g, 0x04000090) == 0xaaaa);
    gba_apu_step(&g, 256);
    VECTOR(g.psg[2].position == 32 && gba_read16(&g, 0x04000090) == 0x3333);
    gba_write16(&g, 0x04000078, 0xf000);
    gba_write16(&g, 0x0400007c, 0x8008);
    gba_apu_step(&g, 32);
    VECTOR(g.noise == 0x3fbf);

    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    g.audio = stereo;
    gba_write16(&g, 0x04000084, 0x80);
    gba_write16(&g, 0x04000082, 0x5204);
    gba_write16(&g, 0x040000a0, 0x2020);
    gba_write16(&g, 0x040000a4, 0xe0e0);
    gba_apu_timer(&g, 0);
    gba_apu_step(&g, 512);
    VECTOR(g.fifo[0].sample == 32 && !g.fifo[1].sample && mix_l == 4073 && !mix_r);
    gba_apu_timer(&g, 1);
    gba_apu_step(&g, 512);
    VECTOR(g.fifo[1].sample == -32 && mix_l == 4050 && mix_r == -2037);
    gba_write16(&g, 0x04000082, 0xda04);
    VECTOR(!g.fifo[0].size && !g.fifo[0].sample && !g.fifo[1].size && !g.fifo[1].sample);
}

#undef VECTOR
