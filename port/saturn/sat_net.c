/* sat_net.c: see sat_net.h. The Saturn kit's adapter to the base's netplay framework (base/netplay.h): each frame's pads
 * as the framework's input record (one Saturn pad word, two bytes, per player), the game's work RAM as its state hash,
 * the in-between frames drawn while a frame waits, and the summary. The framework keeps the copies in step: the host
 * decides every frame's pads, a late joiner replays from boot, a desync stops both. A frame f is the one the next
 * vertical blank starts: its pads are what the game reads until the blank after. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#define SAT_NET_INTERNAL
#include "sat.h"
#include "sat_sys.h"
#include "sat_game.h"
#include "sat_net.h"
#include "game_log.h"
#include "host.h"

#ifdef SAT_NETPLAY
SatNet sat_net;
#define S sat_net
enum { BINS = 2000 };
static u8 g_present;
static u16 g_w0, g_w1;               /* this frame's pads, as decided */
static LARGE_INTEGER g_freq;
static LONGLONG g_last; /* when the last vertical blank went */
static u32 g_bins[BINS + 1], g_frames, g_hashes;
static double g_cost_max, g_hash_ms, g_hash_max;

int sat_net_on(void) { return S.on; }
long long sat_net_next(void) { return g_freq.QuadPart ? g_last + g_freq.QuadPart / sat_sys_hz() : 0; }
u32 sat_net_get32(const u8 *p) { return (u32)p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24; }
void sat_net_put32(u8 *p, u32 v) { p[0] = (u8)v, p[1] = (u8)(v >> 8), p[2] = (u8)(v >> 16), p[3] = (u8)(v >> 24); }
static LONGLONG now(void)
{
    LARGE_INTEGER c;
    if (!g_freq.QuadPart) QueryPerformanceFrequency(&g_freq);
    QueryPerformanceCounter(&c);
    return c.QuadPart;
}
static double ms(LONGLONG t) { return (double)t * 1000.0 / (double)g_freq.QuadPart; }

/* ---- the adapter (base/netplay.h NpGame) ---- */
/* FNV-1a in 32-bit lanes (the kit is a 32-bit build, where a 64-bit multiply is a call): eight chains side by side */
static u64 ram_hash(void *ctx, u32 f)
{
    LONGLONG t = now();
    u32 l[8] = {0x811c9dc5u, 0x050c5d1fu, 0x9e3779b9u, 0x7f4a7c15u, 0x85ebca6bu, 0xc2b2ae35u, 0x27d4eb2fu, 0x165667b1u};
    const u32 *a = (const u32 *)sat_ram_h(), *b = (const u32 *)sat_ram_l();
    u64 h = 0;
    (void)ctx, (void)f;
    for (u32 k = 0; k < SAT_WRAM_SIZE / 4u; k += 4)
        for (u32 j = 0; j < 4; j++) l[j] = (l[j] ^ a[k + j]) * 16777619u, l[j + 4] = (l[j + 4] ^ b[k + j]) * 16777619u;
    for (u32 j = 0; j < 8; j++) h = (h ^ l[j]) * 0x100000001b3ull;
    g_hashes++, g_hash_ms += ms(now() - t);
    if (ms(now() - t) > g_hash_max) g_hash_max = ms(now() - t);
    return h;
}

/* a frame waits for the other copy: the window, then an in-between frame that is due or a slice of the wait */
static void idle(void *ctx, NpWaitFor what, u32 waited_ms)
{
    (void)ctx;
    if (what == NP_WAIT_FIRST && waited_ms > 60000) sat_game_lobby_back("no-player"); /* a match the game's own menu started */
    sat_net_idle(0);
}

static void event(void *ctx, const NpEvent *e)
{
    (void)ctx;
    if (e->kind == NP_EV_TURNED_AWAY && !e->said) sat_online_refused(); /* another version (said: a full room) */
}

static void log_line(void *ctx, const char *line)
{
    (void)ctx;
    if (!strncmp(line, "network:", 8)) port_log("%s\n", line);
    else game_log_line("%s", line);
}

void sat_net_game(NpGame *g)
{
    memset(g, 0, sizeof *g);
    g->players = 2, g->input_size = 2, g->tick_word = "frame"; /* the joiner is the game's second pad (port 2) */
    g->hash = ram_hash, g->idle = idle, g->event = event, g->log = log_line;
}

/* ---- the frame loop ---- */
static void stop(const char *note, const char *why, int code)
{
    sat_game_lobby_back(note); /* a match the game's own menu started goes back to it */
    port_exit(why, code);
    for (;;) pace_wait_us(1000000); /* another thread is ending the run */
}

void sat_net_vblank(void)
{
    HostPad pad[HOST_PADS];
    NpTick t;
    u32 f = sat_vblank_count() + 1u, bin;
    u16 w;
    u8 in[2];
    LONGLONG t0;
    u64 w0;
    double cost;
    if (!S.on) return;
    if (S.host && S.pace) sat_net_pace();
    t0 = now(), w0 = np_waited_us(S.s);
    host_pads_read(pad);
    w = (u16)sat_pad_word(&pad[0]);
    sat_online_watch(f, w);
    if (!S.host && autoload_fn) w = 0; /* the auto-load drives player 1's pad only */
    in[0] = (u8)w, in[1] = (u8)(w >> 8);
    if (np_tick(S.s, f, in, &t) != NP_GO) {
        NpEnd e = np_end(S.s);
        if (e == NP_END_DESYNC) stop("out-of-step", "netplay: the two copies went out of step", PORT_EXIT_NET_DESYNC);
        if (e == NP_END_HOST_LEFT) {
            np_finish(S.s, 2000);
            stop("they-left", "netplay: the host left the game", PORT_EXIT_OK);
        }
        stop("link-lost", "netplay: the host left", PORT_EXIT_OK);
    }
    g_present = (u8)t.present, g_w0 = (u16)(t.input[0] | t.input[1] << 8), g_w1 = (u16)(t.input[2] | t.input[3] << 8);
    if (S.test_frame && f == (u32)S.test_frame) sat_net_plant(f);
    sat_online_frame(f, (g_present & 2) != 0);
    cost = ms(now() - t0) - (double)(np_waited_us(S.s) - w0) / 1000.0;
    if (cost < 0) cost = 0;
    bin = (u32)(cost * 100.0);
    g_bins[bin < BINS ? bin : BINS]++, g_frames++;
    if (cost > g_cost_max) g_cost_max = cost;
    g_last = now(); /* the blank goes now */
}

u32 sat_net_pads(u32 data[2])
{
    data[0] = (~(u32)g_w0 & 0xffffu) | 0x0700u;
    data[1] = (~(u32)g_w1 & 0xffffu) | 0x0700u;
    return 1u | (g_present & 2 ? 2u : 0u);
}

static double pct(double p)
{
    u32 want = (u32)(p * g_frames), sum = 0;
    for (u32 b = 0; b <= BINS; b++)
        if ((sum += g_bins[b]) > want) return b == BINS ? g_cost_max : (b + 1) * 0.01;
    return g_cost_max;
}

void sat_net_end(void)
{
    static int done;
    NpSummary m;
    if (!S.on || done || !S.s) return;
    done = 1;
    np_summary(S.s, &m);
    game_log_line("netplay: end at frame %u as the %s: %u desync checks matched%s; waited for the other copy in %u frames (%.0f ms in all, longest %.0f ms)",
                  sat_vblank_count(), S.host ? "host" : "joiner", m.checks_matched, np_desync(S.s, NULL, NULL, NULL) ? ", then one differed" : ", none differed",
                  m.waits, m.wait_ms, m.wait_max_ms);
    game_log_line("netplay: netplay's frame cost p50 %.2f ms, p99 %.2f ms, worst %.2f ms over %u frames; RAM hash %.2f ms on average, worst %.2f ms",
                  pct(0.5), pct(0.99), g_cost_max, g_frames, g_hashes ? g_hash_ms / g_hashes : 0.0, g_hash_max);
    game_log_line("netplay: link: round trip %u ms, %u packets sent, %u received, %u resent, %u bad; the test network dropped %u",
                  m.link.rtt_ms, m.link.sent, m.link.received, m.link.retransmits, m.link.bad, m.lost);
    np_finish(S.s, 2000);
}
#endif
