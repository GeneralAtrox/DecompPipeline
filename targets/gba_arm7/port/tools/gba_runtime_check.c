/* Headless hardware vectors for test_gba_gpu_oracle.py. */
#include "gba_capture.h"
#include "base.h"
#include "frame_capture.h"

#include <assert.h>
#include <string.h>

static Gba g;
static uint8_t saved[0x20000];
static unsigned save_size, samples;
int g_fcap_on;
static const char *capture_path;

int host_save_read(const char *name, void *data, u32 size)
{
    assert(strcmp(name, "test.sav") == 0);
    if (size != save_size) return 0;
    memcpy(data, saved, size);
    return 1;
}

int host_save_write(const char *name, const void *data, u32 size)
{
    assert(strcmp(name, "test.sav") == 0 && size <= sizeof saved);
    save_size = size;
    memcpy(saved, data, size);
    return 1;
}

void port_log(const char *format, ...) { (void)format; }
void fcap_rec(const char *format, ...) { (void)format; }
int fcap_final_rgba(unsigned w, unsigned h, const u8 *rgba, unsigned pitch)
{
    assert(w == GBA_W && h == GBA_H && pitch == GBA_W * 4 && rgba);
    return 1;
}
int fcap_blob(const char *name, const void *data, size_t size)
{
    FILE *file;
    assert(!strcmp(name, "gba_scanlines.bin"));
    assert(!fopen_s(&file, capture_path, "wb"));
    assert(fwrite(data, 1, size, file) == size);
    assert(!fclose(file));
    return 1;
}

static void command(uint8_t value)
{
    gba_write8(&g, 0x0e005555, 0xaa);
    gba_write8(&g, 0x0e002aaa, 0x55);
    gba_write8(&g, 0x0e005555, value);
}

static void flash(void)
{
    const uint32_t cell = 0x0e001234;
    gba_init(&g, NULL, 0, GBA_FLASH128, "test.sav");
    command(0x90);
    assert(gba_read16(&g, 0x0e000000) == 0xc2c2);
    assert(gba_read8(&g, 0x0e000001) == 0x09);
    gba_write8(&g, 0x0e000000, 0xf0);
    command(0xa0);
    gba_write8(&g, cell, 0x5a);
    command(0xb0);
    gba_write8(&g, 0x0e000000, 1);
    assert(gba_read8(&g, cell) == 0xff);
    command(0xa0);
    gba_write8(&g, cell, 0xa5);
    assert(gba_read32(&g, cell) == 0xa5a5a5a5);
    gba_save_flush(&g);
    assert(save_size == 0x20000 && !g.save_dirty);
    gba_init(&g, NULL, 0, GBA_FLASH128, "test.sav");
    assert(gba_read8(&g, cell) == 0x5a);
    command(0xb0);
    gba_write8(&g, 0x0e000000, 1);
    assert(gba_read8(&g, cell) == 0xa5);
    command(0x80);
    gba_write8(&g, 0x0e005555, 0xaa);
    gba_write8(&g, 0x0e002aaa, 0x55);
    gba_write8(&g, cell & ~0xfffu, 0x30);
    assert(gba_read8(&g, cell) == 0xff);
    command(0xb0);
    gba_write8(&g, 0x0e000000, 0);
    assert(gba_read8(&g, cell) == 0x5a);
    gba_init(&g, NULL, 0, GBA_SRAM, "test.sav");
    gba_write8(&g, cell, 0x71);
    gba_save_flush(&g);
    assert(save_size == 0x8000 && gba_read8(&g, cell + 0x8000) == 0x71);
}

static void swi(void)
{
    const uint32_t src = 0x02000000, dst = 0x03000000;
    const uint8_t lz[] = {0x10, 8, 0, 0, 0x20, 'A', 'B', 0x30, 0x01};
    const uint8_t rl[] = {0x30, 6, 0, 0, 0x81, 'A', 1, 'B', 'C'};
    uint32_t r[16] = {(uint32_t)-1234, 10}, cpsr = 0;
    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    assert(gba_bios_swi(&g, 6, r, &cpsr));
    assert((int32_t)r[0] == -123 && (int32_t)r[1] == -4 && r[3] == 123);
    r[0] = 10; r[1] = (uint32_t)-1234;
    assert(gba_bios_swi(&g, 7, r, &cpsr) && (int32_t)r[0] == -123);
    r[0] = 0xffffffffu;
    assert(gba_bios_swi(&g, 8, r, &cpsr) && r[0] == 65535);
    r[0] = 0; r[1] = 200;
    assert(gba_bios_swi(&g, 10, r, &cpsr) && r[0] == 0x4000);
    memcpy(g.ewram, lz, sizeof lz);
    r[0] = src; r[1] = dst;
    assert(gba_bios_swi(&g, 0x11, r, &cpsr) && !memcmp(g.iwram, "ABABABAB", 8));
    r[1] = 0x06000000;
    assert(gba_bios_swi(&g, 0x12, r, &cpsr) && !memcmp(g.vram, "ABABABAB", 8));
    memcpy(g.ewram, rl, sizeof rl);
    assert(gba_bios_swi(&g, 0x15, r, &cpsr) && !memcmp(g.vram, "AAAABC", 6));
    gba_write32(&g, src, 0x12345678);
    r[1] = dst; r[2] = 9 | (1u << 24);
    assert(gba_bios_swi(&g, 12, r, &cpsr));
    for (unsigned word = 0; word < 16; ++word)
        assert(gba_read32(&g, dst + word * 4) == 0x12345678);
    assert(gba_read32(&g, dst + 16 * 4) == 0);
    assert(gba_bios_swi(&g, 5, r, &cpsr) && g.halted && gba_bios_waiting(&g));
    gba_write16(&g, 0x03007ff8, 1);
    assert(!gba_bios_waiting(&g) && !g.halted);
    gba_write8(&g, 0x03007ffa, 1);
    assert(gba_bios_swi(&g, 0, r, &cpsr) && r[15] == src && cpsr == 0x1f && r[13] == 0x03007f00);
}

static void dma3(uint32_t src, uint32_t dst, unsigned count, unsigned flags)
{
    gba_write32(&g, 0x040000d4, src);
    gba_write32(&g, 0x040000d8, dst);
    gba_write32(&g, 0x040000dc, count | (flags << 16));
}

#include "gba_runtime_vectors.h"

static void dma_and_timers(void)
{
    const uint32_t src = 0x02000000, dst = 0x03000000;
    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    gba_write32(&g, src, 0xddcc1234);
    gba_write32(&g, src + 4, 0xffee5678);
    dma3(src, dst, 2, 0xc400);
    assert(gba_read32(&g, dst) == 0xddcc1234 && gba_read32(&g, dst + 4) == 0xffee5678);
    assert((gba_read16(&g, 0x040000de) & 0x8000) == 0);
    assert(gba_read16(&g, 0x04000202) == 0x800);
    gba_write16(&g, 0x04000202, 0x800);
    assert(!gba_read16(&g, 0x04000202));
    dma3(src, 0x05000000, 1, 0xa260);
    assert(!gba_read16(&g, 0x05000000));
    gba_step(&g, GBA_HDRAW);
    assert(gba_read16(&g, 0x05000000) == 0x1234);
    gba_step(&g, GBA_LINE_CYCLES);
    assert(gba_read16(&g, 0x05000000) == 0xddcc);
    gba_write16(&g, 0x040000de, 0);
    dma3(src + 4, dst + 8, 1, 0x9400);
    assert(!gba_read32(&g, dst + 8));
    gba_step(&g, (GBA_H - 1) * GBA_LINE_CYCLES - GBA_HDRAW);
    assert(g.frames == 1 && gba_read32(&g, dst + 8) == 0xffee5678);

    gba_write16(&g, 0x04000132, 0xc003);
    gba_keys(&g, 1);
    assert(gba_read16(&g, 0x04000130) == 0x3fe && !gba_read16(&g, 0x04000202));
    gba_keys(&g, 3);
    assert(gba_read16(&g, 0x04000202) == 0x1000);
    gba_write16(&g, 0x04000200, 0x1010);
    gba_write16(&g, 0x04000208, 1);
    assert(gba_irq_pending(&g));
    gba_write16(&g, 0x04000202, 0x1000);
    gba_write32(&g, 0x04000104, 0x00c4ffff);
    gba_write32(&g, 0x04000100, 0x0080fffe);
    gba_step(&g, 1);
    assert(!gba_irq_pending(&g) && gba_read16(&g, 0x04000100) == 0xffff);
    gba_step(&g, 1);
    assert(gba_irq_pending(&g) && gba_read16(&g, 0x04000100) == 0xfffe);
}

static void audio(void *unused, int16_t l, int16_t r)
{
    (void)unused;
    assert(l == r && (samples ? l > 0 : l == 0));
    ++samples;
}

static void sound(void)
{
    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    g.audio = audio;
    gba_write16(&g, 0x04000084, 0x80);
    gba_write16(&g, 0x04000082, 0x0304);
    for (unsigned i = 0; i < 16; i += 4) gba_write32(&g, 0x02000000 + i, 0x20202020);
    gba_write32(&g, 0x040000bc, 0x02000000);
    gba_write32(&g, 0x040000c0, 0x040000a0);
    gba_write32(&g, 0x040000c4, 0xb6400000);
    gba_write32(&g, 0x04000100, 0x0080ff00);
    gba_step(&g, 1024);
    assert(samples == 2 && g.fifo[0].sample == 0x20 && g.dma[1].src == 0x02000020);
}

static void capture(void)
{
    gba_init(&g, NULL, 0, GBA_SAVE_NONE, NULL);
    g_fcap_on = 1;
    gba_write16(&g, 0x04000000, 0);
    gba_write16(&g, 0x05000000, 0x001f);
    gba_capture_begin(&g);
    gba_step(&g, GBA_HDRAW);
    gba_write16(&g, 0x05000000, 0x7c00);
    gba_step(&g, GBA_H * GBA_LINE_CYCLES - GBA_HDRAW);
    gba_capture_end(&g);
    assert(g.rgba[0][0] == 0xff0000ff && g.rgba[1][0] == 0xffff0000);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    capture_path = argv[1];
    flash();
    swi();
    cartridge_vectors();
    bios_vectors();
    apu_vectors();
    dma_and_timers();
    sound();
    capture();
    printf("Hardware vectors passed: 5 original groups, %u added vectors\n", vectors);
    return 0;
}
