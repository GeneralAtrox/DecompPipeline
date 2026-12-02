/* The sound side: 512 KB of sound RAM (0x05a00000) and the SCSP's registers (0x05b00000), seen by the SH-2 and, as the
 * driver's own bus, by the 68000 (sat_m68k.c). SMPC SNDON starts the 68000 on the driver the game loaded into sound RAM;
 * each video frame runs it for one frame of clocks together with the SCSP's timers, interrupts and 32 voices
 * (sat_scsp_mix.c), and the mixed samples go to the wave device (sat_audio.c).
 *
 * The sound thread (game.json sound_thread, on by default for a sound_cpu game; env DP_SOUND_THREAD=0 or 1 overrides it for
 * a run): the frame's sound runs on a worker beside the game's next tick, with every result the same as running it in step.
 * In step, a frame's sound runs at the vertical blank, before the game's next tick, so the tick sees the sound RAM, the
 * registers and the 68000 as that frame left them. On the worker that order holds by waiting: every way the SH-2 side
 * reads or changes the sound side (a sound RAM read, the SCSP's registers, SMPC's SNDON/SNDOFF, a save state, the frame's
 * samples and whether they were silent) joins first (sat_scsp_sync), after anything in the access that can bring a blank
 * (sram_read's busy poll). A sound RAM write does not: in step the 68000 sees
 * it only at the next frame, so it is held, in order, and applied at the join, after the worker's frame, as in step. The one result that goes the other way, the SCSP's sound request
 * interrupt to the SH-2 (MCIEB), cannot wait for a join: a frame that starts with MCIEB set runs in step, and a driver that
 * sets it on the worker has its interrupt delivered at the join and the rest of the run in step (logged). The work counts
 * (--work-counts) need each frame's work in its own row, so they run in step too. The samples go to the wave device at the
 * join, with the fast forward and black screen state of the blank that made them (sat_audio_snap). Nearest existing:
 * port/runtime/aica_thread.c on branch sound-thread (the Dreamcast's: the game reaches its sound RAM directly, so it closes
 * a view of the memory; here every access already comes through sat_map's handlers, which join).
 *
 * A game whose game.json has no `sound_cpu` keeps the older stand-in: no 68000 runs, and game.json lists the mailbox bytes the
 * driver would clear (`sound_clear`) and a stream's progress reports (`sound_stream`). */
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "sat.h"
#include "sat_game.h"
#include "sat_sys.h"
#include "sat_scsp.h"
#include "sat_m68k.h"
#include "work_count.h"
#include "session.h"

#define SRAM_LO 0x05a00000u
#define SRAM_SIZE 0x00080000u
#define SCSP_LO 0x05b00000u
#define SCSP_SIZE 0x1000u

u8 sat_sound_ram_bytes[SRAM_SIZE];
u8 sat_scsp_regs[SCSP_SIZE];
#define g_sram sat_sound_ram_bytes
#define g_scsp sat_scsp_regs

static u32 load_be(const u8 *mem, u32 o, u32 size)
{
    u32 v = 0;
    for (u32 i = 0; i < size; i++) v = (v << 8) | mem[o + i];
    return v;
}

static void store_be(u8 *mem, u32 o, u32 size, u32 value)
{
    for (u32 i = 0; i < size; i++) mem[o + i] = (u8)(value >> (8u * (size - 1u - i)));
}

u8 *sat_sound_ram(void) { return g_sram; }

#ifdef SAT_SOUND_CPU
static int g_cpu_on;
static u32 g_scieb, g_scipd, g_mcieb, g_mcipd, g_mcipd_seen;
static u32 g_timer[3], g_tpre[3];
enum { IRQ_CPU = 0x20, IRQ_TIMER_A = 0x40, IRQ_SAMPLE = 0x400 };
static DWORD g_worker_id;     /* the sound thread's, 0 before it starts */
static volatile LONG g_raise_late; /* a sound request interrupt the worker could not deliver: the join does */
static int on_worker(void) { return g_worker_id && GetCurrentThreadId() == g_worker_id; }

static u32 reg16(u32 r) { return (u32)g_scsp[r] << 8 | g_scsp[r + 1]; }

static void update_irq(void)
{
    u32 p = g_scipd & g_scieb, ipl = 0;
    for (u32 i = 0; i < 11; i++) {
        u32 lv;
        if (!(p >> i & 1u)) continue;
        lv = (reg16(0x424) >> i & 1u) | (reg16(0x426) >> i & 1u) << 1 | (reg16(0x428) >> i & 1u) << 2;
        if (lv > ipl) ipl = lv;
    }
    m68k_set_ipl((int)ipl);
    if ((g_mcipd & g_mcieb) && !(g_mcipd_seen & g_mcieb)) { /* SCU: sound request */
        if (on_worker()) InterlockedExchange(&g_raise_late, 1);
        else sat_scu_raise(6);
    }
    g_mcipd_seen = g_mcipd & g_mcieb;
}

static u32 reg_read16(u32 r)
{
    switch (r) {
    case 0x408: return (reg16(r) & 0xf800u) | sat_mix_call_address(reg16(r) >> 11 & 31u) << 7;
    case 0x418: case 0x41a: case 0x41c: return (reg16(r) & 0x700u) | g_timer[(r - 0x418) / 2];
    case 0x420: return g_scipd;
    case 0x42c: return g_mcipd;
    default: return reg16(r);
    }
}

static void reg_written(u32 r)
{
    u32 v = reg16(r);
    if (r < 0x400) {
        sat_mix_slot_written(r);
        if ((r & 0x1fu) == 0 && (v & 0x1000u)) sat_mix_keyex();
        return;
    }
    switch (r) {
    case 0x418: case 0x41a: case 0x41c: g_timer[(r - 0x418) / 2] = v & 0xffu, g_tpre[(r - 0x418) / 2] = 0; break;
    case 0x41e: g_scieb = v; break;
    case 0x420: if (v & IRQ_CPU) g_scipd |= IRQ_CPU; break;
    case 0x422: g_scipd &= ~v; break;
    case 0x42a: g_mcieb = v; break;
    case 0x42c: if (v & IRQ_CPU) g_mcipd |= IRQ_CPU; break;
    case 0x42e: g_mcipd &= ~v; break;
    default: break;
    }
    update_irq();
}

static u32 scsp_read(u32 o, u32 size)
{
    u32 v = 0;
    for (u32 b = o; b < o + size; b++) {
        u32 w = reg_read16(b & ~1u);
        v = v << 8 | (b & 1u ? w & 0xffu : w >> 8);
    }
    return v;
}

static void scsp_write(u32 o, u32 size, u32 value)
{
    store_be(g_scsp, o, size, value);
    for (u32 r = o & ~1u; r < o + size; r += 2) reg_written(r);
}

u32 sat_snd_rd(u32 a, int size)
{
    if (a < 0x100000u) return load_be(g_sram, a & (SRAM_SIZE - 1u), (u32)size);
    if (a >= 0x100000u && a + (u32)size <= 0x100000u + SCSP_SIZE) return scsp_read(a - 0x100000u, (u32)size);
    return 0;
}

void sat_snd_wr(u32 a, int size, u32 value)
{
    if (a < 0x100000u) store_be(g_sram, a & (SRAM_SIZE - 1u), (u32)size, value);
    else if (a + (u32)size <= 0x100000u + SCSP_SIZE) scsp_write(a - 0x100000u, (u32)size, value);
}

void sat_scsp_cpu(int on)
{
    sat_scsp_sync();
    if (on && !g_cpu_on) {
        m68k_reset();
        port_log("scsp: SNDON, the 68000 starts at %06x with stack %06x\n", m68k.pc, m68k.a[7]);
    }
    g_cpu_on = on;
}

static void timers(void)
{
    for (u32 t = 0; t < 3; t++) {
        u32 shift = reg16(0x418 + 2 * t) >> 8 & 7u;
        if (++g_tpre[t] < (1u << shift)) continue;
        g_tpre[t] = 0;
        if (++g_timer[t] == 0x100u) {
            g_timer[t] = 0;
            g_scipd |= IRQ_TIMER_A << t;
            g_mcipd |= IRQ_TIMER_A << t;
        }
    }
}

/* samples until the first of the three timers overflows (at least 1). The 68000 runs a step's clocks before the step's
 * samples are made, so an overflow inside a step was answered only at the next one: a driver that reloads its timer in the
 * handler lost the rest of the step at every tick, and its music ran slow (Dragon Force's by about 9 %, 2026-11-17). */
static u32 timer_due(void)
{
    u32 due = 0xffffffffu;
    for (u32 t = 0; t < 3; t++) {
        u32 per = 1u << (reg16(0x418 + 2 * t) >> 8 & 7u), left = (per - g_tpre[t]) + (0xffu - g_timer[t]) * per;
        if (left < due) due = left;
    }
    return due ? due : 1u;
}

/* one video frame of sound: the 68000 and the SCSP in steps of at most 16 samples (256 clocks a sample at 11.29 MHz) */
static u32 g_carry, g_ahead; /* the sample count's remainder; 68000 clocks run past the samples made: a step cut short, or an instruction's overrun */
static LONGLONG g_last_at, g_rem; /* the real clock's: when the last frame's sound was made, and the remainder */
static s16 g_out[2048 * 2];
static LARGE_INTEGER g_freq;
static LONGLONG g_c68k, g_cmix; /* the cost line's: 68000 and SCSP time over the window, on whichever thread made the frames */
static u32 g_cn;

static double ms_of(LONGLONG t) { return (double)t * 1000.0 / (double)g_freq.QuadPart; }

/* n samples of sound into g_out: the 68000, the timers, the interrupts and the voices, as in step wherever it runs */
static void make_frame(u32 n)
{
    static u32 frames;
    static int g_mix_block = -1; /* the native mixer (env DP_SCSP_MIX=0: a sample at a time, the answer key) */
    u32 done = 0;
    LARGE_INTEGER a, b;
    if (g_mix_block < 0) {
        char v[8];
        size_t len = 0;
        g_mix_block = !(getenv_s(&len, v, sizeof v, "DP_SCSP_MIX") == 0 && len > 1 && v[0] == '0');
        port_log("scsp: mixer %s\n", g_mix_block ? "native, a voice at a time" : "a sample at a time (DP_SCSP_MIX=0)");
    }
    while (done < n) {
        u32 step = n - done < 16u ? n - done : 16u, due;
        QueryPerformanceCounter(&a);
        if (g_cpu_on && m68k.ipl) { /* an interrupt waits: its handler first, so a timer it reloads is counted from here */
            u32 used = m68k_run(256u);
            work_add(WC_SOUND_CPU, used);
            g_ahead += used;
        }
        due = timer_due();
        if (step > due) step = due; /* a step ends on a timer's overflow: the driver's handler runs at the next sample, as on the chip */
        if (g_cpu_on && g_ahead < 256u * step) {
            u32 used = m68k_run(256u * step - g_ahead);
            work_add(WC_SOUND_CPU, used);
            g_ahead += used;
        }
        QueryPerformanceCounter(&b);
        g_c68k += b.QuadPart - a.QuadPart;
        due = timer_due(); /* a handler that reloaded its timer later in the step */
        if (step > due) step = due;
        g_ahead = g_ahead > 256u * step ? g_ahead - 256u * step : 0u;
        if (g_mix_block) { /* the native mixer (sat_scsp_mix.c): the timers touch no voice, so they tick first */
            for (u32 k = 0; k < step; k++) timers();
            sat_mix_block(g_out + 2 * done, step);
            done += step;
        } else {
            for (u32 k = 0; k < step; k++, done++) {
                s32 l, r;
                timers();
                sat_mix_sample(&l, &r);
                g_out[2 * done] = (s16)(l > 32767 ? 32767 : l < -32768 ? -32768 : l);
                g_out[2 * done + 1] = (s16)(r > 32767 ? 32767 : r < -32768 ? -32768 : r);
            }
        }
        if ((g_scieb | g_mcieb) & IRQ_SAMPLE) g_scipd |= IRQ_SAMPLE, g_mcipd |= IRQ_SAMPLE;
        update_irq();
        QueryPerformanceCounter(&a);
        g_cmix += a.QuadPart - b.QuadPart;
    }
    if (++g_cn == 600u) {
        port_log("scsp: cost over %u frames: 68K %.3f ms a frame, SCSP (timers, voices) %.3f ms a frame\n", g_cn, ms_of(g_c68k) / g_cn, ms_of(g_cmix) / g_cn);
        g_c68k = g_cmix = 0, g_cn = 0;
    }
    if (++frames % 250u == 0)
        port_log("scsp: frame %u, 68K %s at %06x ipl %u, %u voices on, SCIEB %03x SCIPD %03x MCIEB %03x\n", frames, g_cpu_on ? "on" : "off", m68k.pc,
                 (unsigned)m68k.ipl, sat_mix_active(), g_scieb, g_scipd, g_mcieb);
}

/* the sound thread */
enum { JOIN_FRAME, JOIN_RAM, JOIN_REG, JOIN_OTHER, JOIN_N };
#define LOG_FRAMES 600u
static HANDLE g_go, g_done;
static volatile LONG g_busy; /* a frame was started on the worker and not yet joined */
static int g_want = -1, g_broken;
static u32 g_job_n;
static LONGLONG g_job_t0;
static volatile LONGLONG g_job_ticks;
static u32 g_tw_frames, g_tw_step, g_tw_joins[JOIN_N], g_tw_held;
/* the SH-2's sound RAM writes while a frame runs on the worker, applied in order at the join */
typedef struct { u32 o, size, value; } HeldWrite;
#define HELD_MAX 65536u
static HeldWrite g_held[HELD_MAX];
static u32 g_held_n;
static LONGLONG g_tw_work, g_tw_work_max, g_tw_wait, g_tw_wait_max;

static int thread_wanted(void)
{
    if (g_want < 0) {
        char v[8];
        size_t len = 0;
#ifdef SAT_SOUND_THREAD
        g_want = 1;
#else
        g_want = 0;
#endif
        if (getenv_s(&len, v, sizeof v, "DP_SOUND_THREAD") == 0 && len > 1) g_want = v[0] == '1';
        if (g_want && g_work_on) {
            g_want = 0;
            port_log("scsp: sound thread off: the work counts need each frame's work in its own row\n");
        }
    }
    return g_want && !g_broken;
}

static DWORD WINAPI worker(void *arg)
{
    (void)arg;
    for (;;) {
        LARGE_INTEGER t;
        WaitForSingleObject(g_go, INFINITE);
        make_frame(g_job_n);
        QueryPerformanceCounter(&t);
        g_job_ticks = t.QuadPart - g_job_t0;
        SetEvent(g_done);
    }
}

static int start_thread(void)
{
    HANDLE h;
    g_go = CreateEventA(NULL, FALSE, FALSE, NULL);
    g_done = CreateEventA(NULL, TRUE, TRUE, NULL);
    if (!g_go || !g_done) return 0;
    h = CreateThread(NULL, 0, worker, NULL, CREATE_SUSPENDED, &g_worker_id);
    if (!h) return g_worker_id = 0, 0;
    { /* normal priority, kept off the core the game's thread is on (that processor and its SMT pair), which it prefers */
        DWORD_PTR proc = 0, sys = 0;
        DWORD cur = GetCurrentProcessorNumber();
        if (cur + 1u < 8u * sizeof(DWORD_PTR) && GetProcessAffinityMask(GetCurrentProcess(), &proc, &sys)) {
            DWORD_PTR game = ((DWORD_PTR)1 << cur) | ((DWORD_PTR)1 << (cur ^ 1u)), rest = proc & ~game;
            if (rest) {
                SetThreadAffinityMask(h, rest);
                SetThreadIdealProcessor(GetCurrentThread(), cur);
                port_log("scsp: the sound thread keeps off processors %lu and %lu (the game's thread prefers %lu)\n", cur & ~1ul, cur | 1ul, cur);
            }
        }
    }
    ResumeThread(h);
    port_log("scsp: the frame's sound (the 68000 running the driver, the SCSP's timers and voices) runs on a worker thread; the game waits "
             "for it only where it reaches the sound side\n");
    return 1;
}

static void log_window(void)
{
    u32 joins = g_tw_joins[0] + g_tw_joins[1] + g_tw_joins[2] + g_tw_joins[3];
    port_log("scsp: sound thread, %u frames (%u in step): worker %.2f ms a frame (max %.2f), the game waited %.3f ms a frame (max %.2f); "
             "joins %u: %u at the next frame, %u on sound RAM, %u on the registers, %u other; %u sound RAM writes held to the join\n",
             g_tw_frames, g_tw_step, joins ? ms_of(g_tw_work) / joins : 0.0, ms_of(g_tw_work_max), ms_of(g_tw_wait) / g_tw_frames, ms_of(g_tw_wait_max),
             joins, g_tw_joins[JOIN_FRAME], g_tw_joins[JOIN_RAM], g_tw_joins[JOIN_REG], g_tw_joins[JOIN_OTHER], g_tw_held);
    g_tw_held = 0;
    g_tw_frames = g_tw_step = g_tw_joins[0] = g_tw_joins[1] = g_tw_joins[2] = g_tw_joins[3] = 0;
    g_tw_work = g_tw_work_max = g_tw_wait = g_tw_wait_max = 0;
}

/* the game's thread waits for the frame on the worker, then sends its samples out: every result as in step from here */
static void join(int why)
{
    LARGE_INTEGER a, b;
    LONGLONG w;
    if (!g_busy || on_worker()) return;
    QueryPerformanceCounter(&a);
    {
        int sec = sat_sec; /* the wait is the sound's time (perf.py segment) */
        sat_sec = SAT_SEC_AUDIO;
        WaitForSingleObject(g_done, INFINITE);
        sat_sec = sec;
    }
    for (u32 i = 0; i < g_held_n; i++) store_be(g_sram, g_held[i].o, g_held[i].size, g_held[i].value); /* after the frame, as in step */
    g_tw_held += g_held_n, g_held_n = 0;
    InterlockedExchange(&g_busy, 0);
    if (InterlockedExchange(&g_raise_late, 0)) {
        sat_scu_raise(6);
        g_broken = 1;
        port_log("scsp: vb %u: the driver set its sound request interrupt (MCIEB) on the worker: delivered at the join, a frame late; the rest of the run "
                 "runs its sound in step\n", sat_vblank_count());
    }
    sat_audio_push(g_out, g_job_n);
    QueryPerformanceCounter(&b);
    w = b.QuadPart - a.QuadPart;
    g_tw_wait += w, g_tw_wait_max = w > g_tw_wait_max ? w : g_tw_wait_max;
    g_tw_work += g_job_ticks, g_tw_work_max = g_job_ticks > g_tw_work_max ? g_job_ticks : g_tw_work_max;
    g_tw_joins[why]++;
    if (why != JOIN_FRAME) sat_perf_audio(w); /* the frame's own join is in the frame's time */
}

void sat_scsp_sync(void) { join(JOIN_OTHER); }

void sat_scsp_frame(void)
{
    static int started;
    LARGE_INTEGER t0, t1;
    u32 n, nominal;
    if (!g_freq.QuadPart) QueryPerformanceFrequency(&g_freq);
    QueryPerformanceCounter(&t0);
    sat_sec = SAT_SEC_AUDIO;
    join(JOIN_FRAME);
    n = (SAT_SCSP_RATE + g_carry) / sat_sys_hz();
    g_carry = (SAT_SCSP_RATE + g_carry) % sat_sys_hz();
    nominal = n;
    if (!sat_sys_fast() && !sat_sys_virtual()) {
        /* On the real clock the sound follows the clock, not the game's frames: a frame that took longer than its 20 ms
         * is still followed by all the sound that time held, so a slow picture does not make the sound stutter. */
        LONGLONG at = sat_sys_now(); /* the machine's clock: under fast forward a blank still holds its 1/60 s of sound */
        if (g_last_at) {
            LONGLONG t = (at - g_last_at) * (LONGLONG)SAT_SCSP_RATE + g_rem;
            n = (u32)(t / g_freq.QuadPart);
            g_rem = t % g_freq.QuadPart;
        }
        g_last_at = at;
    }
    if (n > 2048) n = 2048;
    /* the 68000 runs this many samples' clocks, and the game waits on its driver (at boot): a recording keeps the count, and a
     * replay of a real-clock one takes it (base/session_events.c, CLOCK), so it stays in step on either clock */
    n = session_clock(0, n, nominal);
    if (n > 2048) n = 2048;
    sat_audio_snap(); /* the blank's fast forward and black screen state, for its samples whenever they go out */
    if (thread_wanted() && !started) started = start_thread() ? 1 : -1;
    if (thread_wanted() && started > 0 && !g_mcieb) {
        if (g_tw_frames >= LOG_FRAMES) log_window();
        g_tw_frames++;
        g_job_n = n;
        ResetEvent(g_done);
        InterlockedExchange(&g_busy, 1);
        g_job_t0 = t0.QuadPart;
        SetEvent(g_go);
    } else {
        if (started > 0) g_tw_frames++, g_tw_step++;
        make_frame(n);
        sat_audio_push(g_out, n);
    }
    QueryPerformanceCounter(&t1);
    sat_sec = SAT_SEC_GAME;
    sat_perf_audio(t1.QuadPart - t0.QuadPart);
}
#else
static int g_cpu_on;
u32 sat_snd_rd(u32 a, int size)
{
    (void)a, (void)size;
    return 0;
}
void sat_snd_wr(u32 a, int size, u32 value) { (void)a, (void)size, (void)value; }
#ifdef SAT_SOUND_STREAM
static int g_stream_on;
#endif

static u32 scsp_read(u32 o, u32 size) { return o + size <= SCSP_SIZE ? load_be(g_scsp, o, size) : 0u; }

static void scsp_write(u32 o, u32 size, u32 value)
{
    if (o + size <= SCSP_SIZE) store_be(g_scsp, o, size, value);
}

void sat_scsp_cpu(int on) { g_cpu_on = on; }
void sat_scsp_sync(void) {}

/* Each frame a running 68K driver would have taken the commands the SH-2 left in its mailbox bytes (and cleared its
 * own "starting" flags): the game's list of those bytes (game.json saturn.sound_clear) is zeroed. */
void sat_scsp_frame(void)
{
    if (!g_cpu_on) return;
    for (int i = 0; i < SAT_NSOUND_CLEAR; i++) g_sram[sat_sound_clear[i] & (SRAM_SIZE - 1u)] = 0;
#ifdef SAT_SOUND_STREAM
    /* A stream the driver plays reports each block it has played by changing the stream's status byte; the game's own
     * clock of the stream (what it may buffer ahead) runs on those changes. After the game's start command every status byte
     * steps once per SAT_SS_BLOCK bytes of the stream's rate, which is what the driver would have reported. */
    if (g_stream_on) {
        static u32 acc;
        acc += SAT_SS_RATE;
        while (acc >= SAT_SS_BLOCK * sat_sys_hz()) {
            acc -= SAT_SS_BLOCK * sat_sys_hz();
            for (u32 k = 0; k < SAT_SS_STATUS_N; k++) g_sram[(SAT_SS_STATUS_ADDR + k * SAT_SS_STATUS_STEP) & (SRAM_SIZE - 1u)]++;
        }
    }
#endif
}
#endif

static u32 g_sram_reads;
/* The busy poll comes before the join: it can deliver a vertical blank, which starts the next frame of sound on the worker,
 * and the read must then see that frame finished, as in step. Joined first, the read raced the new frame (Dragon Force,
 * 2026-11-23: the mailbox poll saw the old byte a pass more or less, the count of reads moved the next busy polls, the battle
 * load's blanks then came at other places in its sector loop, and the same replay drew other battles run to run from vb 9130). */
static u32 sram_read(u32 p, u32 size)
{
    if ((++g_sram_reads & 0x3ffu) == 0) sat_busy_poll(); /* a loop on a mailbox byte: the frame (and the 68K's answer) must come */
#ifdef SAT_SOUND_CPU
    join(JOIN_RAM);
#endif
    return load_be(g_sram, (p - SRAM_LO) & (SRAM_SIZE - 1u), size);
}

static void sram_write(u32 p, u32 size, u32 value)
{
    u32 o = (p - SRAM_LO) & (SRAM_SIZE - 1u);
#ifdef SAT_SOUND_CPU
    if (g_busy) { /* held to the join (the SH-2's thread only: the worker never comes here) */
        if (g_held_n < HELD_MAX) {
            g_held[g_held_n].o = o, g_held[g_held_n].size = size, g_held[g_held_n].value = value, g_held_n++;
            return;
        }
        join(JOIN_OTHER); /* the list is full: the frame first, then this write */
    }
#endif
#if defined(SAT_SOUND_STREAM) && !defined(SAT_SOUND_CPU)
    if (o == SAT_SS_START_ADDR && size == 1u && (value & 0xffu) == SAT_SS_START_CMD) g_stream_on = 1;
#endif
    store_be(g_sram, o, size, value);
}

static u32 scsp_map_read(u32 p, u32 size)
{
#ifdef SAT_SOUND_CPU
    join(JOIN_REG);
#endif
    return scsp_read(p - SCSP_LO, size);
}
static void scsp_map_write(u32 p, u32 size, u32 value)
{
#ifdef SAT_SOUND_CPU
    join(JOIN_REG);
#endif
    scsp_write(p - SCSP_LO, size, value);
}

void sat_scsp_init(void)
{
    memset(g_sram, 0, sizeof g_sram);
    memset(g_scsp, 0, sizeof g_scsp);
#ifdef SAT_SOUND_CPU
    sat_mix_reset();
#endif
    sat_map(SRAM_LO, SRAM_LO + SRAM_SIZE, "SoundRAM", sram_read, sram_write);
    sat_map(SCSP_LO, SCSP_LO + 0x10000u, "SCSP", scsp_map_read, scsp_map_write);
}

/* a save state's sound side (sound RAM and the registers are a block of their own): the 68000, the SCSP's interrupts,
 * timers and voices, and the counts its frames and the wait heuristics run on; the real clock's own starts again */
void sat_scsp_state(SatSt *io)
{
    sat_scsp_sync();
    sat_st(io, &g_cpu_on, 4), sat_st(io, &g_sram_reads, 4);
#ifdef SAT_SOUND_CPU
    sat_st(io, &g_scieb, 4), sat_st(io, &g_scipd, 4), sat_st(io, &g_mcieb, 4), sat_st(io, &g_mcipd, 4);
    sat_st(io, &g_mcipd_seen, 4), sat_st(io, g_timer, sizeof g_timer), sat_st(io, g_tpre, sizeof g_tpre);
    sat_st(io, &g_carry, 4), sat_st(io, &g_ahead, 4), sat_st(io, &m68k, sizeof m68k);
    sat_mix_state(io);
    if (sat_st_loading(io)) g_last_at = 0, g_rem = 0;
#elif defined(SAT_SOUND_STREAM)
    sat_st(io, &g_stream_on, 4);
#endif
}
