/* Platform layer: a guest thread library's switches (guest_ctx_switch, guest_ctx_switch_b, guest_ctx_switch_irq), the
 * kit's answer for the library naming's shape rows (targets/dreamcast_sh4/tools/ctxshape.py names them wherever the code
 * loads SSR and SPC, stores the next thread into a word and jumps to a core that saves every register and ends in rte).
 *
 * The guest's way: a thread handle points at a word holding the thread's saved stack pointer. A switch saves the whole
 * register set on the running thread's stack, stores that stack pointer through the current-thread word's handle
 * (unless the word is -1: no thread runs), makes the next thread current, loads its stack pointer and pops its frame,
 * returning (rte) to its SPC. A new thread's frame is built by the library with its entry in SPC and its argument in
 * r4. The arming variant (guest_ctx_switch_irq) is called from an interrupt handler: the switch happens when the
 * interrupt returns.
 *
 * The port's way: each thread runs on a host coroutine (platform.h host_coro_*), with its own register file (the
 * translator C's r4..r14, FPU banks, T, GBR, SR, FPSCR) and its own guest stack (tx_rt.c's port_tx_floor). The guest's
 * words are kept as the guest keeps them: the current-thread word, and each handle's stack word (the value the port
 * stores is the guest stack at the switch, as a marker: a thread whose word still holds it is resumed, any other value
 * means the library made the thread anew). The constants are read from the boot file's own code (port_boot_image; the
 * thunks overwrite function starts in guest RAM): the core's two calls must be the plain store `rts; mov.l r5,@r4` and
 * load `rts; mov.l @r4,r0`, and the frame layout comes from the core's pops after the load. A switch armed in an
 * interrupt runs at the end of the vertical blank's tasks (port_add_vblank_task, added after the game's handler's).
 * A new thread whose entry the port has no function for cannot run: the switch returns at once, as one that switched
 * straight back would, and its entry goes to the log as a call with no host function (the Boot step's auto entries
 * then make it a catalog function). A thread whose entry returns ends the run (the guest's PR is 0: a crash there).
 *
 * Needs from the game's headers: none. Plain C types only, so a game whose registry has these names gets this module
 * without a hand step (port/tools/sdk_auto.py). */
#include "game.h"
#include "platform.h"
#include "port.h"
#include "port_dispatch.h"

#define THREADS 16u
#define NONE 0xffffffffu

extern u32 port_sh4_fr[16], port_sh4_xf[16], port_sh4_gs[7], port_sh4_ro[4], port_sh4_lo[4];
u32 sh4_t(void);
void sh4_set_t(u32 v);
u32 sh4_stc_gbr(void);
void sh4_ldc_gbr(u32 v);
u32 sh4_sts_fpscr(void);
void sh4_lds_fpscr(u32 v);
u32 *port_tx_floor(void);
u32 *port_tx_top(void);

typedef struct {
    u32 fr[16], xf[16], gs[7], ro[4], lo[4], t, gbr, sr, fpscr, sp, top;
} Regs;

static struct {
    u32 handle, marker; /* the guest handle; the stack word the port stored when it saved the thread */
    HostCoro *coro;
    Regs regs;
    u32 entry;
} g_thr[THREADS + 1]; /* the last: the context that ran before any thread was current (never resumed) */

static struct {
    int state; /* 0 not read, 1 read, -1 not this shape */
    u32 cur;   /* the current-thread word */
    u32 flag, fpu, spc, r4, ssr, total; /* frame offsets: flag word, FPU block bytes (present when flag == 0) */
    u32 after_fpu;                       /* offsets at or past this one move by fpu when the block is absent */
} g_lib;
static u32 g_pending = NONE;
void guest_ctx_switch(u32 thread);
static int g_task;

static u32 rd32(u32 a) { return *(volatile u32 *)(uintptr_t)guest_fold(a); }
static void wr32(u32 a, u32 v) { *(volatile u32 *)(uintptr_t)guest_fold(a) = v; }

static u16 code16(u32 a)
{
    u32 size = 0;
    const u8 *img = port_boot_image(&size);
    u32 off = guest_fold(a) - PORT_IMAGE_BASE;
    if (!img || off + 2u > size) return 0;
    return (u16)(img[off] | img[off + 1u] << 8);
}
static u32 code32(u32 a) { return code16(a) | (u32)code16(a + 2u) << 16; }
static u32 lit(u32 pc, u16 w) { return code32((pc & ~3u) + 4u + (w & 0xffu) * 4u); }

static void save_regs(Regs *r)
{
    memcpy(r->fr, port_sh4_fr, sizeof r->fr);
    memcpy(r->xf, port_sh4_xf, sizeof r->xf);
    memcpy(r->gs, port_sh4_gs, sizeof r->gs);
    memcpy(r->ro, port_sh4_ro, sizeof r->ro);
    memcpy(r->lo, port_sh4_lo, sizeof r->lo);
    r->t = sh4_t(), r->gbr = sh4_stc_gbr(), r->sr = sh4_stc_sr(), r->fpscr = sh4_sts_fpscr(), r->sp = *port_tx_floor();
    r->top = *port_tx_top();
}

static void load_regs(const Regs *r)
{
    memcpy(port_sh4_fr, r->fr, sizeof r->fr);
    memcpy(port_sh4_xf, r->xf, sizeof r->xf);
    memcpy(port_sh4_gs, r->gs, sizeof r->gs);
    memcpy(port_sh4_ro, r->ro, sizeof r->ro);
    memcpy(port_sh4_lo, r->lo, sizeof r->lo);
    sh4_set_t(r->t), sh4_ldc_gbr(r->gbr), sh4_ldc_sr(r->sr), sh4_lds_fpscr(r->fpscr), *port_tx_floor() = r->sp;
    *port_tx_top() = r->top;
}

/* The guest address the dispatch table gives fn (a function of this module), 0 if none. */
static u32 address_of(PortFn fn)
{
    for (int c = 0; c < port_dispatch_nchunks; c++)
        for (int i = 0; i < *port_dispatch_chunks[c].n; i++)
            if (port_dispatch_chunks[c].rows[i].fn == fn) return port_dispatch_chunks[c].rows[i].addr;
    return 0;
}

/* The core's pops after its load call: the frame layout (g_lib). Returns 0 if they are not the expected shape. */
static int read_frame(u32 pc)
{
    u32 off = 0, fpu = 0, cmp = NONE, k[16];
    int in_fpu = 0, r4 = 0;
    memset(k, 0xff, sizeof k);
    g_lib.spc = g_lib.r4 = g_lib.ssr = NONE;
    for (u32 i = 0; i < 200u; i++, pc += 2u) {
        u16 w = code16(pc);
        u32 n = (w >> 8) & 15u;
        if (w == 0x002bu) break; /* rte */
        if ((w & 0xf000u) == 0xd000u) k[n] = lit(pc, w);
        if ((w & 0xf00fu) == 0x3000u && (n == 0 || ((w >> 4) & 15u) == 0)) cmp = k[n ? n : (w >> 4) & 15u];
        if ((w & 0xff00u) == 0x8800u) cmp = (u32)(s32)(s8)(w & 0xffu); /* cmp/eq #imm,r0 */
        if (((w & 0xff00u) == 0x8b00u || (w & 0xff00u) == 0x8900u) && off == 4u) {
            if ((w & 0xff00u) != 0x8b00u || cmp != 0u) return 0; /* bf past the FPU pops when the flag is not 0 */
            in_fpu = 1;
            continue;
        }
        if ((w & 0xf0ffu) == 0xf0f9u) { /* fmov.s @r15+,frN */
            if (!in_fpu) return 0;
            fpu += 4u, off += 4u;
            continue;
        }
        if (((w & 0xf0ffu) == 0x60f6u || (w & 0xff0eu) == 0x4f06u) && in_fpu) in_fpu = 0, g_lib.after_fpu = off;
        if ((w & 0xf0ffu) == 0x60f6u) { /* mov.l @r15+,Rn */
            if (n == 4u && !r4) g_lib.r4 = off, r4 = 1;
            off += 4u;
        } else if ((w & 0xff0eu) == 0x4f06u) { /* lds.l / ldc.l @r15+ */
            if (w == 0x4f47u) g_lib.spc = off;
            if (w == 0x4f37u) g_lib.ssr = off;
            off += 4u;
        }
    }
    g_lib.flag = 0, g_lib.fpu = fpu, g_lib.total = off;
    return fpu && g_lib.spc != NONE && g_lib.r4 != NONE && g_lib.ssr != NONE;
}

/* The library's constants from its code, once: the switch entry's jump into the core, the core's two calls. */
static int read_lib(void)
{
    u32 e = address_of((PortFn)guest_ctx_switch), k[16], core = 0, calls = 0, store = 0, load = 0, ld[16];
    if (g_lib.state) return g_lib.state > 0;
    g_lib.state = -1;
    memset(k, 0, sizeof k), memset(ld, 0, sizeof ld);
    for (u32 i = 0; e && i < 40u && !core; i++) {
        u16 w = code16(e + 2u * i);
        if ((w & 0xf000u) == 0xd000u) k[(w >> 8) & 15u] = lit(e + 2u * i, w);
        if ((w & 0xf0ffu) == 0x402bu) core = k[(w >> 8) & 15u];
    }
    memset(k, 0, sizeof k);
    for (u32 i = 0, pc = core; core && i < 320u && calls < 2u; i++, pc += 2u) {
        u16 w = code16(pc);
        u32 n = (w >> 8) & 15u, m = (w >> 4) & 15u;
        if ((w & 0xf000u) == 0xd000u) k[n] = lit(pc, w), ld[n] = 0;
        else if ((w & 0xf00fu) == 0x6002u) ld[n] = k[m], k[n] = 0; /* mov.l @Rm,Rn: the word at a constant */
        else if ((w & 0xf00fu) == 0x6003u) ld[n] = ld[m], k[n] = k[m];
        if ((w & 0xf0ffu) == 0x400bu) { /* jsr @Rn */
            if (calls++ == 0) store = k[n], g_lib.cur = ld[4];
            else load = k[n];
            if (calls == 2u && code16(pc + 4u) == 0x6f03u && read_frame(pc + 6u)) g_lib.state = 1;
        }
    }
    if (g_lib.state > 0 && (code16(store) != 0x000bu || code16(store + 2u) != 0x2452u || code16(load) != 0x000bu ||
                            code16(load + 2u) != 0x6042u || !g_lib.cur))
        g_lib.state = -1;
    if (g_lib.state < 0) {
        port_log("guest_ctx: switch at %08x: its core is not the shape this module answers; the switch does nothing\n", e);
        return 0;
    }
    port_log("guest_ctx: thread switch %08x, core %08x, current-thread word %08x, frame %u bytes (FPU %u) (bring-up)\n",
             e, core, g_lib.cur, g_lib.total, g_lib.fpu);
    return 1;
}

static u32 slot_of(u32 handle, int make)
{
    u32 free_slot = THREADS;
    if (handle == NONE) return THREADS;
    for (u32 i = 0; i < THREADS; i++) {
        if (g_thr[i].handle == handle) return i;
        if (!g_thr[i].handle && free_slot == THREADS) free_slot = i;
    }
    if (!make) return THREADS;
    if (free_slot == THREADS) port_exit("guest_ctx: more threads than the port keeps", 1);
    g_thr[free_slot].handle = handle;
    return free_slot;
}

static void thread_main(void *arg)
{
    u32 s = (u32)(uintptr_t)arg;
    load_regs(&g_thr[s].regs);
    ((void (*)(u32, u32, u32, u32))(uintptr_t)port_code_function(g_thr[s].entry))(port_sh4_ro[0], 0, 0, 0);
    port_log("guest_ctx: thread %08x's entry %08x returned (the guest's PR is 0)\n", g_thr[s].handle, g_thr[s].entry);
    port_exit("guest_ctx: a thread's entry returned", 1);
}

/* A new thread from the frame the library built at sp: its coroutine, ready to start. 0 if it cannot run. */
static int make_thread(u32 s, u32 sp)
{
    u32 gap = rd32(sp + g_lib.flag) == 0u ? 0u : g_lib.fpu;
#define AT(o) ((o) >= g_lib.after_fpu ? (o) - gap : (o))
    u32 entry = rd32(sp + AT(g_lib.spc));
    Regs *r = &g_thr[s].regs;
    if (!port_code_function(entry)) {
        if (g_thr[s].entry == entry) return 0; /* logged already */
        g_thr[s].entry = entry;
        port_log("CALL %08x: guest code with no host function (a thread's entry, guest_ctx.c); switching to it returns "
                 "at once\n", guest_fold(entry));
        return 0;
    }
    if (g_thr[s].coro && g_thr[s].coro != host_coro_self()) host_coro_delete(g_thr[s].coro);
    save_regs(r);
    memset(r->gs, 0, sizeof r->gs), memset(r->ro, 0, sizeof r->ro);
    r->ro[0] = rd32(sp + AT(g_lib.r4));
    r->sr = rd32(sp + AT(g_lib.ssr));
    r->sp = guest_fold(sp + g_lib.total - gap); /* P1, as the port's own guest stack (a 0c... mirror is below its floor check) */
    r->top = r->sp;
#undef AT
    g_thr[s].entry = entry;
    g_thr[s].coro = host_coro_create(thread_main, (void *)(uintptr_t)s);
    if (!g_thr[s].coro) port_exit("guest_ctx: the host could not make a coroutine", 1);
    return 1;
}

static void vblank_end(void *unused)
{
    u32 t = g_pending;
    (void)unused;
    g_pending = NONE;
    if (t != NONE) guest_ctx_switch(t);
}

void guest_ctx_switch(u32 thread)
{
    u32 cur, me, to, sp;
    if (!read_lib()) return;
    if (!host_coro_self()) port_exit("guest_ctx: the host cannot make coroutines", 1);
    if (!g_task) port_add_vblank_task(vblank_end, NULL), g_task = 1;
    cur = rd32(g_lib.cur);
    if (thread == cur) return;
    me = slot_of(cur, 1);
    to = slot_of(thread, 1);
    sp = rd32(thread);
    if (!(g_thr[to].coro && g_thr[to].marker == sp && sp != NONE) && !make_thread(to, sp)) return;
    save_regs(&g_thr[me].regs);
    g_thr[me].coro = host_coro_self();
    g_thr[me].marker = g_thr[me].regs.sp;
    if (cur != NONE) wr32(cur, g_thr[me].marker);
    wr32(g_lib.cur, thread);
    host_coro_switch(g_thr[to].coro);
    load_regs(&g_thr[me].regs); /* back: whatever ran meanwhile left its own registers */
}

void guest_ctx_switch_b(u32 thread) { guest_ctx_switch(thread); }

void guest_ctx_switch_irq(u32 thread) { g_pending = thread; }
