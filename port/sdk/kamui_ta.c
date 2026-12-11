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
 *     (0x11000000..) it is a copy into the kit's VRAM; to the YUV converter (0x10800000..0x10ffffff) its bytes are
 *     macroblocks (yuv_input). Then "channel 2 DMA end" (bit 19).
 *   - The YUV converter (TA_YUV_TEX_BASE, TA_YUV_TEX_CTRL): each 16x16 macroblock (YUV420: U 8x8, V 8x8, then Y as four
 *     8x8 blocks, top left, top right, bottom left, bottom right; YUV422: U and V 8x16) becomes YUV422 texels (U Y0 V Y1
 *     a pair) in texture memory at the base, rows of (U size + 1) * 16 texels, macroblocks left to right then down;
 *     TA_YUV_TEX_CNT counts them, and the last of the picture raises "end of YUV" (bit 6). Sofdec's movie frames
 *     (kmLoadYUVTexture) come this way (PenPen).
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
 *   - Palette RAM (PAL_RAM_CTRL, PAL_RAM) and the stride textures' width (TEXT_CONTROL): read at each render start.
 * Not done yet (logged once): the background plane (ISP_BACKGND_T) and fog registers written by translated
 * Kamui, 32-bit-path transfers, the YUV converter's one-texture-a-macroblock mode, TA_LIST_CONT.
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
#define PAL_RAM_CTRL R(0x005f8108u)
#define TEXT_CONTROL R(0x005f80e4u)
#define PAL_RAM R(0x005f9000u)
#define YUV_BASE R(0x005f8148u)
#define YUV_CTRL R(0x005f814cu)
#define YUV_CNT R(0x005f8150u)
#define YUV_IN 0x10800000u
#define YUV_IN_SIZE 0x00800000u
#define IRQ_YUV_END (1u << 6)
#define PAL_ENTRIES 1024u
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
static int g_have_ready, g_open = -1, g_end, g_started;
static u32 g_vtype, g_left, g_pending, g_calls, g_vb, g_scenes, g_dmas, g_time_frames, g_sq_sends, g_raised;
#define REPORT_EVERY 300u /* vertical blanks between the counter lines */

/* "Inside the model" (no nested poll), per host coroutine: a guest thread library (guest_ctx.c) can switch threads
 * inside the kit's vertical-blank wait, and the thread switched to must still have its DMAs and renders seen (PenPen:
 * Sofdec's decoder thread was preempted in that wait; the main thread then waited forever on a YUV DMA). */
#define BUSY_SLOTS 8
static struct { HostCoro *c; int n; } g_busy[BUSY_SLOTS];
static int g_busy_n;
static int busy(void)
{
    if (!g_busy_n) return 0;
    HostCoro *c = host_coro_running();
    for (int i = 0; i < BUSY_SLOTS; i++)
        if (g_busy[i].n && g_busy[i].c == c) return 1;
    return 0;
}
static void busy_enter(void)
{
    HostCoro *c = host_coro_running();
    int free_slot = -1;
    for (int i = 0; i < BUSY_SLOTS; i++) {
        if (g_busy[i].n && g_busy[i].c == c) {
            g_busy[i].n++;
            return;
        }
        if (!g_busy[i].n && free_slot < 0) free_slot = i;
    }
    if (free_slot < 0) port_exit("kamui_ta: more coroutines inside the model than it keeps", 1);
    g_busy[free_slot].c = c, g_busy[free_slot].n = 1, g_busy_n++;
}
static void busy_leave(void)
{
    HostCoro *c = host_coro_running();
    for (int i = 0; i < BUSY_SLOTS; i++)
        if (g_busy[i].n && g_busy[i].c == c && !--g_busy[i].n) g_busy_n--;
}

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

static u8 g_yuv[512];
static u32 g_yuv_have, g_yuv_mbs, g_yuv_ctrl, g_yuv_base;

/* One macroblock (g_yuv) into texture memory: YUV422 texels at the base, the picture's rows (yuv_input). */
static void yuv_block(volatile u32 *r, u32 c)
{
    u32 across = (c & 0x3fu) + 1u, down = ((c >> 8) & 0x3fu) + 1u, in422 = (c >> 24) & 1u;
    u32 mx = g_yuv_mbs % across, my = g_yuv_mbs / across, pitch = across * 32u;
    const u8 *u = g_yuv, *v = g_yuv + (in422 ? 128u : 64u), *yb = g_yuv + (in422 ? 256u : 128u);
    u8 *vram = pvr_vram();
    if (my < down) {
        for (u32 y = 0; y < 16u; y++) {
            u32 at = (g_yuv_base + (my * 16u + y) * pitch + mx * 32u) & 0x7ffffcu;
            if (at + 32u > PVRX_VRAM_SIZE) continue;
            for (u32 x = 0; x < 16u; x += 2u) {
                u32 ci = (in422 ? y : y / 2u) * 8u + x / 2u;
                const u8 *yy = yb + ((y / 8u) * 2u + x / 8u) * 64u + (y % 8u) * 8u + x % 8u;
                u8 *o = vram + at + x * 2u;
                o[0] = u[ci], o[1] = yy[0], o[2] = v[ci], o[3] = yy[1];
            }
            pvr_vram_written(at, 32u);
        }
    }
    r[YUV_CNT] = ++g_yuv_mbs;
    if (g_yuv_mbs >= across * down) g_yuv_mbs = 0, g_pending |= IRQ_YUV_END;
}

/* Bytes to the YUV converter's input: whole macroblocks are converted as they complete. */
static void yuv_input(volatile u32 *r, const u8 *p, u32 n)
{
    u32 c = r[YUV_CTRL], need = (c >> 24) & 1u ? 512u : 384u;
    if (c != g_yuv_ctrl || (r[YUV_BASE] & 0xfffff8u) != g_yuv_base) /* a new picture */
        g_yuv_ctrl = c, g_yuv_base = r[YUV_BASE] & 0xfffff8u, g_yuv_mbs = 0, g_yuv_have = 0;
    if ((c >> 16) & 1u) pvr_todo("kamui_ta: the YUV converter's one texture a macroblock mode");
    while (n) {
        u32 take = need - g_yuv_have < n ? need - g_yuv_have : n;
        memcpy(g_yuv + g_yuv_have, p, take);
        g_yuv_have += take, p += take, n -= take;
        if (g_yuv_have == need) g_yuv_have = 0, yuv_block(r, c);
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
    } else if (dst - YUV_IN < YUV_IN_SIZE) {
        yuv_input(r, (const u8 *)(uintptr_t)src, len);
    } else {
        pvr_todo("kamui_ta: channel 2 DMA to %08x not handled yet (the 32-bit path)", dst);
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
    if (!g_scenes++) pvr_todo("kamui_ta: the background plane (ISP_BACKGND_T) and fog registers are not read yet");
    pvr_set_palette_format(r[PAL_RAM_CTRL]); /* palette RAM as Kamui left it (each changes only what differs) */
    pvr_set_palette(0, (const u32 *)&r[PAL_RAM], PAL_ENTRIES);
    pvr_set_stride((r[TEXT_CONTROL] & 31u) * 32u); /* stride textures' row width (Sofdec's movie frames) */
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
    if (!r || !g_started || busy()) return;
    busy_enter();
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
    busy_leave();
}

static void any_call(u32 target, void *arg)
{
    (void)target, (void)arg;
    if (busy()) return;
    u32 vb = port_vblank_count();
    if (vb != g_vb) {
        g_vb = vb, g_calls = 0;
    } else if (++g_calls >= CALLS_A_FRAME) { /* a frame of CPU time with no wait for the vertical blank */
        if (!g_time_frames++)
            port_log("kamui_ta: %u guest calls with no vertical blank: a frame of CPU time passed (logged once)\n",
                     CALLS_A_FRAME);
        busy_enter();
        port_wait_vblank();
        busy_leave();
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
    } else if (phys - YUV_IN < YUV_IN_SIZE) {
        yuv_input(guest_hw_regs(), (const u8 *)block, 32u);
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
