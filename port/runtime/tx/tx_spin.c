/* The spin words of translator C (game.json's sources name one with port_spin_word) and the display's SPG_STATUS: see
 * rd32 in tx_rt.c. */
#include <stdint.h>
#include <string.h>
#include "platform.h"
#include "port.h"
#include "tx_rt.h"
#include "../aica_arm.h"

/* A word the game busy-waits on until an interrupt handler changes it (the game's sources name it: port_spin_word),
 * in a loop the judge's TcSpin cannot turn into tc_spin (it stores counters each pass). Read SPIN_READS times
 * unchanged within one vertical blank, the read waits for the next one, as the interrupt comes while the console
 * spins (sdk/ac_digi.c's rule for a polled voice). Up to SPIN_WORDS words; none unless a game names one. */
#define SPIN_WORDS 4
#define SPIN_READS 64u
#define AREA_MASK 0x1fffffffu
volatile int port_tx_spin_on; /* tx_rt.c's rd32 looks a word up while one is named */
/* tc_rt_inline.h's rd32 goes out of line only for an address these match: a game that named one word used to send every
 * read of translated C through two calls (14% of the samples of a game's fight). With no words named, the mask just
 * matches the PVR words handled here and a few neighbouring registers. */
#define SPG_STATUS 0x005f810cu
#define PVR_READ_MASK (AREA_MASK & ~((SPG_STATUS ^ PVR_CHIP_ID) | (SPG_STATUS ^ PVR_CHIP_REVISION)))
u32 port_tx_spin_bits = SPG_STATUS & PVR_READ_MASK, port_tx_spin_mask = PVR_READ_MASK;
static u32 g_spin_word[SPIN_WORDS] = {AREA_MASK, AREA_MASK, AREA_MASK, AREA_MASK}, g_spin_value[SPIN_WORDS],
                                      g_spin_reads[SPIN_WORDS], g_spin_blank[SPIN_WORDS];

/* The sound RAM (physical 0x00800000..0x009fffff, any area) while port_tx_sound_poll is on (runtime/aica_trap.c). */
#define SOUND_BASE 0x00800000u
#define SOUND_MASK 0x1fe00000u
static int g_sound;
static u32 g_sound_last = AREA_MASK;

/* SPG_STATUS (physical 0x005f810c, any area): the display's beam position, which a game waits on for a new frame (a game waits for
 * the scan line field, mask 0x3ff, to reach 0 and leave it; another reads the field bit). The
 * port has no beam, so the kit's frame clock drives it: the first read after each vertical blank gives line 0, each
 * further read within that blank moves the line on by one (0..SPG_LINES-1, an NTSC frame's 525), and the read that
 * would pass the last line waits for the kit's next vertical blank and gives line 0. The vertical sync bit is set from
 * the first blank line and the field bit flips each frame, as sdk/kamui_hw.c's SYNC_STATUS. A game reading it a few
 * times a frame never waits; a busy-poll waits at most one frame, on the real clock or the fixed one alike. The judge
 * keeps the register as storage (TcHw.block): a function that polls it is unproven, as before. */
#define SPG_LINES 525u
#define SPG_BLANK_LINE 480u
#define SPG_VSYNC 0x2000u
#define SPG_FIELD 0x400u
static u32 g_spg_line, g_spg_field, g_spg_blank = 0xffffffffu;

static u32 spg_read(void)
{
    u32 blank = port_vblank_count();
    int rollover = blank == g_spg_blank && ++g_spg_line >= SPG_LINES;
    u32 rollover_status = g_spg_field ? 0u : SPG_FIELD;
    if (rollover) {
        port_wait_vblank();
        blank = port_vblank_count();
    }
    if (blank != g_spg_blank) {
        g_spg_blank = blank;
        g_spg_line = 0u;
        g_spg_field ^= 1u;
    }
    /* Vblank callbacks can already have sampled and advanced the new frame's beam. */
    if (rollover) return rollover_status;
    return g_spg_line | (g_spg_line >= SPG_BLANK_LINE ? SPG_VSYNC : 0u) | (g_spg_field ? SPG_FIELD : 0u);
}

/* rd32's out-of-line pattern: the bits the PVR reads, every named word and (g_sound) the sound RAM share. */
static void set_pattern(void)
{
    u32 base = g_sound ? SOUND_BASE : g_spin_word[0], mask = g_sound ? SOUND_MASK : AREA_MASK;
    mask &= PVR_READ_MASK & ~(SPG_STATUS ^ base);
    for (int j = 0; j < SPIN_WORDS && g_spin_word[j] != AREA_MASK; j++) mask &= ~(g_spin_word[j] ^ base);
    port_tx_spin_mask = mask;
    port_tx_spin_bits = base & mask;
    port_tx_spin_on = 1;
}

void port_spin_word(u32 addr)
{
    for (int i = 0; i < SPIN_WORDS; i++) {
        if (g_spin_word[i] != AREA_MASK && g_spin_word[i] != (addr & AREA_MASK)) continue;
        g_spin_word[i] = addr & AREA_MASK;
        set_pattern();
        port_log("tx: spin word %08x: a read unchanged %u times within a vertical blank waits for the next\n", addr,
                 SPIN_READS);
        return;
    }
    port_log("tx: spin word %08x not kept (%d words at most)\n", addr, SPIN_WORDS);
}

/* The game's own sound driver runs on the kit's ARM7 (aica_trap.c): a 32-bit read of the sound RAM by translator C is
 * looked at, and the same word read twice in a row (a wait on a word the driver sets) lets the driver's time pass
 * (aica_arm_poll: a slice ahead of the mix, at most a blank's worth, then the next vertical blank), as Power Stone
 * 2's accessor does for the words it knows. A copy reads each word once, so it runs no ARM. Off: as before. */
void port_tx_sound_poll(int on)
{
    if (g_sound == !!on) return;
    g_sound = !!on;
    g_sound_last = AREA_MASK;
    set_pattern();
    port_log("tx: sound-RAM waits %s\n", on ? "let the ARM7's driver run" : "off");
}

static u32 sound_read(u32 addr, u32 value)
{
    if ((addr & AREA_MASK) != g_sound_last) {
        g_sound_last = addr & AREA_MASK;
        return value;
    }
    aica_arm_poll();
    return *(const volatile u32 *)(uintptr_t)addr;
}

static u32 spin_read(int i, u32 addr, u32 value)
{
    u32 blank = port_vblank_count();
    if (value != g_spin_value[i] || blank != g_spin_blank[i]) {
        g_spin_value[i] = value;
        g_spin_blank[i] = blank;
        g_spin_reads[i] = 0;
    } else if (++g_spin_reads[i] >= SPIN_READS) {
        port_wait_vblank();
        g_spin_reads[i] = 0;
        g_spin_blank[i] = port_vblank_count();
        value = *(const volatile u32 *)(uintptr_t)addr;
        g_spin_value[i] = value;
    }
    return value;
}

u32 port_tx_spin_read(u32 addr, u32 value)
{
    u32 phys = addr & AREA_MASK;
    if (phys == SPG_STATUS) return spg_read();
    /* A board reset can clear the backing words. The chip identity is read-only. */
    if (phys == PVR_CHIP_ID) return PVR_CHIP_ID_VALUE;
    if (phys == PVR_CHIP_REVISION) return PVR_CHIP_REVISION_VALUE;
    if (g_sound && ((addr & AREA_MASK) - SOUND_BASE) < 0x00200000u) return sound_read(addr, value);
    for (int i = 0; i < SPIN_WORDS && g_spin_word[i] != AREA_MASK; i++)
        if ((addr & AREA_MASK) == g_spin_word[i]) return spin_read(i, addr, value);
    return value;
}

/* A tight wait on a word (port/tools/tx_spin_poll.py, every Dreamcast build): a loop of translated C whose pass only reads
 * one constant RAM address, `do { } while (r4 == rd32(K));`, reads it here. The same address read SPIN_READS times
 * unchanged within one vertical blank waits for the next one and reads it again (spin_read's rule, with no word named:
 * Kamui's kmStopDisplayFrameBuffer waits on the frame count its vertical-blank handler steps). */
#define POLL_LOGGED_WORDS 16
unsigned int port_tx_spin_poll(unsigned int addr, unsigned int value, unsigned int size)
{
    static u32 last_addr = AREA_MASK, last_value, last_blank, reads, logged[POLL_LOGGED_WORDS];
    static int nlogged;
    u32 blank = port_vblank_count();
    if (addr != last_addr || value != last_value || blank != last_blank) {
        last_addr = addr, last_value = value, last_blank = blank, reads = 0;
        return value;
    }
    if (++reads < SPIN_READS) return value;
    {
        int i = 0;
        while (i < nlogged && logged[i] != addr) i++;
        if (i == nlogged && nlogged < POLL_LOGGED_WORDS) {
            logged[nlogged++] = addr;
            port_log("tx: wait on %08x: read unchanged %u times within a vertical blank, the next waits for the next "
                     "blank\n", addr, SPIN_READS);
        }
    }
    port_wait_vblank();
    reads = 0;
    last_blank = port_vblank_count();
    value = size == 1u ? *(const volatile u8 *)(uintptr_t)addr : size == 2u ? *(const volatile u16 *)(uintptr_t)addr
                       : *(const volatile u32 *)(uintptr_t)addr;
    last_value = value;
    return value;
}

/* A poll by call: a guest function that calls nothing, called again and again with the same arguments and giving the same
 * result, with no other guest call between, is a loop waiting for an interrupt to change what it reads. A drive library's
 * retry loop around a read request is one: its delay loop between tries counts a register down, which the C compiler
 * drops, so no time passed and the vertical blank whose handler frees the drive never came (Hydro Thunder's race load
 * gave up after 20000 tries within one blank). POLL_CALLS such calls within one vertical blank and the next one waits
 * for the next blank, as spin_read does for a word. Each function is logged the first time. */
#define POLL_CALLS 256u
#define POLL_LOGGED 16
uint32_t port_tx_call_seq;

void port_tx_poll_call(u32 target, const PortTcArgs *a, u32 r0, u32 seq)
{
    static u32 last_target, last_r[4], last_r0, last_seq, last_blank, calls, logged[POLL_LOGGED];
    static int nlogged;
    u32 blank;
    if (seq != port_tx_call_seq) { /* the callee made calls of its own */
        last_target = 0;
        return;
    }
    blank = port_vblank_count();
    if (target != last_target || seq != last_seq + 1u || r0 != last_r0 || blank != last_blank ||
        memcmp(a->r, last_r, sizeof last_r))
        calls = 0;
    else if (++calls >= POLL_CALLS) {
        int i = 0;
        while (i < nlogged && logged[i] != target) i++;
        if (i == nlogged && nlogged < POLL_LOGGED) {
            logged[nlogged++] = target;
            port_log("tx: call %08x polled %u times within a vertical blank (same arguments, same result): the next waits "
                     "for the next blank\n", target, POLL_CALLS);
        }
        port_wait_vblank();
        calls = 0;
        blank = port_vblank_count();
    }
    last_target = target, last_r0 = r0, last_seq = seq, last_blank = blank;
    memcpy(last_r, a->r, sizeof last_r);
}

/* Readable C's way to a spin word (gen_port.py: game.json spin_words): the word's address, after one read of it counted
 * as translator C's rd32 counts it, so a readable loop waiting on it waits for the next vertical blank as the
 * translated loop does. Named on first use, so the game's sources need not call port_spin_word for it. */
volatile void *port_rd_spin(unsigned int addr)
{
    static u32 named[SPIN_WORDS];
    static int nnamed;
    int i = 0;
    while (i < nnamed && named[i] != (addr & AREA_MASK)) i++;
    if (i == nnamed && nnamed < SPIN_WORDS) {
        port_spin_word(addr);
        named[nnamed++] = addr & AREA_MASK;
    }
    port_tx_spin_read(addr, *(const volatile u32 *)(uintptr_t)addr);
    return (volatile void *)(uintptr_t)addr;
}
