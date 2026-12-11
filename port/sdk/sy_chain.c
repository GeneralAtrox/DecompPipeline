/* Platform layer: Shinobi's interrupt chain (syChainAddHandler, syChainDeleteHandler).
 *
 * A game hangs handlers on interrupt events; Shinobi calls each event's handlers in priority order, the lowest number
 * first. The port has one interrupt that happens: the vertical blank (event 0x900), which runs at every vertical
 * blank the kit waits for. The others (0x920 horizontal blank, 0xa40 GD-ROM DMA end, 0xb00 the external / GD-ROM
 * line) need hardware the port has none of: their handlers are kept and never run, and each one goes to the log.
 *
 * A handler is a host function (readable C) or the guest address of the game's own (translator C: Soul Calibur's
 * vertical blank counters); either is called at its address, a guest one through its dispatch thunk as Kamui's
 * handler is (kamui_hw.c), with the translated code's registers kept round it. The module brings its own plain types
 * (a u32 handle, a u32 handler), so a registry with Shinobi's SYCHAIN and SyChainFunc or the library matcher's plain
 * prototype links to it alike; a game turns it on in game.json "sdk".
 *
 * Needs from the game's headers: the two function names. */
#include "platform.h"
#include "port.h"
#include "sh4_context.h"

#define EV_VBLANK 0x900
#define HANDLERS 16u

typedef void (*SyChainCall)(void *arg);

static struct {
    s32 event;
    u32 fn;
    u32 priority;
    void *arg;
    u32 seq; /* registration order: equal priorities run first come, first served */
} g_chain[HANDLERS];
static u32 g_seq;
static int g_vblank_task;

/* The vertical blank: every live 0x900 handler, by priority then registration order. */
static void vblank_chain(void *unused)
{
    u32 done = 0;
    (void)unused;
    for (;;) {
        u32 best = HANDLERS;
        for (u32 i = 0; i < HANDLERS; i++) {
            if (!g_chain[i].fn || g_chain[i].event != EV_VBLANK || (done >> i & 1u)) continue;
            if (best == HANDLERS || g_chain[i].priority < g_chain[best].priority ||
                (g_chain[i].priority == g_chain[best].priority && g_chain[i].seq < g_chain[best].seq))
                best = i;
        }
        if (best == HANDLERS) return;
        done |= 1u << best;
        Sh4Context context;
        sh4_context_save(&context);
        ((SyChainCall)(uintptr_t)guest_fold(g_chain[best].fn))(g_chain[best].arg);
        sh4_context_load(&context);
    }
}

/* The handle is the slot + 1 (0 means the chain is full, as Shinobi's NULL). */
u32 syChainAddHandler(s32 event, u32 func, u32 priority, void *arg)
{
    for (u32 i = 0; i < HANDLERS; i++) {
        if (g_chain[i].fn) continue;
        g_chain[i].event = event;
        g_chain[i].fn = func;
        g_chain[i].priority = priority;
        g_chain[i].arg = arg;
        g_chain[i].seq = g_seq++;
        if (event == EV_VBLANK && !g_vblank_task) {
            port_add_vblank_task(vblank_chain, NULL);
            g_vblank_task = 1;
        } else if (event != EV_VBLANK) {
            port_log("sy_chain: event %03x handler kept, the port never raises it\n", (u32)event);
        }
        return i + 1u;
    }
    port_log("sy_chain: full, event %03x handler dropped\n", (u32)event);
    return 0;
}

void syChainDeleteHandler(u32 handle)
{
    if (handle >= 1u && handle <= HANDLERS) g_chain[handle - 1u].fn = 0;
}
