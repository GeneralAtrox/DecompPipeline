/* netplay_check.c: base/netplay.c with no game (tests/test_netplay.py). A fake deterministic game, its state one 64-bit
 * number moved on by every present player's input each tick, runs as several copies in one process (one thread each),
 * over real UDP on 127.0.0.1, through the adapter alone. Each scenario prints its result lines and "PASS" or "FAIL ...".
 *
 *   netplay_check SCENARIO PORT   scenarios: clean2 clean3 clean4 bad2 bad3 bad4 desync3 drop3 leave3 hostleave3 full2 version2 */
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "netplay.h"

#define MAXC 6
typedef struct Copy {
    int id, players, join_at_ms, ticks, plant_at, vanish_at, leave_at, version, test;
    int port, delay, every, unpaced, drop;
    char join[32];
    uint64_t state, final_state;
    uint32_t done_tick, last_present, slot;
    NpEnd end;
    uint32_t desync_tick;
    int started, finished, ok_setup, counted, wait_first;
    volatile int phase; /* where it is, for the watchdog: 1 joining, 2 ticking, 3 leaving, 4 closing, 5 done */
    NpSession *s;
} Copy;

static Copy g_c[MAXC];
static int g_n;
static volatile LONG g_joiners_done;
static volatile int g_verbose;

static uint64_t mix(uint64_t x) { x ^= x >> 33, x *= 0xff51afd7ed558ccdull, x ^= x >> 33, x *= 0xc4ceb9fe1a85ec53ull, x ^= x >> 33; return x; }
static uint64_t hash(void *ctx, uint32_t tick) { (void)tick; return ((Copy *)ctx)->state; }
static void idle(void *ctx, NpWaitFor what, uint32_t ms) { (void)what, (void)ms; np_wait(((Copy *)ctx)->s, 2); }
static void log_line(void *ctx, const char *line) { if (g_verbose) printf("[copy %d] %s\n", ((Copy *)ctx)->id, line); }

/* this copy's input for a tick: three bytes from its seat and the tick, so every seat's differs */
static void input_of(Copy *c, uint32_t tick, uint8_t *in)
{
    uint64_t r = mix((uint64_t)tick * 1000003u + (uint64_t)c->slot * 7919u + 17u);
    in[0] = (uint8_t)r, in[1] = (uint8_t)(r >> 8), in[2] = (uint8_t)(r >> 16);
}

static void step(Copy *c, const NpTick *t, int isz)
{
    c->state = mix(c->state ^ t->tick ^ (uint64_t)t->present << 40);
    for (int p = 0; p < c->players; p++)
        if (t->present >> p & 1) {
            uint64_t v = 0;
            for (int b = 0; b < isz; b++) v = v << 8 | t->input[p * isz + b];
            c->state = mix(c->state + v * (uint64_t)(p + 1));
        }
}

static DWORD WINAPI run(void *arg)
{
    Copy *c = (Copy *)arg;
    NpGame g;
    NpConfig cf;
    NpTick t;
    uint8_t in[3];
    static const char setup[] = "the host's settings";
    ULONGLONG t0;
    memset(&g, 0, sizeof g), memset(&cf, 0, sizeof cf);
    g.ctx = c, g.players = c->players, g.input_size = 3, g.hash = hash, g.idle = idle, g.log = log_line;
    cf.join = c->id ? c->join : NULL, cf.port = c->port, cf.delay = c->delay, cf.hash_every = c->every, cf.wait_first = c->wait_first, cf.drop_ms = c->drop ? (uint32_t)c->drop : 1500u;
    if (c->test) cf.test_loss = 10, cf.test_lag = 30, cf.test_jitter = 20;
    memset(cf.digest, 0x5a, sizeof cf.digest), cf.digest[0] = (uint8_t)c->version;
    Sleep((DWORD)c->join_at_ms);
    c->s = np_start(&g, &cf);
    if (!c->s) { c->end = NP_END_NO_HOST; c->finished = 1; return 0; }
    c->started = 1;
    if (!c->id) np_set_setup(c->s, setup, sizeof setup);
    else {
        int r;
        uint32_t len;
        const uint8_t *b;
        c->phase = 1;
        while ((r = np_join(c->s, 8000)) == NP_WAIT) {}
        if (r == NP_STOP) { c->end = np_end(c->s); goto out; }
        b = np_setup(c->s, &len);
        c->ok_setup = b && len == sizeof setup && !memcmp(b, setup, len);
        c->slot = (uint32_t)np_slot(c->s);
    }
    t0 = GetTickCount64(), c->phase = 2;
    for (uint32_t f = 1; f <= (uint32_t)c->ticks; f++) {
        if (c->vanish_at && (int)f == c->vanish_at) { /* gone without a word: the others hear nothing more */
            c->done_tick = f - 1, c->final_state = c->state, c->end = NP_END_NONE;
            c->counted = 1, InterlockedIncrement(&g_joiners_done);
            c->finished = 1;
            np_close(c->s, 0);
            return 0;
        }
        if (c->leave_at && (int)f == c->leave_at) {
            c->done_tick = f - 1, c->final_state = c->state;
            c->phase = 3;
            np_leave(c->s, 2000);
            goto out;
        }
        if (!c->id && !c->unpaced) /* the host keeps a rate (5 ms a tick), so later joiners find a game running */
            while (GetTickCount64() - t0 < (ULONGLONG)f * 5u) np_wait(c->s, 1);
        input_of(c, f, in);
        if (np_tick(c->s, f, in, &t) != NP_GO) { c->end = np_end(c->s), c->desync_tick = np_desync(c->s, NULL, NULL, NULL); break; }
        step(c, &t, 3);
        if (g_verbose && !c->id && f % 500 == 0) printf("[copy 0] tick %u at %llu ms\n", f, (unsigned long long)(GetTickCount64() - t0));
        c->last_present = t.present, c->done_tick = f;
        if (c->plant_at && (int)f == c->plant_at) c->state ^= 1; /* a planted divergence: this copy alone */
    }
    c->final_state = c->state;
    if (c->id) c->counted = 1, InterlockedIncrement(&g_joiners_done);
    else /* the host stays until every joiner has its records */
        for (int w = 0; w < 30000 && g_joiners_done < g_n - 1; w += 5) np_wait(c->s, 5);
out:
    if (c->id && !c->counted) c->counted = 1, InterlockedIncrement(&g_joiners_done);
    c->finished = 1, c->phase = 4;
    np_close(c->s, 2000);
    c->phase = 5;
    return 0;
}

static int fails;
static void expect(int ok, const char *what)
{
    printf("%s %s\n", ok ? "ok  " : "FAIL", what);
    if (!ok) fails++;
}

int main(int argc, char **argv)
{
    const char *sc = argc > 1 ? argv[1] : "clean2";
    int port = argc > 2 ? atoi(argv[2]) : 39700, players = sc[strlen(sc) - 1] - '0', n = players;
    HANDLE th[MAXC];
    setvbuf(stdout, NULL, _IONBF, 0);
    g_verbose = getenv("NP_VERBOSE") != NULL;
    if (!strncmp(sc, "full", 4)) n = players + 1;
    g_n = n;
    for (int i = 0; i < n; i++) {
        Copy *c = &g_c[i];
        memset(c, 0, sizeof *c);
        c->id = i, c->players = players, c->ticks = 600, c->wait_first = 1, c->port = port, c->delay = 3, c->every = 20, c->version = 1;
        c->join_at_ms = i ? 100 + 400 * (i - 1) : 0; /* the later ones join a game already running and replay it */
        snprintf(c->join, sizeof c->join, "127.0.0.1:%d", port);
        if (!strncmp(sc, "bad", 3)) c->test = 1, c->ticks = 400;
    }
    if (!strcmp(sc, "desync3")) g_c[2].plant_at = 250;
    if (!strcmp(sc, "drop3")) g_c[2].vanish_at = 200;
    if (!strcmp(sc, "leave3")) g_c[1].leave_at = 200;
    if (!strcmp(sc, "hostleave3")) g_c[0].leave_at = 300;
    if (!strcmp(sc, "full2")) g_c[2].join_at_ms = 1500, g_c[2].ticks = 10;
    if (!strcmp(sc, "soak2")) /* Robo Pit's on_bad: unpaced, a long run, its delay, check and drop time */
        for (int i = 0; i < n; i++) g_c[i].test = 1, g_c[i].ticks = 6000, g_c[i].unpaced = 1, g_c[i].every = 50, g_c[i].drop = 5000;
    if (!strcmp(sc, "version2")) g_c[1].version = 2, g_c[0].wait_first = 0;
    for (int i = 0; i < n; i++) th[i] = CreateThread(NULL, 0, run, &g_c[i], 0, NULL);
    if (WaitForMultipleObjects((DWORD)n, th, TRUE, strcmp(sc, "soak2") ? 90000u : 400000u) != WAIT_OBJECT_0) {
        printf("FAIL %s: the copies did not finish in 90 s\n", sc);
        fflush(stdout);
        ExitProcess(3);
    }
    for (int i = 0; i < n; i++) {
        Copy *c = &g_c[i];
        printf("copy %d (seat %u): tick %u, state %016llx, present %x, end '%s'%s%s\n", i, c->slot, c->done_tick, (unsigned long long)c->final_state,
               c->last_present, np_end_text(c->end), c->desync_tick ? ", desync at " : "", c->desync_tick ? "(see below)" : "");
        if (c->desync_tick) printf("  desync found at tick %u\n", c->desync_tick);
    }
    if (!strncmp(sc, "clean", 5) || !strncmp(sc, "bad", 3) || !strcmp(sc, "soak2")) {
        int all = 1;
        for (int i = 0; i < n; i++) all &= g_c[i].done_tick == (uint32_t)g_c[i].ticks && g_c[i].final_state == g_c[0].final_state && !g_c[i].end;
        expect(all, "every copy ran every tick and ends with the same state");
        expect(g_c[0].last_present == (1u << players) - 1u, "every seat is in at the end");
        for (int i = 1; i < n; i++) expect(g_c[i].ok_setup && g_c[i].slot == (uint32_t)i, "each joiner took the setup and its own seat");
    } else if (!strcmp(sc, "desync3")) {
        int all = 1;
        for (int i = 0; i < n; i++) all &= g_c[i].end == NP_END_DESYNC && g_c[i].desync_tick > 250 && g_c[i].desync_tick <= 260;
        expect(all, "the planted divergence at tick 250 stops every copy at the next check (tick 260)");
    } else if (!strcmp(sc, "drop3") || !strcmp(sc, "leave3")) {
        int gone = !strcmp(sc, "drop3") ? 2 : 1, stay = 3 - gone;
        expect(g_c[0].done_tick == 600 && g_c[stay].done_tick == 600 && g_c[0].final_state == g_c[stay].final_state && !g_c[0].end && !g_c[stay].end,
               "the host and the player who stays run to the end in step");
        expect(g_c[0].last_present == (1u | 1u << stay), "the seat of the player who went is empty");
    } else if (!strcmp(sc, "hostleave3")) {
        expect(g_c[1].end == NP_END_HOST_LEFT && g_c[2].end == NP_END_HOST_LEFT, "every joiner stops: the host left");
        expect(g_c[1].done_tick >= 299 - 3 && g_c[1].done_tick <= 300 && g_c[1].final_state == g_c[2].final_state, "they stop at the host's last tick, in step");
    } else if (!strcmp(sc, "full2")) {
        expect(g_c[2].end == NP_END_FULL, "a third caller for two seats is turned away");
        expect(g_c[0].final_state == g_c[1].final_state && g_c[1].done_tick == 600, "the two in play on in step");
    } else if (!strcmp(sc, "version2")) {
        expect(g_c[1].end == NP_END_REFUSED, "a copy with other game data is refused");
    } else {
        printf("FAIL no scenario %s\n", sc);
        return 2;
    }
    printf(fails ? "FAIL %s\n" : "PASS %s\n", sc);
    return fails ? 1 : 0;
}
