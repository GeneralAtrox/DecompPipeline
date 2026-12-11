/* The video interface (0xcc002000): the beam position the SDK polls and the display interrupts it waits on, from the
 * time base (NTSC: 525 lines a frame at 59.94 Hz). The frame buffer address the game sets is kept for the presenter.
 * Each retrace the beam passes sets the enabled display interrupts, which hold PI's VI cause until the handler clears them. */
#include "gc.h"
#include "base.h"

#define LINES 525u
static u64 s_last_frame;
static u32 s_retraces, s_xfb;

#define PER_FRAME ((u64)GC_TB_HZ * 1001u / 60000u)

/* VI's cause holds while an enabled display interrupt reports itself */
static void level(void)
{
    int on = 0;
    for (u32 k = 0; k < 4; k++) {
        u32 di = gc_reg(0x2030u + 4u * k, 4);
        on |= (di & 0x90000000u) == 0x90000000u;
    }
    gc_irq_level(GC_PI_VI, on);
}

static u64 beam(u32 *line)
{
    u64 tb = gc_timebase();
    u64 frame = tb / PER_FRAME;
    if (line) *line = (u32)((tb % PER_FRAME) * LINES / PER_FRAME) + 1u;
    if (frame != s_last_frame) {
        s_retraces += (u32)(frame - s_last_frame);
        s_last_frame = frame;
        for (u32 k = 0; k < 4; k++) { /* each display interrupt the game enabled (bit 28) reports itself (bit 31) */
            u32 di = gc_reg(0x2030u + 4u * k, 4);
            if (di & 0x10000000u) gc_reg_set(0x2030u + 4u * k, di | 0x80000000u, 4);
        }
        level();
        gc_si_retrace();
    }
    return frame;
}

void gc_dvd_update(void); /* gc_dvd.c: the read in flight lands when its time has passed */

void gc_vi_update(void)
{
    (void)beam(NULL);
    gc_dvd_update();
}
u64 gc_vi_next_tb(void) { return (gc_timebase() / PER_FRAME + 1u) * PER_FRAME; }

int gc_vi_read(u32 off, int size, u32 *v)
{
    u32 line;
    beam(&line);
    if (off == 0x202Cu) { /* VCT (vertical count) in the high half, HCT in the low */
        *v = size == 4 ? line << 16 | 1u : line;
        return 1;
    }
    if (off == 0x202Eu) {
        *v = 1u;
        return 1;
    }
    return 0;
}

int gc_vi_write(u32 off, u32 v, int size)
{
    if (off == 0x201Cu && size == 4) s_xfb = (v & 0x00FFFFFFu) << ((v >> 28 & 1u) ? 5 : 0); /* TFBL: the shown frame buffer */
    if (off >= 0x2030u && off < 0x2040u) { /* a written display interrupt (whole or a half): what it clears goes */
        gc_reg_set(off, size == 4 ? v & 0x7FFFFFFFu : (off & 2u) || size != 2 ? v : v & 0x7FFFu, size);
        level();
        return 1;
    }
    return 0;
}

u32 gc_vi_retraces(void) { return s_retraces; }
u32 gc_vi_xfb(void) { return s_xfb; }
