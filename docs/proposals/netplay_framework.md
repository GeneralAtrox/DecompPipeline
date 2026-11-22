# Netplay framework: one game-agnostic online-play library for every port

The user's decisions (2026-11-20): one framework, "an agnostic framework that a game can inherit from, and then
implement the bit it might need". It knows no game and no console. A player's input for one tick is an opaque record
whose size and meaning the game (or its console kit) sets. Out of scope for now: an internet relay, NAT traversal and a launcher lobby. The transport must leave room for a relay later.

Order of work: (1) this contract and the library, (2) Robo Pit through the Saturn kit, (3) Deathrow, (4) Phantom Crash
with rollback, (5) the old copies deleted.

## What there was

| Where | What | Players | Model |
|---|---|---|---|
| `port/base/net_udp.c` + `port/saturn/sat_net*.c` | Saturn kit, Robo Pit live | 2 | host decides each frame's pads, lockstep, late join by replay, RAM-hash desync stop |
| Phantom Crash `src/online` (C++17) | own sockets, rooms, discovery | up to 4 | host relay, rollback (8-tick prediction, 120-tick history), SHA-256 check |
| Deathrow (a copy of Phantom Crash's socket/peer/room code) | 41-byte control record | up to 4 | host-relay lockstep, delay 3, loading barrier, FNV state digest |
| `targets/xbox360_ppc/port/runtime/xb_net*.c` | Mega Man 10 | 2 | the game's own messages over `net_link`; deleted (the user, 2026-11-20) |

`port/base/net_link.c` (a reliable-ordered and an unreliable channel, CRC, token, a digest handshake that refuses another
version) and `net_inputs.c` (a repeated in-order input stream) are shared and stay unchanged.

## Why the base is the kit's C link and not Phantom Crash's code

The brief suggested Phantom Crash's online code as the starting point. Its design ideas are taken:

- a room with a game-chosen capacity and the lowest free seat;
- the host relaying inputs;
- a periodic state hash that the host compares;
- rollback behind save, restore and step calls.

Its code is not taken, for these reasons:

- **Language and build.** It is C++17 with exceptions. The port kits and their base are 32-bit C, built by every kit with
  `/W4 /WX`.
- **Input type.** Its input is a game type, `PlayerInput` (36–136 bytes, fields for one game). The framework's input must
  be opaque.
- **Lockstep.** It has no lockstep with late join by replay. Robo Pit, live today, depends on exactly that.
- **Tests.** It has no planted lag or jitter harness to prove it under a bad network.
- **Deathrow.** Its code is a copy of it with a fixed 50 ms resend, which is the duplication this work removes.

Building on `net_link` keeps the protocol pieces Robo Pit already plays on, and the framework adds rooms of N on top.

## Layers

```
 game or console kit  ──  adapter (NpGame): players, input_size, hash, idle, event, log      e.g. port/saturn/sat_net.c
 ─────────────────────────────────────────────────────────────────────────────────────────
 session  port/base/netplay.c   room and seats, host-decided lockstep, setup blob, late join, desync check, leave
 transport (NpTransport)        np_udp.c: one UDP socket, a door for callers, a net_link per peer, test network
 link     port/base/net_link.c, net_inputs.c (unchanged)
```

The framework includes no game or console headers. `port/base/netplay.h` is the whole contract.

## The adapter contract

```c
typedef struct NpGame {
    void *ctx;
    int players;          /* the game's seats, 2..8: the host is player 0 */
    int input_size;       /* bytes of one player's input for one tick, 1..64; never read by the framework */
    const char *tick_word;                                   /* the log's word for a tick ("frame") */
    uint64_t (*hash)(void *ctx, uint32_t tick);              /* the state, every hash_every ticks */
    void (*idle)(void *ctx, NpWaitFor what, uint32_t waited_ms); /* a tick waits: pump the window, draw */
    void (*event)(void *ctx, const NpEvent *ev);             /* connected, in, left, turned away, caught up */
    void (*log)(void *ctx, const char *line);
} NpGame;

NpSession *np_start(const NpGame *game, const NpConfig *cfg);    /* host on cfg->port, or join cfg->join */
void np_set_setup(NpSession *s, const void *blob, uint32_t len); /* host: what a joiner takes before tick 1 */
int  np_join(NpSession *s, uint32_t give_up_ms);                 /* joiner: NP_WAIT, NP_GO (np_setup has it), NP_STOP */
int  np_tick(NpSession *s, uint32_t tick, const void *input, NpTick *out); /* NP_GO with every player's record, or NP_STOP */
void np_leave(NpSession *s, uint32_t ms);                        /* goodbye; a host leaving ends the match */
NpEnd np_end(const NpSession *s);    /* DESYNC, HOST_LEFT, HOST_LOST, REFUSED, FULL, NO_HOST */
void np_summary(NpSession *s, NpSummary *out);
```

`NpTick` carries the tick, a `present` mask (bit p: player p is in), and `players × input_size` bytes. Absent players'
bytes are zero. A game's loop calls `np_tick` once per tick with its own input and runs the tick on what comes back.

### Defaults and what a game overrides

| Concern | Default | A game overrides by |
|---|---|---|
| Seats | the game's `players` | `NpGame.players` (2..8) |
| Input | opaque, `input_size` bytes | its own record layout (Saturn: one pad word; Deathrow: its 41-byte control record) |
| Delay | `NpConfig.delay` ticks (host's; joiners take it) | game.json or its own option |
| Desync check | `hash_every` ticks, host compares every copy | `NpGame.hash`, its own state hash; 0 turns it off |
| Waiting | `np_wait` 2 ms | `NpGame.idle`: pump the window, draw in-between frames, give up after a while |
| Who may join | any copy with the same digest, lowest free seat | the digest it gives (`NpConfig.digest`: content + build) |
| Setup | none | `np_set_setup` blob: settings, a save; the joiner applies it before tick 1 |
| Late join | replay from tick 1, then play from the tick it caught up | — (lockstep needs it; rollback games may snapshot instead) |
| Leaving | a joiner's seat empties next tick; the host leaving ends it | `NpGame.event` to show it; its own screens |
| Transport | UDP (`np_udp.c`) | `NpConfig.open` |

### Lockstep is the baseline; rollback is opt-in

Lockstep works with any deterministic game and needs nothing beyond `input_size`. The host:

1. takes its own input `delay` ticks ahead;
2. waits for each in-play joiner's input for the tick;
3. decides the tick's record;
4. streams the record to every joiner.

No copy runs a tick before it has its record, so every copy is the same at every tick.

Rollback (Phantom Crash, step 4) adds, as optional `NpGame` calls:

```c
    int  (*save)(void *ctx, uint32_t tick, void *buf, uint32_t cap); /* state at the start of tick */
    void (*load)(void *ctx, uint32_t tick, const void *buf, uint32_t len);
    void (*run)(void *ctx, const NpTick *t);                         /* step one tick, no presentation */
    void (*predict)(void *ctx, int player, const uint8_t *last, uint8_t *guess); /* default: repeat last */
```

It also adds a `np_tick` mode that returns a predicted record at once. When a late record differs, the framework calls
`load` then `run` up to the present. A game that leaves these NULL gets lockstep. Phantom Crash's window (8 ticks of
prediction, 120 of history) becomes `NpConfig` values. The `predict` default is Phantom Crash's rule: repeat the last
input with button edges cleared, which the game supplies because only the game knows which bits are edges.

### N players

A room has `players` seats (2..8, `NP_MAX_PLAYERS`) and a joiner takes the lowest free seat:

- A full room answers a caller with `NP_END_FULL` at once.
- A seat a player left is free for the next caller.
- The present mask tells the game who is in at every tick, the same on every copy.

The framework can't add seats a game does not have. The Saturn kit says 2, because Robo Pit's VS fight has two pads.

## Where a relay or lobby plugs in

`NpTransport` is the seam:

- **Messages and state.** Peers are numbers, and messages go out reliable or not. The transport reports each peer's state
  (`NetState`) and calls the session back with the lock held.
- **A relay** is another `open`. It gives the same peer numbering and reaches the other copies through a server. The
  session does not change.
- **A launcher lobby** finds a host and hands `NpConfig.join` an address, or a relay room token in the same string.
- **A game's own JOIN screen** asks whether a host answers with `np_knock` (Robo Pit's JOIN GAME does).

## What the framework cannot do

- **Make a game deterministic.** Lockstep gives every copy equal inputs; equal games need a game whose ticks depend on
  nothing else. The desync check finds where that fails, and the game fixes it.
- **Add players** a game does not support, or invent input for a seat a game has no pad for.
- **Decide a game's online rules**: which modes allow online play, what the screens say, whether a player may leave mid
  fight. Those stay in the game or kit through `event`, `idle` and its own screens.
- **Cross the internet without a relay** (NAT traversal is out of scope).

## Wire and tests

The framework's protocol version is folded into the digest (`np_digest`), so builds of different versions refuse each
other at the handshake.

The session's messages are: welcome, setup pieces and setup end, the record stream (reliable plus a fast repeating
copy), joiner input streams, hashes, ready, desync, leave and full. The goodbye carries no tick. The records and the
goodbye share one ordered reliable channel, so a joiner runs every record sent before the host's goodbye and stops at the
same tick as every other joiner.

The game-free tests are `tests/test_netplay.py` and `tests/netplay_check.c`. A fake deterministic game runs as 2, 3 and 4
copies over real UDP on loopback:

| Scenario | What it proves |
|---|---|
| clean | every copy ends with the same state |
| bad | the same, with 10% loss, 30 ms lag and up to 20 ms jitter on every copy |
| desync3 | a divergence planted at tick 250 stops every copy at the check at tick 260 |
| drop3, leave3 | a player lost or leaving empties a seat while the rest play on in step |
| hostleave3 | every joiner stops at the host's last tick, in step |
| full2 | a third caller for two seats is turned away |
| version2 | another digest is refused |

## Migration

1. **Robo Pit, done on branch `netplay-framework`.**
   - `sat_net.c` is now the Saturn kit's adapter: a pad word as a 2-byte record, work RAM as the hash, in-between frames
     as idle.
   - `sat_net_setup.c` puts the host's settings and save in the setup blob.
   - `sat_online.c` leaves with `np_leave`.
   - Robo Pit's `sat_lobby.c` knocks through `sat_net_knock`.
   - Its online screens, game.json `netplay` keys, exit codes and lobby notes are unchanged.
2. **Deathrow.**
   - Its 41-byte control record becomes `input_size 41` with `players 4`.
   - Its FNV digest becomes `hash`, and its lobby settings and team map become the setup blob.
   - Its loading barrier (`loaded` messages, then `play`, with a 90 s timeout) needs one framework addition, `np_barrier`.
     All in-play copies report a point, the host releases them together, and a timeout ends it.
   - Today a membership change mid match fails the match. That stays the game's rule, through `event`.
   - Its copied socket, peer, room and discovery code is deleted.
3. **Phantom Crash.** The rollback calls above, its `PlayerInput` packed as an opaque record, and its LAN discovery
   (ports 29641/29642). Discovery is the lobby's job and sits outside the session.
4. **Delete the old copies.**
   - `port/base/net_udp.c`: deleted with this landing (the user, 2026-11-20).
   - Deathrow's and Phantom Crash's own online code, once they are moved.
   - Mega Man 10's `xb_net*.c`: deleted (the user, 2026-11-20). Mega Man 10 has no online play until it moves onto
     the framework.
