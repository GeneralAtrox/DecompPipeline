/* The spin words of translator C (game.json's sources name one with port_spin_word): see rd32 in tx_rt.c. */
#include <stdint.h>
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
 * read of translated C through two calls (14% of the samples of a game's fight). None named: all-ones, matching
 * only that address, whose read is the same either way. */
u32 port_tx_spin_bits = 0xffffffffu, port_tx_spin_mask = 0xffffffffu;
static u32 g_spin_word[SPIN_WORDS] = {AREA_MASK, AREA_MASK, AREA_MASK, AREA_MASK}, g_spin_value[SPIN_WORDS],
                                      g_spin_reads[SPIN_WORDS], g_spin_blank[SPIN_WORDS];

/* The sound RAM (physical 0x00800000..0x009fffff, any area) while port_tx_sound_poll is on (runtime/aica_trap.c). */
#define SOUND_BASE 0x00800000u
#define SOUND_MASK 0x1fe00000u
static int g_sound;
static u32 g_sound_last = AREA_MASK;

/* rd32's out-of-line pattern: the bits every named word and (g_sound) the sound RAM share. */
static void set_pattern(void)
{
    u32 base = g_sound ? SOUND_BASE : g_spin_word[0], mask = g_sound ? SOUND_MASK : AREA_MASK;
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
    if (g_sound && ((addr & AREA_MASK) - SOUND_BASE) < 0x00200000u) return sound_read(addr, value);
    for (int i = 0; i < SPIN_WORDS && g_spin_word[i] != AREA_MASK; i++)
        if ((addr & AREA_MASK) == g_spin_word[i]) return spin_read(i, addr, value);
    return value;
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
