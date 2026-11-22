/* netplay: Phangrade's one online-play framework (docs/proposals/netplay_framework.md). Game- and console-free: it knows
 * nothing of any game's inputs, state or screens. A console kit (for all its games) or a native game fills in an NpGame,
 * the adapter, and calls np_tick once per game tick; the framework keeps every copy's ticks in step.
 *
 * What it does for a game, by default:
 * - a room: one host and up to players-1 joiners (the game says how many seats it has), a joiner taking the lowest free
 *   seat; two copies whose content digests differ never connect; a full room turns a caller away;
 * - lockstep: each tick's inputs, one opaque record of input_size bytes per player, decided by the host and the same on
 *   every copy; no copy runs a tick before it has that tick's record. Input delay in ticks hides the round trip;
 * - late joining: a joiner gets every tick decided so far and replays from tick 1, then plays from the tick it caught up;
 * - setup: the host's game-changing settings, an opaque blob the game writes, reach each joiner before its first tick;
 * - desync detection: every hash_every ticks each copy hashes its state (the game's hash), the host compares every copy
 *   with its own, and a difference stops every copy;
 * - leaving: a player who leaves (or is lost) empties its seat from the next tick on; the host leaving ends the match;
 * - the transport: UDP by default (np_udp.c over net_link.c: reliable-ordered and unreliable channels), behind
 *   NpTransport, where a relay could go later; a planted bad network (loss, lag, jitter) for tests.
 *
 * What it cannot do for a game: make it deterministic (lockstep needs equal inputs to give equal games), add players the
 * game does not support, or decide the game's own online rules (which screens allow online, what a player sees).
 *
 * Threads: the transport's worker delivers messages to the session with the transport's lock held; np_tick and the
 * other calls take that lock themselves unless they say otherwise.
 *
 * Nearest existing: the Saturn kit's own two-player lockstep (base/net_udp.c with saturn/sat_net.c; net_udp.c is deleted
 * and sat_net.c is now this framework's adapter) and Phantom Crash's src/online (rooms of up to 4, host relay, rollback; C++ with its own input type). This is the
 * one shared home both move onto. */
#ifndef NETPLAY_H
#define NETPLAY_H
#include <stdint.h>
#include "net_link.h"

#define NP_VERSION 1             /* the framework's protocol: folded into the digest, so two versions never connect */
#define NP_MAX_PLAYERS 8
#define NP_MAX_INPUT 64          /* bytes of one player's input for one tick */

typedef struct NpSession NpSession;

/* One tick's inputs, the same on every copy */
typedef struct NpTick {
    uint32_t tick;
    uint32_t present;            /* bit p: player p is in this tick (bit 0, the host, always) */
    uint8_t input[NP_MAX_PLAYERS * NP_MAX_INPUT]; /* player p's record at p * input_size; zeros for a player not in */
} NpTick;

/* What a waiting tick waits for (NpGame.idle) */
typedef enum { NP_WAIT_FIRST, NP_WAIT_PLAYER, NP_WAIT_HOST } NpWaitFor;

typedef enum {
    NP_EV_CONNECTED,             /* host: a player's link is up (slot); it replays the ticks so far (tick) */
    NP_EV_IN,                    /* host: that player plays from tick */
    NP_EV_LEFT,                  /* host: a player is gone from tick (said: 1 it said goodbye, 0 its link was lost) */
    NP_EV_TURNED_AWAY,           /* host: a caller with another version of the game (said 0), or one for a full room (said 1) */
    NP_EV_CAUGHT_UP              /* joiner: it replayed the host's ticks and plays from tick */
} NpEventKind;

typedef struct NpEvent {
    NpEventKind kind;
    int slot, said;
    uint32_t tick;
} NpEvent;

/* The adapter: what a console kit or a native game gives the framework. Everything after input_size may be NULL. */
typedef struct NpGame {
    void *ctx;
    int players;                 /* the game's seats, 2..NP_MAX_PLAYERS: the host is player 0 */
    int input_size;              /* bytes of one player's input for one tick, 1..NP_MAX_INPUT; never read by the framework */
    const char *tick_word;       /* what the log calls a tick ("frame"); NULL: "tick" */
    uint64_t (*hash)(void *ctx, uint32_t tick);  /* the game state at the start of tick, every hash_every ticks */
    void (*idle)(void *ctx, NpWaitFor what, uint32_t waited_ms); /* while a tick waits: the window, a picture; ~2 ms */
    void (*event)(void *ctx, const NpEvent *ev); /* lock held: keep it short */
    void (*log)(void *ctx, const char *line);    /* the framework's lines for the game log */
} NpGame;

/* How a session ended (np_tick NP_STOP, np_join NP_STOP) */
typedef enum {
    NP_END_NONE,
    NP_END_DESYNC,               /* np_desync says where */
    NP_END_HOST_LEFT,            /* joiner: the host said goodbye */
    NP_END_HOST_LOST,            /* joiner: the host's link was lost */
    NP_END_REFUSED,              /* joiner: the host runs another version of the game */
    NP_END_FULL,                 /* joiner: every seat is taken */
    NP_END_NO_HOST               /* joiner: nobody answered */
} NpEnd;

enum { NP_GO = 0, NP_WAIT = 1, NP_STOP = 2 };

/* The carrier between copies. np_udp.c is the default; a relay would be another (docs/proposals/netplay_framework.md).
 * Peers are numbered 0.. by the transport: a joiner has one, the host. Calls marked "lock held" need lock(). */
typedef struct NpTransport {
    void *self;
    void (*lock)(void *self);
    void (*unlock)(void *self);
    int (*send)(void *self, int peer, int reliable, const void *msg, int len); /* lock held: 0 sent or queued */
    void (*close_peer)(void *self, int peer);   /* lock held: let that peer go */
    void (*reconnect)(void *self);              /* lock held, joiner: say hello again */
    NetState (*state)(void *self, int peer);    /* lock held */
    const NetStats *(*stats)(void *self, int peer); /* lock held */
    void (*wait)(void *self, uint32_t ms);      /* lock not held: until something arrives, or ms */
    void (*finish)(void *self, uint32_t ms);    /* lock not held: up to ms for every peer to have what was sent; then closed */
    void (*stop)(void *self);                   /* lock not held: closed and freed */
    uint32_t (*turned_away)(void *self);        /* lock held: callers refused for another version */
    uint32_t (*lost)(void *self);               /* the test network's dropped packets */
} NpTransport;

/* What the transport calls with its lock held: a message (return 0: no room now, offer it again later) and a peer's
 * change of state */
typedef int (*NpOnMessage)(void *ctx, int peer, const uint8_t *msg, int len, int reliable);
typedef void (*NpOnPeer)(void *ctx, int peer, NetState from, NetState to);

typedef struct NpConfig {
    const char *join;            /* NULL: host. "host[:port]": join that host */
    int port;                    /* the host's UDP port (a joiner's default) */
    int delay;                   /* ticks of input delay, 0..30 (the host's; a joiner takes it) */
    int hash_every;              /* ticks between desync checks, 0 none (the host's; a joiner takes it) */
    int wait_first;              /* host: tick 1 waits for a player */
    uint32_t drop_ms;            /* nothing heard for this long and a player is gone (0: NET_TIMEOUT_MS) */
    int test_loss, test_lag, test_jitter; /* a planted bad network (percent, ms, ms): a test aid */
    uint8_t digest[NET_DIGEST];  /* the game's content and build: copies that differ never connect */
    /* The transport: NULL, UDP (np_udp_transport). Fills *t; 0 on success */
    int (*open)(NpTransport *t, const struct NpConfig *c, const uint8_t digest[NET_DIGEST], NpOnMessage on_msg,
                NpOnPeer on_peer, void *ctx, void (*log)(void *, const char *), void *log_ctx);
} NpConfig;

/* A session: hosting on cfg->port, or joining cfg->join. NULL when the network did not start (logged) */
NpSession *np_start(const NpGame *game, const NpConfig *cfg);
int np_is_host(const NpSession *s);
int np_slot(const NpSession *s); /* this copy's seat: 0 the host; a joiner's once np_join said NP_GO */

/* Host: the settings a joiner takes before its first tick (opaque; copied). Until it is set no joiner gets anything */
void np_set_setup(NpSession *s, const void *blob, uint32_t len);
/* Joiner, before its first tick: NP_WAIT (call again; it says hello again while the host is not up), NP_GO (the
 * setup has come: np_setup gives it), NP_STOP (np_end says why). Gives up after give_up_ms */
int np_join(NpSession *s, uint32_t give_up_ms);
const uint8_t *np_setup(const NpSession *s, uint32_t *len);
void np_wait(NpSession *s, uint32_t ms); /* lock not held: until something arrives from another copy, or ms (an idle's wait) */
uint32_t np_host_ticks(const NpSession *s); /* joiner: the ticks the host had decided when it joined (what it replays) */
int np_delay(const NpSession *s);
int np_hash_every(const NpSession *s);

/* One tick: this copy's input for it (input_size bytes; taken delay ticks ahead), then waits (NpGame.idle) until
 * tick's record is decided and fills *out. NP_GO, or NP_STOP (np_end). Ticks are 1, 2, 3... with none skipped */
int np_tick(NpSession *s, uint32_t tick, const void *input, NpTick *out);
NpEnd np_end(const NpSession *s);
const char *np_end_text(NpEnd e);
/* The desync np_tick stopped on: the tick, this copy's hash and the other's (0 if the other copy found it) */
uint32_t np_desync(const NpSession *s, uint64_t *mine, uint64_t *theirs, int *found_by_other);

/* This copy leaves: the others are told (a host leaving ends the match), then the link closes once that is through */
void np_leave(NpSession *s, uint32_t ms);
/* Up to ms for the others to have what was sent, then the links close (the session stays, for np_summary) */
void np_finish(NpSession *s, uint32_t ms);
/* The end of a session: up to ms for the others to have what was sent, then closed and freed */
void np_close(NpSession *s, uint32_t ms);

typedef struct NpSummary {
    uint32_t checks_matched, waits, turned_away, lost;
    double wait_ms, wait_max_ms;
    NetStats link;               /* a joiner's link to the host; the host's, every player's added (rtt: the largest) */
} NpSummary;
void np_summary(NpSession *s, NpSummary *out);
uint64_t np_waited_us(const NpSession *s); /* the time np_tick has spent waiting, all told */
uint32_t np_turned_away(NpSession *s);     /* host: callers turned away so far */
uint32_t np_players_in(NpSession *s);      /* host: the present mask the next tick starts from */

/* The digest a session puts on its links: the game's, with the framework's version folded in */
void np_digest(const uint8_t game[NET_DIGEST], uint8_t out[NET_DIGEST]);

/* The UDP transport (np_udp.c). peers: the most links at once (the host's players - 1; a joiner 1) */
int np_udp_transport(NpTransport *t, const NpConfig *c, const uint8_t digest[NET_DIGEST], NpOnMessage on_msg,
                     NpOnPeer on_peer, void *ctx, void (*log)(void *, const char *), void *log_ctx);
/* A knock: a joiner's link to a host and nothing else (a game's own JOIN screen asks whether a host answers before it
 * starts a match). The transport is filled as by np_udp_transport; peer 0's state says how it went */
int np_knock(NpTransport *t, const char *join, int port, const uint8_t game_digest[NET_DIGEST], void (*log)(void *, const char *), void *log_ctx);
int np_udp_address(char *out, int cap); /* this computer's LAN address (the default route's), 0 if none */
#endif
