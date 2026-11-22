/* netplay.c: see netplay.h. The room and lockstep, over any NpTransport.
 *
 * The host decides every tick's record: its own input (taken delay ticks ahead), and each joiner's, which the joiner
 * sends the same delay ticks ahead. It sends each decided record to every joiner, and no copy runs a tick before it has
 * that tick's record. A joiner gets the setup and every record so far, replays them, then sends READY from the first
 * tick the host had not decided when it joined; the host takes it in from then (or from its own next tick). Hashes go
 * to the host, which sends its own to every joiner; whoever finds a difference says so and every copy stops.
 *
 * Messages (the first byte):
 *   FAST, SURE  the in-order stream (net_inputs.c): host to joiner {first u32, n u8, n x {present u8, players x input}};
 *               joiner to host {first u32, n u8, n x input}. FAST on the unreliable channel, SURE on the reliable one
 *   WELCOME     host: {version, slot, players, input_size, delay u8, hash_every u32, host ticks u32, setup bytes u32}
 *   SETUP, SETUP_END  the setup in pieces, then its end
 *   HASH {first u32, n u8, n x u64}   READY {tick u32}   DESYNC {tick u32}   LEAVE   FULL
 * Numbers are little-endian. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include "netplay.h"
#include "net_inputs.h"

enum { M_FAST = 1, M_SURE, M_WELCOME, M_SETUP, M_SETUP_END, M_HASH, M_READY, M_DESYNC, M_LEAVE, M_FULL };
enum { BATCH_R = 200, BATCH_J = 250, BATCH_H = 150, PIECE = 1300, MAX_PEERS = NP_MAX_PLAYERS };
enum { R_HAVE = 1 };

typedef struct Peer {
    int up, slot;                /* slot: the seat it holds, 0 none */
    int setup_sent, leaving, lost;
    NetInputs out, in;
    uint32_t r_sent, ready_from;
    uint64_t *theirs;
    uint8_t *thave;
    uint32_t hcap;
} Peer;

struct NpSession {
    NpGame g;
    NpTransport t;
    int host, players, isz, rsz, delay, every, wait_first;
    const char *word;
    /* records, by tick: flags, present mask, the inputs that came (host: bit p), then players x input_size bytes */
    uint8_t *flags, *present, *got, *inp;
    uint32_t cap, last_final, own_next;
    /* hashes: this copy's by check number */
    uint64_t *mine;
    uint8_t *mhave;
    uint32_t mcap, h_last, matched;
    /* host */
    Peer peer[MAX_PEERS];
    int seat[NP_MAX_PLAYERS];    /* the peer in each seat, -1 none */
    uint32_t j0[NP_MAX_PLAYERS]; /* the tick each seat plays from, 0 not in */
    uint8_t *setup;
    uint32_t setup_len, refused_seen;
    int setup_set;
    NetStats gone;               /* links that have closed, added up */
    /* joiner */
    int slot, welcomed, setup_end, ready, host_left, host_lost, full, refused, said_hello;
    uint32_t host_ticks, j_sent, setup_got, give_up_start, join_start;
    uint8_t *own;                /* this joiner's inputs by tick */
    uint32_t ocap;
    /* the end */
    NpEnd end;
    uint32_t desync, desync_theirs;
    uint64_t desync_a, desync_b;
    /* waits */
    uint32_t waits;
    double wait_ms, wait_max;
    uint64_t waited_us;
};

#define L(s) (s)->t.lock((s)->t.self)
#define U(s) (s)->t.unlock((s)->t.self)

static void w32(uint8_t *p, uint32_t v) { p[0] = (uint8_t)v, p[1] = (uint8_t)(v >> 8), p[2] = (uint8_t)(v >> 16), p[3] = (uint8_t)(v >> 24); }
static uint32_t r32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static void w64(uint8_t *p, uint64_t v) { w32(p, (uint32_t)v), w32(p + 4, (uint32_t)(v >> 32)); }
static uint64_t r64(const uint8_t *p) { return (uint64_t)r32(p) | (uint64_t)r32(p + 4) << 32; }

static void say(NpSession *s, const char *fmt, ...)
{
    char b[400];
    va_list a;
    if (!s->g.log) return;
    va_start(a, fmt);
    vsnprintf(b, sizeof b, fmt, a);
    va_end(a);
    s->g.log(s->g.ctx, b);
}

static void event(NpSession *s, NpEventKind k, int slot, int said, uint32_t tick)
{
    NpEvent e;
    e.kind = k, e.slot = slot, e.said = said, e.tick = tick;
    if (s->g.event) s->g.event(s->g.ctx, &e);
}

static void *grow(void *p, uint32_t have, uint32_t want, size_t each)
{
    uint8_t *q = (uint8_t *)realloc(p, (size_t)want * each);
    if (!q) { fprintf(stderr, "netplay: out of memory\n"); abort(); }
    memset(q + (size_t)have * each, 0, (size_t)(want - have) * each);
    return q;
}

static uint32_t room_for(uint32_t have, uint32_t i, uint32_t first)
{
    uint32_t n = have ? have : first;
    while (n <= i) n *= 2;
    return n;
}

/* the record of tick f, made when first asked for */
static void rec(NpSession *s, uint32_t f)
{
    if (f < s->cap) return;
    {
        uint32_t n = room_for(s->cap, f, 1u << 14);
        s->flags = (uint8_t *)grow(s->flags, s->cap, n, 1);
        s->present = (uint8_t *)grow(s->present, s->cap, n, 1);
        s->got = (uint8_t *)grow(s->got, s->cap, n, 1);
        s->inp = (uint8_t *)grow(s->inp, s->cap, n, (size_t)s->players * (size_t)s->isz);
        s->cap = n;
    }
}
static uint8_t *in_of(NpSession *s, uint32_t f, int slot) { rec(s, f); return s->inp + ((size_t)f * (size_t)s->players + (size_t)slot) * (size_t)s->isz; }

static uint8_t *own_at(NpSession *s, uint32_t f)
{
    if (f >= s->ocap) {
        uint32_t n = room_for(s->ocap, f, 1u << 14);
        s->own = (uint8_t *)grow(s->own, s->ocap, n, (size_t)s->isz);
        s->ocap = n;
    }
    return s->own + (size_t)f * (size_t)s->isz;
}

static void mine_at(NpSession *s, uint32_t i)
{
    if (i < s->mcap) return;
    {
        uint32_t n = room_for(s->mcap, i, 1024u);
        s->mine = (uint64_t *)grow(s->mine, s->mcap, n, sizeof *s->mine);
        s->mhave = (uint8_t *)grow(s->mhave, s->mcap, n, 1);
        s->mcap = n;
    }
}

static void theirs_at(Peer *p, uint32_t i)
{
    if (i < p->hcap) return;
    {
        uint32_t n = room_for(p->hcap, i, 1024u);
        p->theirs = (uint64_t *)grow(p->theirs, p->hcap, n, sizeof *p->theirs);
        p->thave = (uint8_t *)grow(p->thave, p->hcap, n, 1);
        p->hcap = n;
    }
}

/* ---- sending ---- */
static void send_msg(NpSession *s, int peer, int reliable, const void *m, int len) { s->t.send(s->t.self, peer, reliable, m, len); }

/* a message of the in-order stream: the sure copy on the reliable channel, the fast one (repeating the last few) unreliable */
static void stream_send(NpSession *s, int peer, NetInputs *out, const uint8_t *msg, int len, int fast)
{
    uint8_t f[NET_MAX_MSG], r[NET_MAX_MSG];
    int fl = 0, rl = 0;
    if (net_inputs_pack(out, msg, len, f + 1, NET_MAX_MSG - 1, &fl, r + 1, NET_MAX_MSG - 1, &rl)) return;
    r[0] = M_SURE;
    send_msg(s, peer, 1, r, rl + 1);
    if (fast && fl) f[0] = M_FAST, send_msg(s, peer, 0, f, fl + 1);
}

static void desync_found(NpSession *s, uint32_t tick, uint64_t a, uint64_t b, int theirs)
{
    if (s->desync) return;
    s->desync = tick ? tick : 1, s->desync_a = a, s->desync_b = b, s->desync_theirs = theirs;
}

static void hash_check(NpSession *s, int pi, uint32_t i)
{
    Peer *p = &s->peer[pi];
    if (i >= s->mcap || i >= p->hcap || !s->mhave[i] || !p->thave[i]) return;
    if (s->mine[i] == p->theirs[i]) s->matched++;
    else desync_found(s, i * (uint32_t)s->every, s->mine[i], p->theirs[i], 0);
}

static void send_hashes(NpSession *s, int peer, uint32_t first, uint32_t last)
{
    uint8_t m[6 + BATCH_H * 8];
    while (first <= last) {
        uint32_t n = last - first + 1u;
        if (n > BATCH_H) n = BATCH_H;
        m[0] = M_HASH, w32(m + 1, first), m[5] = (uint8_t)n;
        for (uint32_t i = 0; i < n; i++) mine_at(s, first + i), w64(m + 6 + 8 * i, s->mine[first + i]);
        send_msg(s, peer, 1, m, 6 + 8 * (int)n);
        first += n;
    }
}

/* host: every decided record a peer has not had yet */
static void send_records(NpSession *s, int pi)
{
    Peer *p = &s->peer[pi];
    int each = 1 + s->players * s->isz, batch = (NET_INPUT_MSG - 5) / each;
    uint8_t m[NET_INPUT_MSG];
    if (batch > BATCH_R) batch = BATCH_R;
    while (p->r_sent && p->r_sent <= s->last_final) {
        uint32_t first = p->r_sent, n = s->last_final - first + 1u;
        if (n > (uint32_t)batch) n = (uint32_t)batch;
        w32(m, first), m[4] = (uint8_t)n;
        for (uint32_t i = 0; i < n; i++) {
            uint8_t *o = m + 5 + (size_t)each * i;
            o[0] = s->present[first + i];
            memcpy(o + 1, in_of(s, first + i, 0), (size_t)s->players * (size_t)s->isz);
        }
        p->r_sent += n;
        stream_send(s, pi, &p->out, m, 5 + each * (int)n, p->r_sent > s->last_final);
    }
}

/* joiner: its inputs up to upto */
static void send_inputs(NpSession *s, uint32_t upto)
{
    int batch = (NET_INPUT_MSG - 5) / s->isz;
    uint8_t m[NET_INPUT_MSG];
    if (batch > BATCH_J) batch = BATCH_J;
    while (s->j_sent <= upto) {
        uint32_t first = s->j_sent, n = upto - first + 1u;
        if (n > (uint32_t)batch) n = (uint32_t)batch;
        w32(m, first), m[4] = (uint8_t)n;
        for (uint32_t i = 0; i < n; i++) memcpy(m + 5 + (size_t)s->isz * i, own_at(s, first + i), (size_t)s->isz);
        s->j_sent += n;
        stream_send(s, 0, &s->peer[0].out, m, 5 + s->isz * (int)n, s->j_sent > upto);
    }
}

static void send_setup(NpSession *s, int pi)
{
    Peer *p = &s->peer[pi];
    uint8_t m[NET_MAX_MSG];
    m[0] = M_WELCOME, m[1] = NP_VERSION, m[2] = (uint8_t)p->slot, m[3] = (uint8_t)s->players, m[4] = (uint8_t)s->isz,
    m[5] = (uint8_t)s->delay, w32(m + 6, (uint32_t)s->every), w32(m + 10, s->last_final), w32(m + 14, s->setup_len);
    send_msg(s, pi, 1, m, 18);
    for (uint32_t o = 0; o < s->setup_len; o += PIECE) {
        uint32_t n = s->setup_len - o < PIECE ? s->setup_len - o : PIECE;
        m[0] = M_SETUP;
        memcpy(m + 1, s->setup + o, n);
        send_msg(s, pi, 1, m, (int)n + 1);
    }
    m[0] = M_SETUP_END;
    send_msg(s, pi, 1, m, 1);
    if (s->h_last) send_hashes(s, pi, 1, s->h_last);
    p->r_sent = 1, p->setup_sent = 1;
    say(s, "netplay: player %d connected; they replay the %u %ss so far, then join", p->slot + 1, s->last_final, s->word);
    event(s, NP_EV_CONNECTED, p->slot, 0, s->last_final);
}

/* host, lock held: a new player gets the setup, the hashes and every record so far; then each new record */
static void service(NpSession *s)
{
    for (int i = 0; i < MAX_PEERS; i++) {
        Peer *p = &s->peer[i];
        if (!p->up || !p->slot) continue;
        if (!p->setup_sent && s->setup_set) send_setup(s, i);
        if (p->setup_sent) send_records(s, i);
    }
}

/* ---- what comes in (the transport's worker, lock held) ---- */
static void take_stream(NpSession *s, int pi)
{
    Peer *p = &s->peer[pi];
    uint8_t m[NET_INPUT_MSG];
    int n, each = s->host ? s->isz : 1 + s->players * s->isz;
    while ((n = net_inputs_next(&p->in, m, sizeof m)) > 0) {
        uint32_t first = n >= 5 ? r32(m) : 0u, k = n >= 5 ? m[4] : 0u;
        if (!first || first > (1u << 26) || n < 5 + (int)k * each) continue;
        for (uint32_t i = 0; i < k; i++) {
            uint32_t f = first + i;
            const uint8_t *o = m + 5 + (size_t)each * i;
            if (s->host) {
                if (f > s->last_final && p->slot) memcpy(in_of(s, f, p->slot), o, (size_t)s->isz), s->got[f] |= (uint8_t)(1u << p->slot);
            } else {
                rec(s, f);
                s->flags[f] = R_HAVE, s->present[f] = o[0];
                memcpy(in_of(s, f, 0), o + 1, (size_t)s->players * (size_t)s->isz);
            }
        }
    }
}

static void on_setup(NpSession *s, const uint8_t *m, int len)
{
    if (s->setup_end) return;
    if (m[0] == M_WELCOME && len >= 18) {
        if (m[1] != NP_VERSION || m[3] != s->players || m[4] != s->isz) {
            say(s, "netplay: the host's game has %d seats and %d-byte inputs, this one %d and %d: refused", m[3], m[4], s->players, s->isz);
            s->refused = 1;
            return;
        }
        s->slot = m[2], s->delay = m[5], s->every = (int)r32(m + 6), s->host_ticks = r32(m + 10), s->setup_len = r32(m + 14);
        s->last_final = s->host_ticks, s->setup_got = 0, s->welcomed = 1;
        free(s->setup);
        s->setup = s->setup_len && s->setup_len < (1u << 24) ? (uint8_t *)malloc(s->setup_len) : NULL;
        if (!s->setup) s->setup_len = 0;
    } else if (m[0] == M_SETUP && s->welcomed && s->setup && s->setup_got + (uint32_t)(len - 1) <= s->setup_len) {
        memcpy(s->setup + s->setup_got, m + 1, (size_t)len - 1), s->setup_got += (uint32_t)(len - 1);
    } else if (m[0] == M_SETUP_END && s->welcomed) {
        s->setup_end = 1;
    }
}

static int on_msg(void *ctx, int pi, const uint8_t *m, int len, int reliable)
{
    NpSession *s = (NpSession *)ctx;
    Peer *p;
    if (pi < 0 || pi >= MAX_PEERS || len < 1) return 1;
    p = &s->peer[pi];
    switch (m[0]) {
    case M_FAST:
    case M_SURE:
        if (s->host && !p->slot) break;
        if (reliable && !net_inputs_fits(&p->in, m + 1, len - 1)) return 0;
        net_inputs_on_packet(&p->in, m + 1, len - 1);
        take_stream(s, pi);
        break;
    case M_HASH:
        if (len >= 6 && len >= 6 + 8 * m[5] && r32(m + 1) < (1u << 22))
            for (uint32_t i = 0, at = r32(m + 1); i < m[5]; i++) {
                theirs_at(p, at + i);
                p->theirs[at + i] = r64(m + 6 + 8 * i), p->thave[at + i] = 1;
                hash_check(s, pi, at + i);
            }
        break;
    case M_READY:
        if (s->host && len >= 5) p->ready_from = r32(m + 1);
        break;
    case M_DESYNC:
        if (len >= 5 && !s->desync) s->desync = r32(m + 1), s->desync_theirs = 1;
        break;
    case M_LEAVE:
        if (s->host) p->leaving = 1;
        else s->host_left = 1;
        break;
    case M_FULL:
        if (!s->host) s->full = 1;
        break;
    default:
        if (!s->host) on_setup(s, m, len);
    }
    return 1;
}

static int free_seat(NpSession *s)
{
    for (int k = 1; k < s->players; k++)
        if (s->seat[k] < 0) return k;
    return 0;
}

static void link_stats_add(NetStats *to, const NetStats *t)
{
    to->sent += t->sent, to->received += t->received, to->retransmits += t->retransmits, to->duplicates += t->duplicates;
    to->bad += t->bad, to->dropped_dgrams += t->dropped_dgrams, to->refused += t->refused;
    if (t->rtt_ms > to->rtt_ms) to->rtt_ms = t->rtt_ms;
}

static void on_peer(void *ctx, int pi, NetState from, NetState to)
{
    NpSession *s = (NpSession *)ctx;
    Peer *p;
    if (pi < 0 || pi >= MAX_PEERS) return;
    p = &s->peer[pi];
    if (to == NET_ESTABLISHED) {
        p->up = 1, p->setup_sent = 0, p->leaving = 0, p->lost = 0, p->r_sent = 0, p->ready_from = 0;
        net_inputs_init(&p->out), net_inputs_init(&p->in);
        if (p->thave) memset(p->thave, 0, p->hcap);
        if (!s->host) return;
        p->slot = free_seat(s);
        if (!p->slot) {
            uint8_t m = M_FULL;
            say(s, "netplay: a caller was turned away: all %d seats are taken", s->players);
            send_msg(s, pi, 1, &m, 1);
            event(s, NP_EV_TURNED_AWAY, 0, 1, s->last_final);
            return;
        }
        s->seat[p->slot] = pi, s->j0[p->slot] = 0;
        for (uint32_t f = s->last_final + 1u; f < s->cap; f++) s->got[f] &= (uint8_t)~(1u << p->slot);
    } else if (from == NET_ESTABLISHED) {
        link_stats_add(&s->gone, s->t.stats(s->t.self, pi));
        p->up = 0;
        if (s->host) p->lost = 1; /* its seat empties at the next tick */
        else s->host_lost = 1;
    }
}

/* ---- the frame thread ---- */
static const char *what_name(NpWaitFor w)
{
    static const char *const n[] = {"a player to join", "a player's input", "the host's inputs"};
    return n[w];
}

static uint32_t now_ms(void);

/* host, lock held, at each tick's start: players who left or were lost, a caller turned away */
static void host_watch(NpSession *s, uint32_t f)
{
    uint32_t r = s->t.turned_away(s->t.self);
    if (r > s->refused_seen) say(s, "netplay: %s %u: a caller with another version of the game was turned away", s->word, f), event(s, NP_EV_TURNED_AWAY, 0, 0, f);
    s->refused_seen = r;
    for (int i = 0; i < MAX_PEERS; i++) {
        Peer *p = &s->peer[i];
        int k = p->slot;
        if (!k || (!p->lost && !p->leaving)) continue;
        if (s->j0[k] || p->ready_from) say(s, "netplay: player %d %s at %s %u; seat %d is empty from here", k + 1, p->leaving ? "said goodbye" : "left", s->word, f, k + 1);
        if (s->j0[k] || p->ready_from || p->setup_sent) event(s, NP_EV_LEFT, k, p->leaving, f);
        s->j0[k] = 0, p->ready_from = 0, s->seat[k] = -1, p->slot = 0;
        p->leaving = 0, p->lost = 0;
    }
}

static int enough(NpSession *s, uint32_t f, NpWaitFor what, int k)
{
    if (s->desync) return 1;
    if (!s->host) return s->host_left || s->host_lost || (s->flags[f] & R_HAVE);
    if (what == NP_WAIT_FIRST) {
        for (int i = 0; i < MAX_PEERS; i++)
            if (s->peer[i].up && s->peer[i].slot && s->peer[i].ready_from) return 1;
        return 0;
    }
    {
        int pi = s->seat[k];
        return pi < 0 || !s->peer[pi].up || s->peer[pi].leaving || (s->got[f] >> k & 1);
    }
}

/* lock held on entry and exit: until the tick can go on */
static void wait_for(NpSession *s, uint32_t f, NpWaitFor what, int k)
{
    uint32_t t0 = now_ms(), w;
    int told = 0;
    while (!enough(s, f, what, k)) {
        if (s->host) service(s);
        U(s);
        if (s->g.idle) s->g.idle(s->g.ctx, what, now_ms() - t0);
        else s->t.wait(s->t.self, 2);
        L(s);
        if (!told && now_ms() - t0 > 1000) told = 1, say(s, "netplay: %s %u: waiting for %s", s->word, f, what_name(what));
    }
    w = now_ms() - t0;
    s->waits++, s->wait_ms += w, s->waited_us += (uint64_t)w * 1000u;
    if (w > s->wait_max) s->wait_max = w;
}

static void host_tick(NpSession *s, uint32_t f, const void *input)
{
    uint8_t pres = 1;
    while (s->own_next < f + (uint32_t)s->delay) memset(in_of(s, s->own_next++, 0), 0, (size_t)s->isz); /* before any input was taken */
    memcpy(in_of(s, f + (uint32_t)s->delay, 0), input, (size_t)s->isz), s->own_next = f + (uint32_t)s->delay + 1u;
    service(s);
    if (f == 1 && s->wait_first) wait_for(s, f, NP_WAIT_FIRST, 0);
    for (int i = 0; i < MAX_PEERS; i++) {
        Peer *p = &s->peer[i];
        if (p->up && p->slot && p->ready_from) {
            s->j0[p->slot] = p->ready_from > f ? p->ready_from : f, p->ready_from = 0;
            say(s, "netplay: player %d is in from %s %u, delay %d %ss", p->slot + 1, s->word, s->j0[p->slot], s->delay, s->word);
            event(s, NP_EV_IN, p->slot, 0, s->j0[p->slot]);
        }
    }
    for (int k = 1; k < s->players; k++) {
        if (!s->j0[k] || f < s->j0[k]) {
            memset(in_of(s, f, k), 0, (size_t)s->isz);
            continue;
        }
        if (!(s->got[f] >> k & 1)) wait_for(s, f, NP_WAIT_PLAYER, k);
        if (s->got[f] >> k & 1) pres = (uint8_t)(pres | 1u << k);
        else {
            say(s, "netplay: %s %u: player %d is gone; seat %d is empty from here", s->word, f, k + 1, k + 1);
            s->j0[k] = 0;
            memset(in_of(s, f, k), 0, (size_t)s->isz);
        }
    }
    s->present[f] = pres, s->flags[f] = R_HAVE, s->last_final = f;
    service(s);
}

static void join_tick(NpSession *s, uint32_t f, const void *input)
{
    rec(s, f);
    if (!s->ready && f > s->host_ticks && !(s->flags[f] & R_HAVE)) {
        uint8_t m[5];
        s->ready = 1, s->j_sent = f;
        for (uint32_t g = f; g < f + (uint32_t)s->delay; g++) memset(own_at(s, g), 0, (size_t)s->isz);
        m[0] = M_READY, w32(m + 1, f);
        send_msg(s, 0, 1, m, 5);
        say(s, "netplay: caught up with the host at %s %u: playing live as player %d", s->word, f, s->slot + 1);
        event(s, NP_EV_CAUGHT_UP, s->slot, 0, f);
    }
    if (s->ready) {
        memcpy(own_at(s, f + (uint32_t)s->delay), input, (size_t)s->isz);
        send_inputs(s, f + (uint32_t)s->delay);
    }
    if (!(s->flags[f] & R_HAVE)) wait_for(s, f, NP_WAIT_HOST, 0);
}

/* lock held: this copy's hash of tick f; it goes to the other side, and is checked */
static void hash_put(NpSession *s, uint32_t f, uint64_t h)
{
    uint32_t i = f / (uint32_t)s->every;
    mine_at(s, i);
    s->mine[i] = h, s->mhave[i] = 1, s->h_last = i;
    for (int pi = 0; pi < MAX_PEERS; pi++) {
        Peer *p = &s->peer[pi];
        if (!p->up || (s->host && !p->setup_sent)) continue;
        send_hashes(s, pi, i, i);
        hash_check(s, pi, i);
    }
}

static int stop_desync(NpSession *s)
{
    if (!s->desync_theirs) {
        uint8_t m[5];
        m[0] = M_DESYNC, w32(m + 1, s->desync);
        for (int pi = 0; pi < MAX_PEERS; pi++)
            if (s->peer[pi].up) send_msg(s, pi, 1, m, 5);
        say(s, "netplay: DESYNC at %s %u: this copy's hash %016llx, the other's %016llx: the copies went out of step", s->word, s->desync,
            (unsigned long long)s->desync_a, (unsigned long long)s->desync_b);
    } else {
        say(s, "netplay: DESYNC at %s %u, found by another copy: the copies went out of step", s->word, s->desync);
    }
    s->end = NP_END_DESYNC;
    return NP_STOP;
}

int np_tick(NpSession *s, uint32_t f, const void *input, NpTick *out)
{
    int r = NP_GO;
    if (s->end) return NP_STOP;
    L(s);
    if (s->host) host_watch(s, f); /* a joiner the host said goodbye to still runs every record it has: they came first */
    if (s->host) host_tick(s, f, input);
    else join_tick(s, f, input);
    if (s->desync) r = stop_desync(s);
    else if (!s->host && !(s->flags[f] & R_HAVE)) {
        s->end = s->host_left ? NP_END_HOST_LEFT : NP_END_HOST_LOST;
        say(s, "netplay: %s %u: the host %s", s->word, f, s->host_left ? "left the game" : "is gone");
        r = NP_STOP;
    }
    if (r == NP_GO) {
        out->tick = f, out->present = s->present[f];
        memcpy(out->input, in_of(s, f, 0), (size_t)s->players * (size_t)s->isz);
    }
    U(s);
    if (r == NP_GO && s->every > 0 && f % (uint32_t)s->every == 0 && s->g.hash) {
        uint64_t h = s->g.hash(s->g.ctx, f);
        L(s);
        hash_put(s, f, h);
        if (s->desync) r = stop_desync(s);
        U(s);
    }
    return r;
}

/* ---- set up and end ---- */
#ifdef _WIN32
#include <windows.h>
static uint32_t now_ms(void) { return (uint32_t)GetTickCount64(); }
#else
#include <time.h>
static uint32_t now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint32_t)(t.tv_sec * 1000u + t.tv_nsec / 1000000u);
}
#endif

void np_digest(const uint8_t game[NET_DIGEST], uint8_t out[NET_DIGEST])
{
    static const char tag[] = "phangrade netplay";
    uint32_t x = 0x9e3779b9u ^ NP_VERSION;
    for (size_t i = 0; i < sizeof tag; i++) x = (x ^ (uint8_t)tag[i]) * 16777619u;
    for (int i = 0; i < NET_DIGEST; i++) {
        x ^= x << 13, x ^= x >> 17, x ^= x << 5;
        out[i] = (uint8_t)(game[i] ^ x);
    }
}

static void log_thunk(void *ctx, const char *line)
{
    NpSession *s = (NpSession *)ctx;
    if (s->g.log) s->g.log(s->g.ctx, line);
}

NpSession *np_start(const NpGame *game, const NpConfig *cfg)
{
    NpSession *s;
    uint8_t dg[NET_DIGEST];
    if (game->players < 2 || game->players > NP_MAX_PLAYERS || game->input_size < 1 || game->input_size > NP_MAX_INPUT) return NULL;
    s = (NpSession *)calloc(1, sizeof *s);
    if (!s) return NULL;
    s->g = *game, s->host = cfg->join == NULL, s->players = game->players, s->isz = game->input_size;
    s->delay = cfg->delay >= 0 && cfg->delay <= 30 ? cfg->delay : 3, s->every = cfg->hash_every > 0 ? cfg->hash_every : 0;
    s->wait_first = cfg->wait_first, s->own_next = 1, s->word = game->tick_word && *game->tick_word ? game->tick_word : "tick";
    for (int k = 0; k < NP_MAX_PLAYERS; k++) s->seat[k] = -1;
    for (int i = 0; i < MAX_PEERS; i++) net_inputs_init(&s->peer[i].out), net_inputs_init(&s->peer[i].in);
    rec(s, 1);
    np_digest(cfg->digest, dg);
    if ((cfg->open ? cfg->open : np_udp_transport)(&s->t, cfg, dg, on_msg, on_peer, s, log_thunk, s)) {
        free(s->flags), free(s->present), free(s->got), free(s->inp), free(s);
        return NULL;
    }
    s->join_start = now_ms();
    return s;
}

int np_is_host(const NpSession *s) { return s->host; }
int np_slot(const NpSession *s) { return s->host ? 0 : s->slot; }
int np_delay(const NpSession *s) { return s->delay; }
int np_hash_every(const NpSession *s) { return s->every; }
uint32_t np_host_ticks(const NpSession *s) { return s->host_ticks; }
NpEnd np_end(const NpSession *s) { return s->end; }
uint64_t np_waited_us(const NpSession *s) { return s->waited_us; }

void np_set_setup(NpSession *s, const void *blob, uint32_t len)
{
    L(s);
    free(s->setup);
    s->setup = len ? (uint8_t *)malloc(len) : NULL;
    s->setup_len = s->setup ? len : 0;
    if (s->setup) memcpy(s->setup, blob, len);
    s->setup_set = 1;
    U(s);
}

const uint8_t *np_setup(const NpSession *s, uint32_t *len)
{
    *len = s->setup_got == s->setup_len ? s->setup_len : 0;
    return *len ? s->setup : NULL;
}

int np_join(NpSession *s, uint32_t give_up_ms)
{
    NetState st;
    int r = NP_WAIT;
    uint32_t t = now_ms() - s->join_start;
    if (s->host) return NP_GO;
    L(s);
    st = s->t.state(s->t.self, 0);
    if (s->setup_end) r = NP_GO;
    else if (s->refused || st == NET_REFUSED) s->end = NP_END_REFUSED, r = NP_STOP;
    else if (s->full) s->end = NP_END_FULL, r = NP_STOP;
    else if (t >= give_up_ms) s->end = NP_END_NO_HOST, r = NP_STOP;
    else if (st == NET_TIMED_OUT || st == NET_CLOSED) s->host_lost = 0, s->t.reconnect(s->t.self); /* the host was not up yet */
    if (!s->said_hello && t > 2000 && r == NP_WAIT) s->said_hello = 1, say(s, "netplay: waiting for the host");
    U(s);
    if (r == NP_WAIT) s->t.wait(s->t.self, 2);
    if (r == NP_GO) s->host_lost = 0;
    return r;
}

void np_wait(NpSession *s, uint32_t ms) { s->t.wait(s->t.self, ms); }
void np_finish(NpSession *s, uint32_t ms) { s->t.finish(s->t.self, ms); }

const char *np_end_text(NpEnd e)
{
    static const char *const n[] = {"", "the copies went out of step", "the host left the game", "the host is gone",
                                    "the host runs another version of the game", "every seat is taken", "no host answered"};
    return (unsigned)e < sizeof n / sizeof n[0] ? n[e] : "?";
}

uint32_t np_desync(const NpSession *s, uint64_t *mine, uint64_t *theirs, int *found_by_other)
{
    if (mine) *mine = s->desync_a;
    if (theirs) *theirs = s->desync_b;
    if (found_by_other) *found_by_other = (int)s->desync_theirs;
    return s->desync;
}

void np_leave(NpSession *s, uint32_t ms)
{
    uint8_t m = M_LEAVE;
    L(s);
    for (int pi = 0; pi < MAX_PEERS; pi++)
        if (s->peer[pi].up) send_msg(s, pi, 1, &m, 1);
    U(s);
    s->t.finish(s->t.self, ms);
}

uint32_t np_turned_away(NpSession *s)
{
    uint32_t r;
    L(s), r = s->t.turned_away(s->t.self), U(s);
    return r;
}

uint32_t np_players_in(NpSession *s)
{
    uint32_t m = 1;
    L(s);
    for (int k = 1; k < s->players; k++)
        if (s->j0[k]) m |= 1u << k;
    U(s);
    return m;
}

void np_summary(NpSession *s, NpSummary *o)
{
    memset(o, 0, sizeof *o);
    L(s);
    o->checks_matched = s->matched, o->waits = s->waits, o->wait_ms = s->wait_ms, o->wait_max_ms = s->wait_max;
    o->turned_away = s->t.turned_away(s->t.self), o->lost = s->t.lost(s->t.self);
    o->link = s->gone;
    for (int pi = 0; pi < MAX_PEERS; pi++)
        if (s->peer[pi].up) link_stats_add(&o->link, s->t.stats(s->t.self, pi));
    U(s);
}

void np_close(NpSession *s, uint32_t ms)
{
    if (!s) return;
    s->t.finish(s->t.self, ms);
    s->t.stop(s->t.self);
    for (int i = 0; i < MAX_PEERS; i++) free(s->peer[i].theirs), free(s->peer[i].thave);
    free(s->flags), free(s->present), free(s->got), free(s->inp), free(s->mine), free(s->mhave), free(s->setup), free(s->own);
    free(s);
}
