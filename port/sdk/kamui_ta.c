/* Platform layer: the PowerVR's Tile Accelerator input, list ends and render start as Kamui 1.03's translated hardware
 * code drives them (kamui_hw.c's companion: a Kamui the kit's kamui1_* / kamui2_* modules are not set up for). Bring-up
 * only: emulated hardware, listed in docs/RUNTIME_TARGET.md's emulated-layers table.
 *
 * What Kamui does: it writes each scene's parameters into RAM buffers and hands them to the TA by channel 2 DMA
 * (kmiDMAtoTARequest: DMAC SAR2, SB_C2DSTAT 0x10000000, SB_C2DLEN, then SB_C2DST = 1), queueing the next transfer until
 * its interrupt handler sees "channel 2 DMA end"; the handler counts the TA's "end of list" interrupts, and once every
 * list it opened has ended, the vertical blank after starts the render (STARTRENDER), whose "render end" interrupt ends
 * the scene; the scene's render call waits in a loop on that. TA_LIST_INIT opens the next scene.
 *
 * Here: the register block is plain storage (guest_mem.c), so nothing happens at a write. The writes are looked at
 * after the fact, at points where the console would take an interrupt: before each guest call translator C makes
 * (tx_rt.c port_hook_call at address 0: the transfer's own function has returned by then, as Kamui masks interrupts
 * inside it), at each kit vertical blank, and in kmiReadRegister. Then:
 *   - SB_C2DST = 1: the transfer happens at once. To the TA (0x10000000..0x107fffff) its words are split into the lists
 *     the way the TA reads them (a polygon or sprite header opens the list its PCW names; sizes as ta_parse.c reads
 *     them; an end of list closes it and raises that list's end interrupt); to texture memory's 64-bit path
 *     (0x11000000..) it is a copy into the kit's VRAM. Then "channel 2 DMA end" (bit 19).
 *   - A store-queue send whose QACR selects area 4 (Kamui's vertex writers): the 32 bytes are the TA's input, or
 *     texture memory's on its 64-bit path (sq_sent, given to guest_mem.c's port_sq_away: the play build's
 *     store-queue helpers, port/tools/tx_sqfast.py, send no such block to RAM).
 *   - An end of list with no list open (Kamui ends an empty list with a bare end word each frame) raises the end
 *     interrupt of the list its PCW names, as the TA does.
 *   - TA_LIST_INIT bit 31: a new scene; lists not drawn yet are kept to be drawn at the next render start.
 *   - STARTRENDER written: the lists are drawn through pvr_render (one pass, autosort unless ISP_FEED_CFG says presort,
 *     depth cleared) and shown, then "render end" (bits 0..2).
 *   - Interrupts go to Kamui's handler through kamui_hw_raise, one call with every bit pending.
 *   - Time passes while the CPU works: a wait loop on a word the handler changes (the render call's) needs vertical
 *     blanks to come, which the port only makes when something waits for one. CALLS_A_FRAME guest calls with no
 *     vertical blank count as a frame of CPU time: the hook waits for the next vertical blank then (deterministic: it
 *     counts calls, not host time).
 * Not done yet (logged once): the background plane (ISP_BACKGND_T), fog and palette registers written by translated
 * Kamui, YUV and 32-bit-path transfers, TA_LIST_CONT.
 *
 * Needs: translator C (port_hook_call is tx/tx_rt.c's); started by kamui_hw.c when Kamui registers its handler. */
#include <stdlib.h>
#include <string.h>
#include "game.h"
#include "platform.h"
#include "port.h"
#include "pvr.h"

#define R(phys) (((phys) - 0x005f0000u) / 4u)
#define SB_C2DSTAT R(0x005f6800u)
#define SB_C2DLEN R(0x005f6804u)
#define SB_C2DST R(0x005f6808u)
#define STARTRENDER R(0x005f8014u)
#define ISP_FEED_CFG R(0x005f8098u)
#define TA_LIST_INIT R(0x005f8144u)
#define DMAC_SAR2 0xffa00020u
#define IRQ_RENDER_END 0x7u
#define IRQ_DMA2_END (1u << 19)
#define TA_BASE 0x10000000u
#define TA_POLY_SIZE 0x00800000u
#define TEX64_BASE 0x11000000u
#define AREA_MASK 0x1fffffffu
#define CALLS_A_FRAME 100000u
#define ROUNDS 16
#define SPRITE_TYPE 15u
#define MODVOL_TYPE 17u

void kamui_hw_raise(u32 bits);

typedef struct List {
    u32 *w;
    u32 n, cap;
} List;

static const u32 k_end_bit[PVRX_LISTS] = {1u << 7, 1u << 8, 1u << 9, 1u << 10, 1u << 21};
static List g_list[PVRX_LISTS], g_ready[PVRX_LISTS], g_pre; /* this scene's lists; a scene not drawn; before a list */
static int g_have_ready, g_open = -1, g_end, g_busy, g_started;
static u32 g_vtype, g_left, g_pending, g_calls, g_vb, g_scenes, g_dmas, g_time_frames, g_sq_sends, g_raised;
#define REPORT_EVERY 300u /* vertical blanks between the counter lines */

static void append(List *l, const u32 *w, u32 n)
{
    if (l->n + n > l->cap) {
        u32 cap = l->cap ? l->cap * 2u : 4096u;
        while (cap < l->n + n) cap *= 2u;
        u32 *p = (u32 *)realloc(l->w, cap * 4u);
        if (!p) return;
        l->w = p, l->cap = cap;
    }
    memcpy(l->w + l->n, w, n * 4u);
    l->n += n;
}

/* A parameter starts at w: its words, and the list it goes to (opened by a header). */
static u32 param_start(const u32 *w)
{
    u32 pcw = w[0], type = pcw >> 29;
    g_end = type == 0u;
    if (g_end && g_open < 0 && ((pcw >> 24) & 7u) < PVRX_LISTS) /* an empty list: the end names it (Kamui's every frame) */
        g_pending |= k_end_bit[(pcw >> 24) & 7u];
    if (type == 4u || type == 5u) {
        if (g_open < 0) {
            u32 l = (pcw >> 24) & 7u;
            if (l >= PVRX_LISTS) pvr_todo("kamui_ta: a header names list type %u", l), l = 0u;
            g_open = (int)l;
            append(&g_list[l], g_pre.w, g_pre.n);
            g_pre.n = 0;
        }
        if (g_open == PVRX_LIST_OPAQUE_MOD || g_open == PVRX_LIST_TRANS_MOD) return g_vtype = MODVOL_TYPE, 8u;
        if (type == 5u) return g_vtype = SPRITE_TYPE, 8u;
        g_vtype = ta_vertex_type(pcw);
        return ta_header_words(pcw);
    }
    if (type == 7u) return g_vtype >= SPRITE_TYPE ? 16u : ta_vertex_words(g_vtype);
    return 8u;
}

static void ta_input(const u32 *w, u32 n)
{
    while (n) {
        if (!g_left) g_left = param_start(w);
        u32 take = n < g_left ? n : g_left;
        if (g_open >= 0) append(&g_list[g_open], w, take);
        else if ((w[0] >> 29) == 1u || (w[0] >> 29) == 2u) append(&g_pre, w, take); /* a clip before any list */
        w += take, n -= take, g_left -= take;
        if (!g_left && g_end && g_open >= 0) {
            g_pending |= k_end_bit[g_open];
            g_open = -1;
        }
    }
}

static void dma(volatile u32 *r)
{
    u32 dst = r[SB_C2DSTAT] & AREA_MASK, len = r[SB_C2DLEN] & ~3u;
    u32 src = guest_fold(*(volatile u32 *)(uintptr_t)DMAC_SAR2);
    if (!g_dmas++) port_log("kamui_ta: first channel 2 DMA: %u bytes from %08x to %08x\n", len, src, dst);
    if (!len) {
    } else if (!guest_is_ram(src) || !guest_is_ram(src + len - 1u)) {
        pvr_todo("kamui_ta: channel 2 DMA from %08x, not RAM: skipped", src);
    } else if (dst - TA_BASE < TA_POLY_SIZE) {
        ta_input((const u32 *)(uintptr_t)src, len / 4u);
    } else if (dst - TEX64_BASE < PVRX_VRAM_SIZE && dst - TEX64_BASE + len <= PVRX_VRAM_SIZE) {
        memcpy(pvr_vram() + (dst - TEX64_BASE), (const void *)(uintptr_t)src, len);
        pvr_vram_written(dst - TEX64_BASE, len);
    } else {
        pvr_todo("kamui_ta: channel 2 DMA to %08x not handled yet (YUV or the 32-bit path)", dst);
    }
    r[SB_C2DLEN] = 0u;
}

static void list_init(void)
{
    int any = 0;
    for (u32 l = 0; l < PVRX_LISTS; l++) any |= g_list[l].n != 0u;
    if (any && !g_have_ready) { /* the scene before was never drawn: it is what the next render start draws */
        for (u32 l = 0; l < PVRX_LISTS; l++) {
            List t = g_ready[l];
            g_ready[l] = g_list[l];
            g_list[l] = t;
        }
        g_have_ready = 1;
    }
    for (u32 l = 0; l < PVRX_LISTS; l++) g_list[l].n = 0;
    g_pre.n = 0;
    g_open = -1, g_left = 0, g_end = 0;
}

static void render(volatile u32 *r)
{
    List *src = g_have_ready ? g_ready : g_list;
    PvrPass pass;
    memset(&pass, 0, sizeof pass);
    for (u32 l = 0; l < PVRX_LISTS; l++) {
        pass.start[l] = (u32)(uintptr_t)src[l].w;
        pass.end[l] = pass.start[l] + src[l].n * 4u;
        src[l].n = 0;
    }
    g_have_ready = 0;
    pass.autosort = !(r[ISP_FEED_CFG] & 1u);
    pass.z_clear = 1;
    if (!g_scenes++) pvr_todo("kamui_ta: the background plane (ISP_BACKGND_T), fog and palette registers are not read yet");
    pvr_render(&pass, 1u);
    gfx_present();
    if (g_scenes <= 3u) port_log("kamui_ta: scene %u drawn at vblank %u\n", g_scenes - 1u, port_vblank_count());
}

/* At each kit vertical blank (kamui_hw.c, after Kamui's handler): every REPORT_EVERY, what the model has done. */
void kamui_ta_vblank(void)
{
    u32 vb = port_vblank_count();
    if (g_started && vb && vb % REPORT_EVERY == 0u)
        port_log("kamui_ta: vblank %u: %u scenes drawn, %u store-queue sends, %u DMAs, %u interrupt calls, %u frames of CPU "
                 "time with no wait\n", vb, g_scenes, g_sq_sends, g_dmas, g_raised, g_time_frames);
    kamui_ta_poll();
}

void kamui_ta_poll(void)
{
    volatile u32 *r = guest_hw_regs();
    if (!r || g_busy || !g_started) return;
    g_busy = 1;
    for (int i = 0; i < ROUNDS; i++) {
        if (r[TA_LIST_INIT] & 0x80000000u) r[TA_LIST_INIT] = 0u, list_init();
        if (r[SB_C2DST] & 1u) dma(r), r[SB_C2DST] = 0u, g_pending |= IRQ_DMA2_END;
        if (r[STARTRENDER]) r[STARTRENDER] = 0u, render(r), g_pending |= IRQ_RENDER_END;
        if (!g_pending) break;
        u32 bits = g_pending;
        g_pending = 0;
        g_raised++;
        kamui_hw_raise(bits);
    }
    g_busy = 0;
}

static void any_call(u32 target, void *arg)
{
    (void)target, (void)arg;
    if (g_busy) return;
    u32 vb = port_vblank_count();
    if (vb != g_vb) {
        g_vb = vb, g_calls = 0;
    } else if (++g_calls >= CALLS_A_FRAME) { /* a frame of CPU time with no wait for the vertical blank */
        if (!g_time_frames++)
            port_log("kamui_ta: %u guest calls with no vertical blank: a frame of CPU time passed (logged once)\n",
                     CALLS_A_FRAME);
        g_busy = 1;
        port_wait_vblank();
        g_busy = 0;
        g_vb = port_vblank_count(), g_calls = 0;
    }
    kamui_ta_poll();
}

/* A store-queue send to area 4 (guest_mem.c port_sq_away): the 32 bytes at phys, the TA's or texture memory's. */
static void sq_sent(u32 phys, const u32 *block)
{
    if (!g_sq_sends++) port_log("kamui_ta: first store-queue send to the TA (%08x)\n", phys);
    if (phys - TA_BASE < TA_POLY_SIZE) {
        ta_input(block, 8u);
    } else if (phys - TEX64_BASE < PVRX_VRAM_SIZE && phys - TEX64_BASE + 32u <= PVRX_VRAM_SIZE) {
        memcpy(pvr_vram() + (phys - TEX64_BASE), block, 32u);
        pvr_vram_written(phys - TEX64_BASE, 32u);
    } else {
        pvr_todo("kamui_ta: a store-queue send to %08x not handled yet", phys);
    }
}

void kamui_ta_start(void)
{
    if (g_started) return;
    g_started = 1;
    port_sq_set_ta(sq_sent);
    port_hook_call(0u, any_call, NULL, NULL);
    port_log("kamui_ta: the TA's DMA input, list ends and render start are looked at before each guest call (bring-up)\n");
}
