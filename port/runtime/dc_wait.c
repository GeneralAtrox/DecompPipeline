/* dc_wait.c: the kit's side of the nativiser's wait_loops transform on the Dreamcast (port/tools/nativiser_wait_flow.py,
 * docs/NATIVISER.md "Wait loops").
 *
 * The game runs on one host thread and the vertical blank's handlers run only when it waits for the blank
 * (port_wait_vblank: tc_spin, a named spin word, a poll by call). A loop in translated C that waits on a word an
 * interrupt handler sets therefore spins until something waits for the blank: a game had to name the word by hand
 * (project.json spin_waits for the translator, game.json sources' port_spin_word for tx_spin.c). The transform finds
 * such loops in the C, and the generated loop calls dc_wait_pass after a pass that goes round again, with the values
 * its exit tests read on that pass. SPIN_PASSES passes in a row with the same values at the same loop within one
 * vertical blank wait for the next blank, and the loop's next pass reads what the handlers left: the rule tx_spin.c's
 * spin_read keeps for a named word (the interrupt comes while the console spins), found from the C instead of a list.
 * A pass whose values changed, or a blank that came by another way (a named word's own wait), starts the count again,
 * so a loop that works never waits and no blank is waited for twice. The fixed clock gives the same passes and the
 * same blanks on every run.
 *
 * --wait-loops off: no wait (the passes of a build without the transform); the counts are still logged. At exit the
 * log has "wait loops: N loop(s) over B blanks" and per loop "wait loop FN#L: P passes went round, W passes waited for
 * the next blank", read by nativiser_wait.run_counts for the report.
 *
 * Nearest existing: tx_spin.c spin_read (the same rule for a word a game names by hand, at its read) and
 * port_tx_poll_call (the same for a call polled with the same arguments). */
#include <string.h>
#include "platform.h"
#include "port.h"

#define SPIN_PASSES 64u
enum { SITES = 256 };

static struct {
    u32 fn, loop;
    unsigned long long passes, waits;
} g_site[SITES];
static int g_nsite, g_lost, g_off, g_last = -1;
static u32 g_hash, g_idle, g_blank, g_vb0;

void dc_wait_option(const char *v) { g_off = v && !strcmp(v, "off"); } /* --wait-loops wait (default) | off */

static int site_of(u32 fn, u32 loop)
{
    if (g_last >= 0 && g_site[g_last].fn == fn && g_site[g_last].loop == loop) return g_last;
    for (int i = 0; i < g_nsite; i++)
        if (g_site[i].fn == fn && g_site[i].loop == loop) return i;
    if (g_nsite >= SITES) {
        g_lost++;
        return -1;
    }
    if (!g_nsite) g_vb0 = port_vblank_count();
    g_site[g_nsite].fn = fn, g_site[g_nsite].loop = loop;
    return g_nsite++;
}

/* After a pass of loop `loop` of function fn that goes round again: the n values its exit tests read on that pass. */
void dc_wait_pass(u32 fn, u32 loop, const u32 *v, u32 n)
{
    u32 h = 2166136261u, blank = port_vblank_count();
    int s = site_of(fn, loop);
    for (u32 i = 0; i < n; i++) h = (h ^ v[i]) * 16777619u;
    if (s < 0) return; /* table full: every pass runs */
    g_site[s].passes++;
    if (s != g_last || h != g_hash || blank != g_blank) { /* another loop, a new value or a blank since: count again */
        g_last = s, g_hash = h, g_blank = blank, g_idle = 0;
        return;
    }
    if (++g_idle < SPIN_PASSES || g_off) return;
    port_wait_vblank(); /* the handlers run; the loop's next pass reads what they left */
    g_site[s].waits++;
    g_idle = 0;
    g_blank = port_vblank_count();
}

void dc_wait_report(void)
{
    if (!g_nsite) return;
    port_log("wait loops: %d loop(s) over %u blanks (%d not kept: table full)%s\n", g_nsite, port_vblank_count() - g_vb0, g_lost,
             g_off ? ", --wait-loops off" : "");
    for (int i = 0; i < g_nsite; i++)
        port_log("wait loop %08x#%u: %llu passes went round, %llu passes waited for the next blank\n", g_site[i].fn, g_site[i].loop,
                 g_site[i].passes, g_site[i].waits);
}
