/* Platform layer: Kamui's lowest hardware calls (kmiReadRegister, kmiRegisterPhIntHandler, kmiWaitVlank), for a Kamui
 * whose drawing still runs as translated library C (a game the kit's kamui1_* / kamui2_* modules are not set up for).
 * Bring-up only: emulated hardware, listed in docs/RUNTIME_TARGET.md's emulated-layers table.
 *
 * kmiWriteRegister stores the word and lets kamui_ta.c act on it at once.
 *
 * The chip's identity: Kamui's device set-up (kmiInitializeDevice) reads the PowerVR's CHIP_ID (0x005f8000) and
 * CHIP_REVISION (0x005f8004) and loops forever unless they name core 6, a retail console's (0x17fd11db, revision
 * 0x11 or later; Kamui 1 source, hwinit). The register block is plain storage in the port (guest_mem.c), which Kamui's
 * own board reset writes 0 into, so the two reads answer the retail values here; every other register reads what was
 * last stored.
 *
 * The scan line: SYNC_STATUS (0x005f810c) is the display's free-running position, which Kamui waits on (its video set-up
 * waits for the line to leave 0 and come back to it: one whole frame). The port has no beam, so each read here moves
 * the line on by one, 0..LINES-1 (an NTSC frame's 525), with the vertical sync bit set from the first blank line and
 * the field bit flipping each frame; the read that wraps the line to 0 waits for the kit's next vertical blank, so a
 * frame waited for this way takes the kit's frame, on the real clock or the fixed one alike.
 *
 * The vertical blank: Kamui puts its interrupt handler at VBR + 0x224 (the level 6 vector of Shinobi's table) and
 * counts vertical blanks in it (vsync_count), which kmiWaitVlank and the frame flip wait on. The kit calls the
 * registered handler directly at each vertical blank, with bit 3 of the interrupt status register set while it runs.
 * The interrupted SH-4 state is restored afterward so Kamui's handler cannot leave G2 interrupts masked. The
 * other sources (render end, TA list ends, channel 2 DMA end) come from kamui_ta.c, through kamui_hw_raise.
 * kmiWaitVlank waits for the kit's next vertical blank, which runs the handler, instead of spinning on the count.
 *
 * Needs from the game's headers: none. The prototypes use plain C types only, so a game whose registry has these
 * names from the library matcher (targets/dreamcast_sh4/tools/libmatch.py) gets this module without a hand step
 * (port/tools/sdk_auto.py). Needs kit modules: kamui_ta. */
#include "game.h"
#include "platform.h"
#include "port.h"
#include "sh4_context.h"

#define PVR_REGS 0xa05f8000u
#define CHIP_ID 0x000
#define CHIP_REVISION 0x004
#define CORE6_CHIP_ID 0x17fd11dbu
#define CORE6_REVISION 0x11u
#define SYNC_STATUS 0x10c
#define LINES 525u
#define BLANK_LINE 480u
#define SYNC_VSYNC 0x2000u
#define SYNC_FIELD 0x400u
#define INT_STATUS (0x6900u / 4u) /* SB_ISTNRM, in the kit's unguarded register view */
#define INT_VBLANK_IN 0x08u

static u32 g_handler;  /* the guest address of Kamui's interrupt handler, 0 before it registers one */
static int g_task;
void kamui_ta_start(void);
void kamui_ta_poll(void);
void kamui_ta_vblank(void);
static u32 g_line, g_field; /* SYNC_STATUS's scan line and field (header comment) */

static u32 sync_status(void)
{
    if (++g_line >= LINES) {
        g_line = 0u;
        g_field ^= 1u;
        port_wait_vblank();
    }
    return g_line | (g_line >= BLANK_LINE ? SYNC_VSYNC : 0u) | (g_field ? SYNC_FIELD : 0u);
}

u32 kmiReadRegister(s32 reg)
{
    if (reg == CHIP_ID) return CORE6_CHIP_ID;
    if (reg == CHIP_REVISION) return CORE6_REVISION;
    if (reg == SYNC_STATUS) return sync_status();
    kamui_ta_poll(); /* a write Kamui reads back (TA_LIST_INIT) has been acted on */
    return *(volatile u32 *)(uintptr_t)(PVR_REGS + (u32)reg);
}

/* Kamui's handler with the interrupt status register showing bits, cleared after it. */
void kamui_hw_raise(u32 bits)
{
    if (!g_handler) return;
    volatile u32 *r = guest_hw_regs();
    if (!r) return;
    Sh4Context context;
    sh4_context_save(&context);
    /* This callback services the supplied Kamui sources. Keep other Holly sources pending for their dispatchers. */
    u32 pending = r[INT_STATUS];
    r[INT_STATUS] = bits;
    ((s32(*)(void))(uintptr_t)guest_fold(g_handler))();
    r[INT_STATUS] = pending | (r[INT_STATUS] & ~bits);
    sh4_context_load(&context);
}

static void vblank(void *unused)
{
    (void)unused;
    kamui_hw_raise(INT_VBLANK_IN);
    kamui_ta_vblank(); /* the handler starts a render at the vertical blank */
}

void kmiRegisterPhIntHandler(u32 handler)
{
    g_handler = handler;
    holly_sdk_vblank(handler != 0);
    if (!g_task) {
        port_add_vblank_task(vblank, NULL);
        g_task = 1;
    }
    kamui_ta_start();
    port_log("kamui_hw: interrupt handler %08x called at each vertical blank (bring-up)\n", handler);
}

/* A register write: stored, then looked at by kamui_ta.c (STARTRENDER, TA_LIST_INIT). Kamui returns 1. */
u32 kmiWriteRegister(s32 reg, u32 value)
{
    *(volatile u32 *)(uintptr_t)(PVR_REGS + (u32)reg) = value;
    kamui_ta_poll();
    return 1;
}

void kmiWaitVlank(void) { port_wait_vblank(); }
