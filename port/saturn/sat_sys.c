/* The Saturn's clock and interrupt delivery. A vertical blank comes on the real clock (50 Hz PAL or 60 Hz NTSC from
 * the game's port_config.h); the machine runs between safe points, tc_call every 4096 calls and tc_spin, so an
 * interrupt is delivered there: the handler address is read from the vector table at VBR (work RAM 0x06000000) as the
 * SH-2's exception entry does, and the handler runs on a fresh frame (sat_call_here) with the mask raised.
 * `--fast` (a test aid, never the launcher's) skips the wait for the real clock.
 * `--fixed-clock 1` (the base's checks and replays) runs the machine on a virtual clock instead: time moves only when
 * the guest waits (sat_spin goes to the next vertical blank) and by a fixed step at each safe point, so a vertical
 * blank, a raster read and so a whole run depend on the guest's own calls and never on this computer's speed.
 * `--det` (earlier, kept): the vertical blank and the timer follow the machine's progress by safe-point counts instead; it
 * wins when both are given.
 * Fast forward (base/speed.c, a play run on the real clock): the machine's clock runs port_speed() times as fast
 * (port_speed_clock), so the vertical blanks, the free-running timer, the raster and the sound (sat_scsp.c) all keep the
 * time they have at normal speed between two blanks; the game only gets them sooner. As fast as it goes: no wait, the
 * clock jumps to the blank instead.
 * A black loading screen runs without waiting (play runs with Display > Fast disc loads on, sat_black_frame): the game
 * gets the same blanks, sooner. */
#include <string.h>
#include <windows.h>
#include "sat.h"
#include "sat_sys.h"
#include "work_count.h"
#include "sat_cd.h"
#include "sat_scsp.h"
#include "sat_net.h"
#include "sat_vdp.h"
#include "host.h" /* port_menu_pick_poll: --menu-pick FRAME is the vertical blank here */
#include "save_state.h"
#include "session.h"

enum { VIRTUAL_STEP_US = 1000, READ_STEP_US = 5 }; /* the virtual clock's step at each safe point (a poll for an interrupt) */
enum { MIN_GAME_US = 5000 }; /* the real clock: the game's least time between one vertical blank's work and the next */
enum { IDLE_ASKS = 32, IDLE_TURNS = 8 };
static LARGE_INTEGER g_freq, g_next;
static u32 g_vblanks, g_period_us = 20000u, g_hz = 50u;
static int g_fast, g_det;
static u32 g_det_polls, g_det_reads;
enum { DET_POLLS = 48 }; /* --det: safe points (4096 calls each) from one vertical blank to the next when the game never waits */
static int g_virtual;
static LONGLONG g_vnow;
static int g_in_service[14]; /* a source whose handler is running is not delivered again until it returns */
static PortSpeedClock g_clk;   /* fast forward: the machine's clock against the real one */
static u32 g_speed = 1u, g_ff_vb;
static LONGLONG g_ff_at;
static LONGLONG g_hold_until, g_hold_t0; /* a loading picture held until then (sat_sys_hold) */
static void hold(void);

u32 sat_vblank_count(void) { return g_vblanks; }

static void next_deadline(void) { g_next.QuadPart += (LONGLONG)g_period_us * g_freq.QuadPart / 1000000; }

/* the machine's time: the virtual clock's, else the computer's (fast forward's: port_speed_clock) */
static LONGLONG clock_now(void)
{
    LARGE_INTEGER now;
    u32 s;
    if (g_virtual) return g_vnow;
    QueryPerformanceCounter(&now);
    s = port_speed();
    if (s != g_speed) { /* the time since the last reading went at the old speed */
        LONGLONG m = port_speed_clock(&g_clk, now.QuadPart, g_speed);
        if (g_speed == 1u) g_ff_vb = g_vblanks, g_ff_at = m;
        else if (s == 1u && g_vblanks > g_ff_vb)
            port_log("speed: the machine's clock went %.2f ms a vertical blank while fast (%.2f at normal speed), %u blanks\n",
                     (double)(m - g_ff_at) * 1000.0 / (double)g_freq.QuadPart / (g_vblanks - g_ff_vb), 1000.0 / g_hz, g_vblanks - g_ff_vb);
        g_speed = s;
    }
    return port_speed_clock(&g_clk, now.QuadPart, s);
}

long long sat_sys_now(void) { return clock_now(); }
u32 sat_sys_speed(void) { return g_speed; }

void sat_sys_init(void)
{
    g_virtual = host_fixed_clock();
    QueryPerformanceFrequency(&g_freq);
    QueryPerformanceCounter(&g_next);
    if (g_virtual) g_next.QuadPart = g_vnow = 0;
    if (g_virtual) next_deadline();
}

int sat_sys_fast(void) { return g_fast; }

/* The user (2026-11-04): cut the black pause after skipping the intro, in play runs only. After START in the intro the
 * game shows 79 blanks of black (1.6 s) while it stops the movie and reads the title's files. While the composed picture
 * is black, the SCSP's sound silent and no disc track playing, a vertical blank comes as soon as the game waits for one
 * instead of on the real clock: the game runs the same blanks, the wall clock is shorter. Under Display > Fast disc
 * loads (sat_cd.c, on in play runs); never in a check (--det, --fixed-clock, --fast) or a headless run. */
static int g_black, g_black_fast;
static u32 g_black_from, g_black_fast_n;
static LARGE_INTEGER g_black_t0;
int sat_black_possible(void) { return sat_cd_fast_loads > 0 && !g_virtual && !g_fast && !g_det && !sat_video_headless(); }
int sat_black_fast(void) { return g_black_fast; }
void sat_black_frame(int black)
{
    LARGE_INTEGER now;
    if (black && !g_black) {
        g_black_from = g_vblanks, g_black_fast_n = 0;
        QueryPerformanceCounter(&g_black_t0);
    }
    if (!black && g_black) {
        QueryPerformanceCounter(&now);
        port_log("black: %u blanks of black screen (vertical blanks %u..%u) in %.0f ms, %u of them without waiting\n", g_vblanks - g_black_from,
                 g_black_from, g_vblanks, (double)(now.QuadPart - g_black_t0.QuadPart) * 1000.0 / (double)g_freq.QuadPart, g_black_fast_n);
    }
    g_black = black;
    g_black_fast = black && sat_audio_silent() && !sat_cdda_playing();
    g_black_fast_n += (u32)g_black_fast;
}
int sat_sys_det(void) { return g_det; }
void sat_sys_set_det(int on) { g_det = on; if (on) g_fast = 1; }

/* --det: the free-running timer from the machine's own progress (the frame, safe points into it, reads so far), so a
 * run with the same input repeats exactly. 3579545 ticks a second at clock / 8, a quarter of that for each step of TCR's
 * divider (`shift` 0, 2 or 4). */
u32 sat_det_frt(u32 shift)
{
    u32 per = (3579545u >> shift) / g_hz, in = g_det_polls * (per / DET_POLLS) + g_det_reads++ * 8u;
    if (in >= per) in = per - 1u; /* never past the next blank's count: a timer read as going back is a wrap (Robo Pit's movie clock) */
    return (g_vblanks * per + in) & 0xffffu;
}

int sat_sys_virtual(void) { return g_virtual; }

/* A real-clock run's recording keeps what the machine took from the clock (base/session_events.c, CLOCK): where each vertical
 * blank came, as the safe points (sat_irq_poll calls, not an in-between frame's) since the last one (kind 1), the
 * free-running timer's reads (2) and the raster's (3), each against the stream's last value. A replay of such a recording
 * delivers each blank at its count instead of by its own clock, and gives the reads the recorded values, so a frame that
 * did not wait for its blank (boot, a loading screen) gets it at the same place. Nothing is kept on the fixed clock or
 * --det: those repeat by themselves, and their recordings stay as they were. On the real clock the replay's blank then waits
 * for its time at that safe point (replay_pace). */
enum { CK_BLANK = 1, CK_FRT = 2, CK_RASTER = 3, CK_TIMER0 = 6 };
static u32 g_polls, g_kept_last[SESSION_CLOCK_KINDS];
static int clock_kept(int kind) { return session_clock_replay(kind) || (!g_virtual && !g_det && !g_fast); }
u32 sat_sys_kept(int kind, u32 v)
{
    if (!clock_kept(kind)) return v;
    return g_kept_last[kind] = session_clock(kind, v, g_kept_last[kind]);
}

/* Time since start-up in units of 1/rate second (the free-running timer reads it). On the virtual clock each read is
 * itself a few microseconds of the machine's time, so a loop that waits on the timer ends. */
static LONGLONG t0; /* sat_clock_ticks' start */
u64 sat_clock_ticks(u32 rate)
{
    LONGLONG now;
    if (g_virtual) g_vnow += (LONGLONG)READ_STEP_US * g_freq.QuadPart / 1000000;
    now = clock_now();
    if (!t0) t0 = now;
    return (u64)(now - t0) * rate / (u64)g_freq.QuadPart;
}

void sat_sys_set(u32 hz, int fast)
{
    g_hz = hz ? hz : 50u;
    g_period_us = 1000000u / g_hz;
    g_fast = fast;
}

/* A real-clock replay delivers each blank at its recorded count (sat_irq_poll), which a faster run reaches early: without a
 * wait it ran ahead of real time, and its sound (the recorded samples a blank, sat_scsp.c) filled the device's queue and was
 * dropped (Dragon Force, 2026-11-22: replays at about 1.4 times real time lost 17-20 % of their sound and crackled; an
 * in-between frame due and never drawn left sat_spin nothing to wait for). So the blank waits here, at the same safe point,
 * until its time: the period after the last blank (g_next), and the sound queued past its margin played out
 * (sat_audio_ahead: a recorded late frame's longer sound is the time it took), at most a second. In-between frames are drawn
 * in the wait. The machine sees none of it: the count, the timer and raster reads and the sound are the recording's. A black
 * screen running fast, --fast and as fast as it goes came without waiting and still do; the fixed clock never comes here. */
static LONGLONG replay_pace(LONGLONG now)
{
    LONGLONG until = g_next.QuadPart, most = now + g_freq.QuadPart;
    u32 ahead;
    if (g_fast || g_black_fast || g_speed == PORT_SPEED_FREE) return now;
    if ((ahead = sat_audio_ahead()) != 0u && now + (LONGLONG)ahead * g_freq.QuadPart / SAT_SCSP_RATE > until)
        until = now + (LONGLONG)ahead * g_freq.QuadPart / SAT_SCSP_RATE;
    if (until > most) until = most;
    if (now >= until) return now;
    sat_perf_wait_begin();
    while (now < until) {
        LONGLONG due = sat_inb_due(), to = due && due < until ? due : until;
        if (now < to) pace_wait_us((u64)((to - now) * 1000000 / g_freq.QuadPart / (g_speed ? g_speed : 1u)));
        now = clock_now();
        if (now < until) sat_inb_poll(now, until); /* an in-between frame that is due */
    }
    sat_perf_wait_end();
    return now;
}

/* Timer 0 counts HBlank-in edges from VBlank-out. The kit puts VBlank-out at the frame boundary.
 * Record only the interrupt's safe point, so real-clock replays need no stream of raster polls. */
static void timer0_poll(LONGLONG now, int boundary)
{
    u32 total = g_hz >= 55u ? 263u : 313u, compare = sat_scu_timer0_compare(), want_vb, want_poll;
    u32 count;
    LONGLONG period, into;
    if (compare > total) return;
    if (boundary) count = total;
    else if (g_det) count = g_det_polls * total / DET_POLLS;
    else {
        period = (LONGLONG)g_period_us * g_freq.QuadPart / 1000000;
        into = now - (g_next.QuadPart - period);
        count = into <= 0 ? 0u : into >= period ? total : (u32)(into * total / period);
    }
    int match = sat_scu_timer0_match(count);
    if (session_clock_peek(CK_TIMER0, 0, 0, &want_vb) && session_clock_peek(CK_TIMER0, 1, 0, &want_poll))
        match = want_vb == g_vblanks && want_poll == g_polls;
    if (match) {
        if (clock_kept(CK_TIMER0)) {
            session_clock(CK_TIMER0, g_vblanks, 0);
            session_clock(CK_TIMER0, g_polls, 0);
        }
        sat_scu_raise(3u);
    }
}

/* delivers pending SCU interrupts the mask allows; the highest-level one first */
void sat_irq_poll(void)
{
    static const u8 vec[14] = {0x40, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4a, 0x4b, 0x4c, 0x4d};
    static const u8 lvl[14] = {15, 14, 13, 12, 11, 10, 9, 8, 8, 6, 6, 5, 3, 2};
    LONGLONG now;
    if (g_hold_until) hold(); /* a loading picture's second (sat_sys_hold): its waits poll here as well as in sat_spin */
    if (g_det) {
        g_det_polls++;
        timer0_poll(0, g_det_polls >= DET_POLLS);
        if (g_det_polls >= DET_POLLS) {
            g_det_polls = 0;
            g_det_reads = 0;
            sat_net_vblank(); /* online play: the frame's pads, once both players' are in (sat_net.c) */
            sat_vblank_in();
        } else if (sat_inb_live()) { /* online play, a play run on this timeline: an in-between frame that is due (sat_inb.c) */
            LARGE_INTEGER t;
            QueryPerformanceCounter(&t);
            sat_inb_poll(t.QuadPart, sat_net_next());
        }
    } else {
        int due, counted = session_clock_replay(CK_BLANK);
        u32 want = 0;
        if (g_virtual) g_vnow += (LONGLONG)VIRTUAL_STEP_US * g_freq.QuadPart / 1000000;
        now = clock_now();
        if (!port_extra_drawing()) g_polls++;
        due = counted ? session_clock_peek(CK_BLANK, 0, 0, &want) && g_polls >= want : now >= g_next.QuadPart;
        timer0_poll(now, due);
        if (due) {
            if (clock_kept(CK_BLANK)) session_clock(CK_BLANK, g_polls, 0);
            g_polls = 0;
            if (counted && !g_virtual) now = replay_pace(now); /* a real-clock replay: the blank waits for its time */
            if (counted && now < g_next.QuadPart) { /* the recording's blank comes first: the clock goes to it */
                if (g_virtual) g_vnow = g_next.QuadPart;
                now = g_next.QuadPart;
            }
            while (now >= g_next.QuadPart) next_deadline();
            sat_vblank_in();
            if (!g_virtual) { /* a picture that took the whole frame must not leave the game without time: the frame runs late instead */
                LONGLONG least = (LONGLONG)MIN_GAME_US * g_freq.QuadPart / 1000000;
                now = clock_now();
                if (g_next.QuadPart < now + least) g_next.QuadPart = now + least;
            }
        } else if (!g_virtual && !counted) {
            sat_inb_poll(now, g_next.QuadPart); /* an in-between frame that is due (sat_inb.c) */
        }
    }
    for (;;) {
        u32 ready = sat_scu_deliverable(), best = 99, cur = (sat_sr() >> 4) & 15u;
        for (u32 b = 0; b < 14; b++)
            if ((ready >> b) & 1u && !g_in_service[b] && (best == 99 || lvl[b] > lvl[best])) best = b;
        if (best == 99 || lvl[best] <= cur) return;
        {
            u32 handler = sat_peek32(0x06000000u + 4u * vec[best]);
            sat_scu_ack(best);
            if (handler) {
                g_in_service[best] = 1;
                sat_call_here(handler, lvl[best]);
                g_in_service[best] = 0;
            }
        }
    }
}

/* The raster position from the real clock: the line the beam is on (0..total-1) and how far along that line (0..255) */
u32 sat_scanline(u32 total, u32 *along)
{
    LONGLONG start, len = (LONGLONG)g_period_us * g_freq.QuadPart / 1000000, into;
    if (g_det) {
        u32 at = g_det_polls * 256u / DET_POLLS * total + (g_det_reads & 255u);
        if (along) *along = at & 255u;
        return at / 256u;
    }
    start = g_next.QuadPart - len;
    into = clock_now() - start;
    if (into < 0) into = 0;
    if (into >= len) into = len - 1;
    {
        u32 at = sat_sys_kept(CK_RASTER, (u32)(into * total * 256 / len)); /* line * 256 + along, kept in a real-clock recording */
        if (along) *along = at & 255u;
        return at / 256u;
    }
}

/* The user (2026-11-20), of Dragon Force's NOW LOADING: "1 second minimum, does not need to be less". With the drive
 * answering at once (sat_cd.c's instant drive, a game's option fast-loading-screens) a load that took 4-6 s ends in a
 * few blanks; a big read whose picture is not black is then held on the screen until a second has passed since its play
 * began. The machine does not see the hold: its clock is moved back by the time held, so no blank, timer or tick is
 * added and a run's blanks are the same with or without it. On the real clock with a window only. */
long long sat_sys_qpc(void)
{
    LARGE_INTEGER q;
    QueryPerformanceCounter(&q);
    return q.QuadPart;
}
long long sat_sys_qpf(void) { return g_freq.QuadPart; }
void sat_sys_hold(long long began, unsigned ms)
{
    if (g_virtual || g_det || g_fast || sat_video_headless()) return; /* not g_black: the game may blank the picture as the read ends */
    g_hold_t0 = began, g_hold_until = began + (LONGLONG)ms * g_freq.QuadPart / 1000;
}
static void hold(void)
{
    LONGLONG a = sat_sys_qpc(), b;
    if (a < g_hold_until) {
        pace_wait_us((u64)((g_hold_until - a) * 1000000 / g_freq.QuadPart));
        b = sat_sys_qpc();
        g_clk.ahead -= b - a; /* the machine's clock does not move while it is held */
        port_log("loading: the picture held %.0f ms at vertical blank %u, %.0f ms after the read began\n",
                 (double)(b - a) * 1000.0 / (double)g_freq.QuadPart, g_vblanks, (double)(b - g_hold_t0) * 1000.0 / (double)g_freq.QuadPart);
    }
    g_hold_until = 0;
}

void sat_spin(void)
{
    /* the game waits for the hardware: advance to the next vertical blank */
    LARGE_INTEGER now;
    if (g_det) {
        g_det_polls = DET_POLLS - 1u;
    } else if (g_virtual) {
        if (g_vnow < g_next.QuadPart) g_vnow = g_next.QuadPart; /* no waiting: the time is simply later */
    } else if (!g_fast && !g_black_fast) {
        LONGLONG until, due;
        if (g_hold_until) hold(); /* a loading picture's second (sat_sys_hold) */
        until = g_next.QuadPart, due = sat_inb_due(); /* wakes for an in-between frame that is due first */
        if (due && due < until) until = due;
        sat_perf_wait_begin();
        now.QuadPart = clock_now(); /* the machine's: fast forward waits a speed's part of it on the real clock */
        if (now.QuadPart < until && g_speed == PORT_SPEED_FREE) g_clk.ahead += until - now.QuadPart; /* as fast as it goes: no wait */
        else if (now.QuadPart < until) pace_wait_us((u64)((until - now.QuadPart) * 1000000 / g_freq.QuadPart / g_speed));
        sat_perf_wait_end();
    } else {
        g_next.QuadPart = clock_now();
    }
    sat_irq_poll();
}

/* the game waits on a flag (sat_call.c's sat_poll_hint and sat_busy_poll): at fast forward's as fast as it goes the blank
 * it waits for is due at once (the clock jumps to it, as sat_spin's wait does), else it would wait at 1x; at any other
 * speed this is sat_irq_poll. A wait on the sound CPU's mailbox (the last read was sound RAM) on a black, silent screen
 * running fast (g_black_fast) with a game's fast-loading-screens on (sat_cd_instant) is the same: Dragon Force's NOW
 * LOADING back to the map (the user, 2026-11-25, "not 1 second") is black to the kit (Clearer text draws the words) and
 * its game waits there on the 68K in a loop of reads, not in sat_spin, so its blanks "without waiting" still came on the
 * real clock. Only that wait: a poll in the game's own work keeps the real clock (all of them jumping put 8 times the
 * blanks into the load). Off, as before. */
static int on_sound(void) { return (sat_rd_ring[(sat_rd_n - 1u) & 7u] & 0x0fffffffu) - 0x05a00000u < 0x00100000u; }
void sat_wait_poll(void)
{
    if (!g_det && !g_virtual && (port_speed() == PORT_SPEED_FREE || (g_black_fast && on_sound() && sat_cd_instant()))) {
        LONGLONG now = clock_now();
        if (now < g_next.QuadPart) g_clk.ahead += g_next.QuadPart - now;
    }
    sat_irq_poll();
}

/* a question whose answer changes only with time (the drive's status, which it delivers once a frame): this many in one frame
 * and the game is only waiting, so the rest of the frame need not be burned asking */
static u32 g_ask_at, g_asks, g_turn_at, g_turns;
void sat_idle_ask(void)
{
    if (g_ask_at != g_vblanks) g_ask_at = g_vblanks, g_asks = 0;
    if (++g_asks >= IDLE_ASKS) sat_vblank_wait();
}

/* the game's main loop (game.json "main_loops") came round again in this frame with nothing to do yet */
void sat_idle_turn(void)
{
    if (g_turn_at != g_vblanks) g_turn_at = g_vblanks, g_turns = 0;
    if (++g_turns >= IDLE_TURNS) sat_vblank_wait();
}

u32 sat_sys_hz(void) { return g_hz; }

void sat_vblank_counted(void)
{
    static u32 s_writes;
    g_vblanks++;
    port_menu_pick_poll(g_vblanks);
    work_add(WC_GUEST_WRITES, sat_wr_n - s_writes);
    s_writes = sat_wr_n;
    work_count_tick(g_vblanks);
    save_state_tick(g_vblanks); /* --state-save / --state-load come due (base/save_state_slots.c) */
}

/* A save state's clock: the vertical blank count and the safe points' counts, and the machine's time as it stands
 * against the next blank and the timer's start, so a load on the real clock carries on from now and on the virtual
 * clock repeats exactly (the virtual time itself is kept, in this computer's ticks; another tick rate is scaled). */
void sat_sys_state(SatSt *io)
{
    LONGLONG now = clock_now(), next_in = g_next.QuadPart - now, t0_ago = t0 ? now - t0 : 0, vnow = g_vnow, freq = g_freq.QuadPart;
    sat_st(io, &g_vblanks, 4), sat_st(io, &g_det_polls, 4), sat_st(io, &g_det_reads, 4);
    sat_st(io, &g_ask_at, 4), sat_st(io, &g_asks, 4), sat_st(io, &g_turn_at, 4), sat_st(io, &g_turns, 4);
    sat_st(io, &vnow, 8), sat_st(io, &next_in, 8), sat_st(io, &t0_ago, 8), sat_st(io, &freq, 8);
    if (!sat_st_loading(io)) return;
    if (freq > 0 && freq != g_freq.QuadPart) {
        vnow = (LONGLONG)((double)vnow * (double)g_freq.QuadPart / (double)freq);
        next_in = (LONGLONG)((double)next_in * (double)g_freq.QuadPart / (double)freq);
        t0_ago = (LONGLONG)((double)t0_ago * (double)g_freq.QuadPart / (double)freq);
    }
    if (g_virtual) g_vnow = vnow;
    now = clock_now();
    g_next.QuadPart = now + next_in;
    t0 = t0_ago ? now - t0_ago : 0;
    memset(g_in_service, 0, sizeof g_in_service);
}
