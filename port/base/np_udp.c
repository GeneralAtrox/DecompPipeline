/* np_udp.c: netplay's UDP transport (netplay.h NpTransport). One socket, one net_link per other copy: a joiner has one,
 * to the host; a host has one per player and a door, a listening link that answers callers. A caller the door lets in
 * (same version, same game: net_link's handshake) gets a link of its own, bound to its address, and the door listens
 * again. A worker thread keeps every link (packets in, retries, keep-alives, time-outs) while the game runs, draws or
 * waits, and hands each message to the session with the lock held. Reliable messages beyond a link's window wait in a
 * queue of their own (a late joiner's history). The planted bad network (loss, lag, jitter) is a test aid.
 *
 * Nearest existing: base/net_udp.c, now deleted (the same socket, worker and test network for one link; a process-wide single
 * instance). This one holds any number of links and any number of instances, so a test runs several copies at once. */
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <bcrypt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include "netplay.h"
#pragma comment(lib, "ws2_32.lib")
#pragma comment(lib, "bcrypt.lib")

#define PEERS NP_MAX_PLAYERS
#define TEST_HELD 4096
#define QUEUE_MAX 65536          /* reliable messages waiting past a link's window before that link is given up */

typedef struct Msg { uint16_t len; uint8_t data[NET_MAX_MSG]; } Msg;
typedef struct NpUdp NpUdp;

typedef struct UPeer {
    NpUdp *u;
    NetLink *link;
    struct sockaddr_in addr;
    int bound;
    NetState last;
    Msg **q;                     /* the queue past the window: a ring of q_cap */
    uint32_t q_head, q_count, q_cap;
    uint8_t held[NET_MAX_MSG];   /* a message the session had no room for yet */
    int held_len, held_rel;
} UPeer;

typedef struct Door { NpUdp *u; struct sockaddr_in to; } Door;

typedef struct Held { uint32_t due; int len; struct sockaddr_in to; uint8_t data[NET_MAX_PACKET]; } Held;

struct NpUdp {
    SRWLOCK lock;
    SOCKET s;
    int hosting, joining, wsa;
    struct sockaddr_in join_addr;
    UPeer peer[PEERS];
    NetLink *door;
    Door door_route;
    uint32_t turned_away_before; /* doors before this one */
    uint8_t digest[NET_DIGEST];
    uint32_t drop_ms;
    NpOnMessage on_msg;
    NpOnPeer on_peer;
    void *ctx;
    void (*log)(void *, const char *);
    void *log_ctx;
    HANDLE heard, thread;
    volatile LONG stop;
    LARGE_INTEGER freq;
    Held *test;
    int loss, lag, jitter;
    uint32_t lost;
};

static void say(NpUdp *u, const char *fmt, ...)
{
    char b[300];
    va_list a;
    if (!u->log) return;
    va_start(a, fmt);
    vsnprintf(b, sizeof b, fmt, a);
    va_end(a);
    u->log(u->log_ctx, b);
}
static void lock(void *self) { AcquireSRWLockExclusive(&((NpUdp *)self)->lock); }
static void unlock(void *self) { ReleaseSRWLockExclusive(&((NpUdp *)self)->lock); }
static uint32_t now_ms(NpUdp *u)
{
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return (uint32_t)(c.QuadPart * 1000 / u->freq.QuadPart);
}
static uint32_t rnd(uint32_t below)
{
    uint32_t r = 0;
    BCryptGenRandom(NULL, (PUCHAR)&r, sizeof r, BCRYPT_USE_SYSTEM_PREFERRED_RNG);
    return below ? r % below : r;
}
static const char *state_name(NetState s)
{
    static const char *const n[] = {"idle", "listening", "connecting", "up", "closed", "timed out", "refused"};
    return (unsigned)s < sizeof n / sizeof n[0] ? n[s] : "?";
}
static int same(const struct sockaddr_in *a, const struct sockaddr_in *b) { return a->sin_addr.s_addr == b->sin_addr.s_addr && a->sin_port == b->sin_port; }

/* ---- the wire, through the test network when one is planted ---- */
static void raw_send(NpUdp *u, const struct sockaddr_in *to, const uint8_t *p, int len) { sendto(u->s, (const char *)p, len, 0, (const struct sockaddr *)to, sizeof *to); }

static void test_tick(NpUdp *u, uint32_t now, int all)
{
    for (unsigned i = 0; u->test && i < TEST_HELD; i++)
        if (u->test[i].len && (all || (int)(now - u->test[i].due) >= 0)) raw_send(u, &u->test[i].to, u->test[i].data, u->test[i].len), u->test[i].len = 0;
}

static void carry(NpUdp *u, const struct sockaddr_in *to, const uint8_t *p, int len)
{
    if (!u->test) { raw_send(u, to, p, len); return; }
    if (rnd(100) < (uint32_t)u->loss) { u->lost++; return; }
    for (unsigned i = 0; i < TEST_HELD; i++) {
        if (u->test[i].len) continue;
        u->test[i].due = now_ms(u) + (uint32_t)u->lag + rnd((uint32_t)u->jitter + 1u);
        u->test[i].len = len, u->test[i].to = *to;
        memcpy(u->test[i].data, p, (size_t)len);
        return;
    }
    u->lost++;
}

static void peer_carrier(void *ctx, const uint8_t *p, int len)
{
    UPeer *e = (UPeer *)ctx;
    if (e->bound) carry(e->u, &e->addr, p, len);
}
static void door_carrier(void *ctx, const uint8_t *p, int len)
{
    Door *d = (Door *)ctx;
    carry(d->u, &d->to, p, len);
}

/* ---- links ---- */
static NetLink *new_link(NpUdp *u, NetCarrier c, void *ctx)
{
    NetLink *l = (NetLink *)malloc(sizeof *l);
    if (!l) { fprintf(stderr, "network: out of memory\n"); abort(); }
    net_link_init(l, c, ctx, u->digest, rnd(0));
    if (u->drop_ms) l->timeout_ms = u->drop_ms;
    return l;
}

static void queue_clear(UPeer *e)
{
    while (e->q_count) free(e->q[e->q_head]), e->q_head = (e->q_head + 1) % e->q_cap, e->q_count--;
    e->q_head = 0, e->held_len = 0;
}

static int send_(void *self, int peer, int reliable, const void *msg, int len)
{
    NpUdp *u = (NpUdp *)self;
    UPeer *e;
    Msg *m;
    if (peer < 0 || peer >= PEERS) return -1;
    e = &u->peer[peer];
    if (!e->link || net_link_state(e->link) != NET_ESTABLISHED || len <= 0 || len > NET_MAX_MSG) return -1;
    if (!reliable) return net_link_send(e->link, 0, msg, len, now_ms(u));
    if (!e->q_count && net_link_send(e->link, 1, msg, len, now_ms(u)) == 0) return 0;
    if (e->q_count == QUEUE_MAX) {
        say(u, "network: player link %d stopped taking messages; it closes", peer);
        net_link_close(e->link);
        return -1;
    }
    if (e->q_count == e->q_cap) { /* the ring grows, kept in order */
        uint32_t n = e->q_cap ? e->q_cap * 2 : 64;
        Msg **q = (Msg **)malloc(n * sizeof *q);
        if (!q) return -1;
        for (uint32_t i = 0; i < e->q_count; i++) q[i] = e->q[(e->q_head + i) % e->q_cap];
        free(e->q), e->q = q, e->q_head = 0, e->q_cap = n;
    }
    m = (Msg *)malloc(sizeof *m);
    if (!m) return -1;
    m->len = (uint16_t)len;
    memcpy(m->data, msg, (size_t)len);
    e->q[(e->q_head + e->q_count++) % e->q_cap] = m;
    return 0;
}

static void flush(NpUdp *u, UPeer *e)
{
    while (e->q_count && net_link_send(e->link, 1, e->q[e->q_head]->data, e->q[e->q_head]->len, now_ms(u)) == 0)
        free(e->q[e->q_head]), e->q_head = (e->q_head + 1) % e->q_cap, e->q_count--;
}

static void drain(NpUdp *u, int i)
{
    UPeer *e = &u->peer[i];
    uint8_t b[NET_MAX_MSG];
    int rel, n;
    if (e->held_len) {
        if (!u->on_msg(u->ctx, i, e->held, e->held_len, e->held_rel)) return;
        e->held_len = 0;
    }
    while ((n = net_link_recv(e->link, &rel, b, sizeof b)) > 0) {
        SetEvent(u->heard);
        if (!u->on_msg(u->ctx, i, b, n, rel)) {
            memcpy(e->held, b, (size_t)n), e->held_len = n, e->held_rel = rel;
            return;
        }
    }
}

/* a link that changed state: the session hears of it; a host's closed link frees its place */
static void watch(NpUdp *u, int i)
{
    UPeer *e = &u->peer[i];
    NetState st = net_link_state(e->link), was = e->last;
    const NetStats *t = net_link_stats(e->link);
    if (st == was) return;
    say(u, "network: link %d %s -> %s (sent %u, got %u, resent %u, bad %u, round trip %u ms)", i, state_name(was), state_name(st), t->sent,
        t->received, t->retransmits, t->bad, t->rtt_ms);
    if (st == NET_REFUSED)
        say(u, "network: refused: the two copies differ (%s)", net_link_status(e->link) == NET_REFUSED_CONTENT ? "game data or build" : "network version");
    e->last = st;
    SetEvent(u->heard);
    u->on_peer(u->ctx, i, was, st);
    if (u->hosting && (st == NET_CLOSED || st == NET_TIMED_OUT || st == NET_REFUSED)) { /* the place is free for the next caller */
        e->bound = 0, e->last = NET_IDLE;
        queue_clear(e);
        net_link_init(e->link, peer_carrier, e, u->digest, rnd(0));
    }
}

/* the host: a packet from an address no link holds goes to the door; a caller it lets in takes a free place */
static void at_door(NpUdp *u, const struct sockaddr_in *from, const uint8_t *p, int n, uint32_t now)
{
    int i;
    u->door_route.to = *from;
    net_link_on_packet(u->door, p, n, now);
    if (net_link_state(u->door) != NET_ESTABLISHED) return;
    u->turned_away_before += u->door->stats.refused; /* the door's count goes with it */
    for (i = 0; i < PEERS && u->peer[i].bound; i++) {}
    if (i == PEERS) { /* no place at all: the caller is told goodbye */
        net_link_close(u->door);
    } else {
        UPeer *e = &u->peer[i];
        NetLink *l = e->link;
        e->link = u->door, e->link->carrier = peer_carrier, e->link->ctx = e;
        e->addr = *from, e->bound = 1, e->last = NET_LISTENING;
        u->door = l; /* the free place's idle link becomes the door */
    }
    net_link_init(u->door, door_carrier, &u->door_route, u->digest, rnd(0));
    if (u->drop_ms) u->door->timeout_ms = u->drop_ms;
    net_link_listen(u->door, now);
    if (i < PEERS) watch(u, i);
}

static DWORD WINAPI worker(void *arg)
{
    NpUdp *u = (NpUdp *)arg;
    uint8_t p[NET_MAX_PACKET + 64];
    while (!u->stop) {
        fd_set r;
        struct timeval tv = {0, 2000};
        uint32_t now;
        FD_ZERO(&r);
        FD_SET(u->s, &r);
        select(0, &r, NULL, NULL, &tv);
        lock(u);
        now = now_ms(u);
        for (;;) {
            struct sockaddr_in from;
            int fl = sizeof from, n = recvfrom(u->s, (char *)p, sizeof p, 0, (struct sockaddr *)&from, &fl), i;
            if (n == SOCKET_ERROR) {
                if (WSAGetLastError() == WSAECONNRESET) continue; /* Windows reports a port that said no as an error here */
                break;
            }
            for (i = 0; i < PEERS && !(u->peer[i].bound && same(&u->peer[i].addr, &from)); i++) {}
            if (i < PEERS) net_link_on_packet(u->peer[i].link, p, n, now);
            else if (u->hosting) at_door(u, &from, p, n, now);
        }
        for (int i = 0; i < PEERS; i++) {
            UPeer *e = &u->peer[i];
            if (!e->link) continue;
            net_link_tick(e->link, now);
        }
        test_tick(u, now, 0);
        for (int i = 0; i < PEERS; i++) {
            UPeer *e = &u->peer[i];
            if (!e->link) continue;
            if (net_link_state(e->link) == NET_ESTABLISHED) flush(u, e), drain(u, i);
            watch(u, i);
        }
        unlock(u);
    }
    return 0;
}

static int resolve(NpUdp *u, const char *addr, int port, struct sockaddr_in *out)
{
    char host[256], ps[16];
    const char *colon = strrchr(addr, ':');
    struct addrinfo hints, *res = NULL;
    if (colon) snprintf(host, sizeof host, "%.*s", (int)(colon - addr), addr), snprintf(ps, sizeof ps, "%s", colon + 1);
    else snprintf(host, sizeof host, "%s", addr), snprintf(ps, sizeof ps, "%d", port);
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_DGRAM;
    if (getaddrinfo(host, ps, &hints, &res) || !res) {
        say(u, "network: can't find the host '%s'", host);
        return -1;
    }
    memcpy(out, res->ai_addr, sizeof *out);
    freeaddrinfo(res);
    return 0;
}

static void reconnect(void *self)
{
    NpUdp *u = (NpUdp *)self;
    UPeer *e = &u->peer[0];
    if (!u->joining) return;
    queue_clear(e);
    net_link_init(e->link, peer_carrier, e, u->digest, rnd(0));
    if (u->drop_ms) e->link->timeout_ms = u->drop_ms;
    net_link_connect(e->link, now_ms(u));
    e->last = NET_CONNECTING;
}

static NetState state(void *self, int peer)
{
    NpUdp *u = (NpUdp *)self;
    return peer >= 0 && peer < PEERS && u->peer[peer].link ? net_link_state(u->peer[peer].link) : NET_IDLE;
}
static const NetStats *stats(void *self, int peer)
{
    static const NetStats none = {0};
    NpUdp *u = (NpUdp *)self;
    return peer >= 0 && peer < PEERS && u->peer[peer].link ? net_link_stats(u->peer[peer].link) : &none;
}
static void close_peer(void *self, int peer)
{
    NpUdp *u = (NpUdp *)self;
    if (peer >= 0 && peer < PEERS && u->peer[peer].link) net_link_close(u->peer[peer].link);
}
static void wait_(void *self, uint32_t ms)
{
    NpUdp *u = (NpUdp *)self;
    if (u->heard) WaitForSingleObject(u->heard, ms);
    else Sleep(ms);
}
static uint32_t turned_away(void *self)
{
    NpUdp *u = (NpUdp *)self;
    return u->turned_away_before + (u->door ? u->door->stats.refused : 0);
}
static uint32_t lost(void *self) { return ((NpUdp *)self)->lost; }

static void finish(void *self, uint32_t ms)
{
    NpUdp *u = (NpUdp *)self;
    uint32_t t0 = now_ms(u);
    for (;;) {
        int busy = 0, any = 0;
        lock(u);
        for (int i = 0; i < PEERS; i++) {
            UPeer *e = &u->peer[i];
            if (!e->link || net_link_state(e->link) != NET_ESTABLISHED) continue;
            any = 1;
            busy |= e->q_count != 0;
            for (int k = 0; k < NET_WINDOW && !busy; k++) busy = e->link->out[k].used;
        }
        if (!busy || now_ms(u) - t0 >= ms) {
            u->hosting = 0;
            if (any) say(u, "network: closing the links%s", busy ? " (some messages were not acknowledged)" : "");
            for (int i = 0; i < PEERS; i++)
                if (u->peer[i].link && net_link_state(u->peer[i].link) == NET_ESTABLISHED) net_link_close(u->peer[i].link);
            test_tick(u, 0, 1); /* the test network's held packets, the goodbyes too, go now */
            unlock(u);
            return;
        }
        unlock(u);
        Sleep(2);
    }
}

static void stop_(void *self)
{
    NpUdp *u = (NpUdp *)self;
    InterlockedExchange(&u->stop, 1);
    if (u->thread) WaitForSingleObject(u->thread, 5000), CloseHandle(u->thread);
    if (u->s != INVALID_SOCKET) closesocket(u->s);
    if (u->wsa) WSACleanup();
    for (int i = 0; i < PEERS; i++) queue_clear(&u->peer[i]), free(u->peer[i].q), free(u->peer[i].link);
    free(u->door), free(u->test);
    if (u->heard) CloseHandle(u->heard);
    free(u);
}

static int open_(NpTransport *t, const char *join, int port, int hosting, const NpConfig *c, const uint8_t digest[NET_DIGEST],
                 NpOnMessage on_msg, NpOnPeer on_peer, void *ctx, void (*log)(void *, const char *), void *log_ctx)
{
    WSADATA w;
    struct sockaddr_in a;
    u_long nb = 1;
    NpUdp *u = (NpUdp *)calloc(1, sizeof *u);
    if (!u) return -1;
    InitializeSRWLock(&u->lock);
    QueryPerformanceFrequency(&u->freq);
    u->s = INVALID_SOCKET, u->log = log, u->log_ctx = log_ctx, u->on_msg = on_msg, u->on_peer = on_peer, u->ctx = ctx;
    memcpy(u->digest, digest, NET_DIGEST);
    if (c) {
        u->drop_ms = c->drop_ms, u->loss = c->test_loss, u->lag = c->test_lag, u->jitter = c->test_jitter;
        if (u->loss || u->lag || u->jitter) u->test = (Held *)calloc(TEST_HELD, sizeof *u->test);
    }
    u->heard = CreateEventA(NULL, FALSE, FALSE, NULL);
    if (!u->heard || WSAStartup(MAKEWORD(2, 2), &w)) {
        say(u, "network: Winsock did not start");
        stop_(u);
        return -1;
    }
    u->wsa = 1;
    if (join && resolve(u, join, port, &u->join_addr)) { stop_(u); return -1; }
    u->joining = join != NULL, u->hosting = hosting;
    u->s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = INADDR_ANY;
    a.sin_port = htons(join ? 0 : (u_short)port);
    if (u->s == INVALID_SOCKET || bind(u->s, (struct sockaddr *)&a, sizeof a)) {
        say(u, "network: can't open UDP port %d (in use?)", join ? 0 : port);
        stop_(u);
        return -1;
    }
    ioctlsocket(u->s, FIONBIO, &nb);
    for (int i = 0; i < PEERS; i++) {
        UPeer *e = &u->peer[i];
        e->u = u, e->last = NET_IDLE;
        if (i == 0 || hosting) e->link = new_link(u, peer_carrier, e);
    }
    if (join) {
        UPeer *e = &u->peer[0];
        e->addr = u->join_addr, e->bound = 1;
        net_link_connect(e->link, now_ms(u));
        e->last = NET_CONNECTING;
    } else {
        u->door_route.u = u;
        u->door = new_link(u, door_carrier, &u->door_route);
        net_link_listen(u->door, now_ms(u));
    }
    t->self = u, t->lock = lock, t->unlock = unlock, t->send = send_, t->close_peer = close_peer, t->reconnect = reconnect;
    t->state = state, t->stats = stats, t->wait = wait_, t->finish = finish, t->stop = stop_, t->turned_away = turned_away, t->lost = lost;
    u->thread = CreateThread(NULL, 0, worker, u, 0, NULL);
    say(u, "network: %s, UDP port %d", join ? "joining" : "hosting", join ? 0 : port);
    if (u->test) say(u, "network: TEST NETWORK: %d%% of packets lost, %d ms late, up to %d ms more", u->loss, u->lag, u->jitter);
    return 0;
}

int np_udp_transport(NpTransport *t, const NpConfig *c, const uint8_t digest[NET_DIGEST], NpOnMessage on_msg, NpOnPeer on_peer,
                     void *ctx, void (*log)(void *, const char *), void *log_ctx)
{
    return open_(t, c->join, c->port, c->join == NULL, c, digest, on_msg, on_peer, ctx, log, log_ctx);
}

static int knock_msg(void *ctx, int peer, const uint8_t *msg, int len, int reliable) { (void)ctx, (void)peer, (void)msg, (void)len, (void)reliable; return 1; }
static void knock_peer(void *ctx, int peer, NetState from, NetState to) { (void)ctx, (void)peer, (void)from, (void)to; }

int np_knock(NpTransport *t, const char *join, int port, const uint8_t game_digest[NET_DIGEST], void (*log)(void *, const char *), void *log_ctx)
{
    uint8_t dg[NET_DIGEST];
    np_digest(game_digest, dg);
    return open_(t, join, port, 0, NULL, dg, knock_msg, knock_peer, NULL, log, log_ctx);
}

/* The address of the interface the default route leaves by: a UDP socket "connected" to a public address (nothing is
 * sent) is bound to it. */
int np_udp_address(char *out, int cap)
{
    WSADATA w;
    struct sockaddr_in to = {0}, me = {0};
    int len = sizeof me, ok = 0;
    SOCKET s;
    if (WSAStartup(MAKEWORD(2, 2), &w)) return 0;
    s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    to.sin_family = AF_INET, to.sin_port = htons(53);
    inet_pton(AF_INET, "8.8.8.8", &to.sin_addr);
    if (s != INVALID_SOCKET && !connect(s, (struct sockaddr *)&to, sizeof to) && !getsockname(s, (struct sockaddr *)&me, &len))
        ok = inet_ntop(AF_INET, &me.sin_addr, out, (size_t)cap) != NULL && me.sin_addr.s_addr != 0;
    if (s != INVALID_SOCKET) closesocket(s);
    WSACleanup();
    return ok;
}
