#ifndef GBA_RUNTIME_H
#define GBA_RUNTIME_H

#include <stddef.h>
#include <stdint.h>

enum {
    GBA_W = 240, GBA_H = 160, GBA_LINES = 228,
    GBA_CLOCK = 16777216, GBA_LINE_CYCLES = 1232, GBA_HDRAW = 960,
    GBA_VRAM = 96 * 1024, GBA_PRAM = 1024, GBA_OAM = 1024,
    GBA_LCD_IO = 0x56, GBA_AUDIO_RATE = 32768
};
typedef enum GbaSave { GBA_SAVE_NONE, GBA_SRAM, GBA_FLASH64, GBA_FLASH128, GBA_EEPROM } GbaSave;
typedef struct GbaLine {
    const uint8_t *vram, *pram, *oam, *io;
    int32_t origin[2][2]; /* effective affine references, after vertical mosaic */
} GbaLine;
typedef struct GbaDma { uint32_t src, dst, initial_dst, count; } GbaDma;
typedef struct GbaTimer { unsigned counter, phase; uint16_t reload; } GbaTimer;
typedef struct GbaFifo { uint8_t data[32]; unsigned read, size; int sample; } GbaFifo;
typedef struct GbaPsg { unsigned phase, position, length, volume, envelope, enabled; } GbaPsg;
typedef struct GbaRtc {
    unsigned data, direction, readable, sio, control, command, bit, length;
    uint8_t bytes[7];
    int64_t offset;
    unsigned weekday_offset;
} GbaRtc;
typedef struct GbaEeprom {
    unsigned size, count, input, output, offset;
    uint8_t bits[81];
} GbaEeprom;
typedef int64_t (*GbaRtcClock)(void);
typedef struct Gba Gba;
typedef void (*GbaVideoLine)(void *, const GbaLine *, unsigned);
typedef void (*GbaAudioSample)(void *, int16_t, int16_t);
struct Gba {
    uint8_t ewram[0x40000], iwram[0x8000], io[0x400];
    uint8_t vram[GBA_VRAM], pram[GBA_PRAM], oam[GBA_OAM];
    uint8_t save[0x20000];
    const uint8_t *rom, *bios;
    size_t rom_size;
    const char *save_name;
    GbaSave save_type;
    unsigned flash_bank, flash_stage, flash_command, flash_id, save_dirty;
    GbaEeprom eeprom;
    GbaRtc rtc;
    GbaRtcClock rtc_clock; /* seconds on the host local calendar, expressed as a UTC epoch */
    uint32_t bus;
    uint32_t rgba[GBA_H][GBA_W];
    int32_t affine[2][2], mosaic_origin[2][2];
    unsigned line, dot, frames, key_irq, halted;
    uint16_t wait_mask;
    GbaDma dma[4];
    GbaTimer timer[4];
    GbaFifo fifo[2];
    GbaPsg psg[4];
    uint8_t wave[2][16];
    unsigned noise, sound_phase, frame_phase, sequencer;
    unsigned sweep_freq, sweep_timer, sweep_enabled, sweep_negated;
    int32_t dc[2];
    GbaVideoLine capture;
    GbaAudioSample audio;
    void *capture_user, *audio_user;
};

static inline uint16_t gba_le16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static inline uint32_t gba_le32(const uint8_t *p)
{
    return gba_le16(p) | ((uint32_t)gba_le16(p + 2) << 16);
}

static inline void gba_put16(uint8_t *p, unsigned v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static inline void gba_put32(uint8_t *p, uint32_t v)
{
    gba_put16(p, v);
    gba_put16(p + 2, v >> 16);
}

static inline int32_t gba_sign28(uint32_t v)
{
    return (int32_t)((v & 0x0fffffffu) ^ 0x08000000u) - 0x08000000;
}

void gba_init(Gba *g, const void *rom, size_t bytes, GbaSave type, const char *save_name);
void gba_save_flush(Gba *g);
int gba_eeprom_mapped(const Gba *g, uint32_t addr);
void gba_eeprom_begin(Gba *g, unsigned count);
void gba_eeprom_end(Gba *g);
const uint8_t *gba_guest_ptr(const Gba *g, uint32_t addr, size_t bytes);
uint8_t gba_read8(Gba *g, uint32_t addr);
uint16_t gba_read16(Gba *g, uint32_t addr);
uint32_t gba_read32(Gba *g, uint32_t addr);
void gba_write8(Gba *g, uint32_t addr, uint8_t value);
void gba_write16(Gba *g, uint32_t addr, uint16_t value);
void gba_write32(Gba *g, uint32_t addr, uint32_t value);

uint16_t gba_io_read(Gba *g, unsigned reg);
void gba_io_write(Gba *g, unsigned reg, unsigned value, unsigned mask);
void gba_step(Gba *g, unsigned cycles);
unsigned gba_next_event(const Gba *g);
void gba_keys(Gba *g, unsigned pressed);
void gba_raise_irq(Gba *g, unsigned flags);
int gba_irq_pending(const Gba *g);
void gba_dma_fifo(Gba *g, unsigned fifo);
int gba_bios_waiting(Gba *g);
int gba_bios_swi(Gba *g, unsigned swi, uint32_t r[16], uint32_t *cpsr);

uint16_t gba_apu_read(const Gba *g, unsigned reg);
void gba_apu_write(Gba *g, unsigned reg, unsigned value, unsigned mask);
void gba_apu_timer(Gba *g, unsigned timer);
void gba_apu_step(Gba *g, unsigned cycles);
void gba_ppu_line(const GbaLine *line, unsigned y, uint32_t rgba[GBA_W], unsigned plant);

#endif
