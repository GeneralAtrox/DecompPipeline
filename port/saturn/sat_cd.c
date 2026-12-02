/* The CD block: HIRQ and the four command registers at 0x05890000, the data port at 0x05818000. A command written to
 * CR1..CR4 (CR4 last) runs at once and leaves its response in CR1..CR4 with HIRQ.CMOK; with no command's response
 * waiting, the registers carry the periodic status. The disc is read as the game plays it: sectors flow from the
 * drive through the selectors (sat_cdbuf.c) at a fixed rate per frame, and the ISO 9660 file commands answer from the
 * cue sheet's data track (sat_disc.c).
 *
 * Fast loads (Display > Fast disc loads; sat_main.c decides). At the drive's 2x a game's loads take seconds of black
 * screen; with fast loads a data play fills the buffer as fast as the game empties it, unless its first sector starts
 * a Sega FILM movie, whose frames are paced on the drive's rate.
 * The instant drive (a game's option "fast-loading-screens", Dragon Force's; at start, and a menu change at the next pad
 * read, both recorded). Dragon Force's loader moves one sector, then waits for the drive's periodic report, which this
 * drive gives once a frame: 256 sectors took 256 blanks (4.3 s). While a quick data play
 * is going or its sectors are still in the buffer, the instant drive fills the buffer as each command comes, gives the
 * periodic report again as soon as a command's answer has been read, and does not end the frame on a status ask. A
 * read of HOLD_SECTORS or more is paced only on a loading screen: a picture that is not black and holds still for two
 * blanks (sat_video_picture). The game takes the read's sectors at most a share a blank, counted in what the drive puts
 * in the buffer and in the status asks it answers at once (Dragon Force's loader moves a sector an ask), so the read
 * ends PACE_BLANKS blanks after the screen began and its picture animates as the original's does, only sooner (Dragon
 * Force's dots, one every 100 sectors). Until a read shows what it is on (DECIDE_BLANKS), it goes at that pace too:
 * Dragon Force's DF.BIN starts on black and puts NOW LOADING up two blanks later, so a screen seen then began with the
 * read. A read on a picture that moves (a battle's or a map's, the game streaming while it plays) or that stays black
 * comes at once from then on. One loading screen at most every SCREEN_GAP blanks, so the battle's own reads after
 * NOW LOADING are never a second one (they were, 2026-11-22: 2.8 s against 2.5 s off). When the screen's reads are
 * done, sat_sys_hold keeps it up until a second after it began, on the real clock when blanks ran fast. Paced by
 * blanks, so a replay repeats it. Off, the drive is the one every check and older recording has.
 * Nearest existing: none for the Saturn; the Dreamcast kit's GD-ROM command set (port/dc) is a different device. */
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include "sat_cd.h"
#include "sat_sys.h"
#include "console.h"
#include "session.h"

enum { ST_PAUSE = 1, ST_PLAY = 3, ST_NODISC = 7, ST_ERROR = 9, ST_PERIODIC = 0x20, FRAME_SECTORS = 24 };

static u32 g_hirq = 0x07c1u, g_mask; /* as the BIOS leaves it: no disc-change flag */
static u16 g_cr[4];
static int g_unread, g_playing, g_repeat, g_quick;
u32 sat_cd_data_rate = 150; /* sectors a second a data play delivers: a 2x drive turns 150 (--cdrate N). The movies pace their frames on it; 1200 made them play in bursts */
u32 sat_cd_log_left; /* --cd-log N: the next N register events in port.log (commands, replies, HIRQ changes) */
u32 sat_cd_log_from, sat_cd_log_held; /* --cd-log N@VB: those N start at vertical blank VB (a late fault in a long replay) */
int sat_cd_fast_loads = -1; /* 1: a load fills the buffer at once; 0: the drive's rate; -1: not set (sat_main.c decides) */
static u32 g_state = ST_PAUSE, g_pos = 150, g_play_start, g_play_end, g_actual, g_acc;
static SatFile g_dir[SAT_MAX_FILES];
static int instant_now(void);
static void instant_feed(void);
static int g_instant = -1, g_instant_at = -2; /* the instant drive: 1 on, 0 off, -1 not read yet; the option's index */
static u32 g_play_vb;       /* the blank a play began */
static long long g_play_t0; /* and the computer's clock then (sat_sys_qpc) */
enum { HOLD_SECTORS = 64, HOLD_MS = 1000 }; /* a read this big is a loading screen's: its picture stays up a second */
enum { PACE_BLANKS = 60, SCREEN_GAP = 600, DECIDE_BLANKS = 6 }; /* a loading screen's reads end PACE_BLANKS after it began */
static int g_big;      /* a quick read of HOLD_SECTORS or more on the instant drive, its sectors still coming or in the buffer */
static int g_paced;    /* it is a loading screen's */
static int g_slow;     /* this blank it goes a share at a time (a loading screen's, or one not yet seen to be) */
int sat_cd_instant(void) /* read each time: a menu change (game_options.c PORT_OPTION_AT_ONCE) comes at a pad read */
{
    int on;
    if (g_instant_at == -2) g_instant_at = port_option_find("fast-loading-screens");
    on = g_instant_at >= 0 && port_option_at(g_instant_at) == 1;
    if (on != g_instant) {
        if (on || g_instant > 0) port_log("cd: the instant drive (fast-loading-screens) %s from vertical blank %u\n", on ? "on" : "off", sat_vblank_count());
        if (!on) g_big = 0, g_paced = 0, g_slow = 0; /* a read it was pacing goes on at the drive's rate */
        g_instant = on;
    }
    return on;
}
static u32 g_pace, g_pace_used, g_asks; /* the share this blank, the sectors put in the buffer and the asks answered at once in it */
static u32 g_screen_vb; static int g_screen; /* the blank the last loading screen began (g_screen: one has) */
static long long g_screen_t0;                 /* and the computer's clock then */
/* sat_cd_frame, each blank with the instant drive on: what the picture is, and a big read's share for this blank */
static void pace_blank(void)
{
    u32 vb = sat_vblank_count(), rest, left, from;
    int pic = sat_video_picture(); /* 2 a loading picture, 0 a moving one, 1 black or not yet known */
    g_pace_used = 0, g_asks = 0, g_slow = 0;
    if (!g_big) return;
    rest = (CD_BLOCKS - cdb_free()) + (g_playing && g_play_end > g_pos ? g_play_end - g_pos : 0u);
    if (!g_paced && !g_playing) { /* over before a loading screen showed: what it left in the buffer is not one's */
        g_big = 0;
        return;
    }
    if (!g_paced && pic == 2 && (!g_screen || vb - g_screen_vb >= SCREEN_GAP)) {
        int with_read = vb - g_play_vb < DECIDE_BLANKS; /* it came up as the read began: the screen began with it */
        g_screen = 1, g_paced = 1;
        g_screen_vb = with_read ? g_play_vb : vb, g_screen_t0 = with_read ? g_play_t0 : sat_sys_qpc();
        port_log("cd: a loading screen from vertical blank %u (seen at %u, instant drive): its reads end by blank %u\n",
                 g_screen_vb, vb, g_screen_vb + PACE_BLANKS);
    }
    if (g_paced && (!rest || vb - g_screen_vb >= PACE_BLANKS)) {
        port_log("cd: the loading screen's reads done at vertical blank %u, %u blanks after it began, %u sectors left\n", vb,
                 vb - g_screen_vb, rest);
        sat_sys_hold(g_screen_t0, HOLD_MS); /* up a second from when it began */
        g_big = 0, g_paced = 0;
        return;
    }
    if (!g_paced && (pic == 0 || vb - g_play_vb >= DECIDE_BLANKS || (g_screen && vb - g_screen_vb < SCREEN_GAP))) { /* not a loading screen's: at once */
        if (!rest) g_big = 0;
        return;
    }
    from = g_paced ? g_screen_vb : g_play_vb;
    left = from + PACE_BLANKS > vb ? from + PACE_BLANKS - vb : 1u;
    g_slow = 1, g_pace = (rest + left - 1u) / left;
}
/* sat_video.c (--vdp1/--vdp2 gpu): a quick data play is going or a big one's sectors are still coming, so the picture's
 * black and still verdicts are wanted this blank, read from the picture itself rather than a blank late */
int sat_cd_reading(void) { return (g_playing && g_quick) || g_big; }
static u32 pace_left(void)
{
    if (!g_big || !g_slow) return CD_BLOCKS;
    return g_pace > g_pace_used ? g_pace - g_pace_used : 0u;
}
static int g_ndir;

static const SatTrack *track_at(u32 fad, u32 *tno)
{
    u32 best = 1;
    for (u32 t = 1; t <= sat_disc_ntracks(); t++)
        if (sat_disc_track(t)->fad <= fad) best = t;
    if (tno) *tno = best;
    return sat_disc_track(best);
}

static void status_regs(void)
{
    u32 tno = 1;
    const SatTrack *t = track_at(g_pos, &tno);
    u32 state = sat_disc_present() ? g_state : ST_NODISC;
    g_cr[0] = (u16)((state | ST_PERIODIC) << 8 | (g_repeat & 15)); /* the 0x20 flag says this is the drive's own report, not a command's answer */
    g_cr[1] = (u16)((t ? t->ctrl : 0x41) << 8 | tno);
    g_cr[2] = (u16)(1u << 8 | ((g_pos >> 16) & 0xff));
    g_cr[3] = (u16)(g_pos & 0xffff);
}

static void reply_state(void)
{
    g_cr[0] = (u16)((sat_disc_present() ? g_state : ST_NODISC) << 8);
    g_cr[1] = g_cr[2] = g_cr[3] = 0;
}

/* a data play the game waits on: anything on the data track but a movie (its first sector starts "FILM") */
static int quick(u32 start)
{
    u8 raw[SAT_SECTOR];
    const SatTrack *t = track_at(start, NULL);
    return sat_cd_fast_loads > 0 && t && (t->ctrl & 0x40) && sat_disc_read(start, raw) && memcmp(raw + 16, "FILM", 4) != 0;
}

static void play(u32 start, u32 at, u32 end, int repeat)
{
    sat_cdda_flush();
    g_quick = quick(start);
    g_play_vb = sat_vblank_count(), g_play_t0 = sat_sys_qpc();
    g_paced = 0, g_slow = 0;
    g_big = g_quick && end - at >= HOLD_SECTORS && sat_cd_instant(); /* a loading screen's if its picture is one (pace_blank) */
    if (g_big && (!g_screen || sat_vblank_count() - g_screen_vb >= SCREEN_GAP)) g_slow = 1, g_pace = (end - at + PACE_BLANKS - 1u) / PACE_BLANKS, g_pace_used = 0, g_asks = 0; /* until it is seen */
    g_play_start = start;
    g_pos = at;
    g_play_end = end;
    g_repeat = repeat;
    g_playing = 1;
    g_state = ST_PLAY;
}

static void stop(void)
{
    sat_cdda_flush();
    g_playing = 0;
    g_state = ST_PAUSE;
}

static void toc(void)
{
    u32 e[102];
    memset(e, 0xff, sizeof e);
    if (sat_disc_ntracks()) {
        for (u32 t = 1; t <= sat_disc_ntracks(); t++) e[t - 1] = (u32)sat_disc_track(t)->ctrl << 24 | sat_disc_track(t)->fad;
        e[99] = (u32)sat_disc_track(1)->ctrl << 24 | 1u << 16;
        e[100] = (u32)sat_disc_track(sat_disc_ntracks())->ctrl << 24 | sat_disc_ntracks() << 16;
        e[101] = (u32)0x01 << 24 | sat_disc_leadout();
    }
    for (int i = 0; i < 102; i++) e[i] = _byteswap_ulong(e[i]);
    xfer_bytes(e, sizeof e);
}

static void read_dir(u32 fid)
{
    SatFile root;
    if (fid == 0xffffffu || fid >= (u32)g_ndir || !(g_dir[fid].attr & 2)) {
        if (sat_disc_root(&root)) return;
        g_ndir = sat_disc_dir(root.dir_lba, root.size, g_dir, SAT_MAX_FILES);
    } else {
        SatFile d = g_dir[fid];
        g_ndir = sat_disc_dir(d.dir_lba, d.size, g_dir, SAT_MAX_FILES);
    }
}

static void put_file(u8 *o, const SatFile *f)
{
    u32 fad = _byteswap_ulong(f->fad), size = _byteswap_ulong(f->size);
    memcpy(o, &fad, 4);
    memcpy(o + 4, &size, 4);
    o[8] = f->gap, o[9] = f->unit, o[10] = f->fn, o[11] = f->attr;
}

/* Play: a start, end or mode of all ones keeps the one in force, so a start of 0xffffff resumes a paused play where it
 * stopped, with the same loop. The end in frame form is a sector count. */
static void cmd_play(u32 c3, u32 c4, u32 pos24)
{
    u32 epos = (c3 & 0xff) << 16 | c4, mode = c3 >> 8, start = g_play_start, at = g_pos, end = g_play_end;
    int fad = pos24 != 0xffffffu && (pos24 & 0x800000u);
    if (fad) {
        start = at = pos24 & 0xfffffu;
    } else if (pos24 != 0xffffffu) {
        u32 t0 = (pos24 >> 8) & 0xff;
        start = at = sat_disc_track(t0 ? t0 : 1) ? sat_disc_track(t0 ? t0 : 1)->fad : 150;
    }
    if (epos != 0xffffffu && (fad || (epos & 0x800000u))) {
        end = start + (epos & 0xfffffu);
    } else if (epos != 0xffffffu) {
        u32 t1 = (epos >> 8) & 0xff;
        end = t1 && t1 < sat_disc_ntracks() ? sat_disc_track(t1 + 1)->fad : sat_disc_leadout();
    }
    port_log("cd: play frames %u..%u from %u mode %02x at vertical blank %u\n", start, end, at, mode, sat_vblank_count());
    play(start, at, end, mode == 0xffu ? g_repeat : (int)(mode & 15u));
}

static u32 cmd_file(u32 cmd, u32 c1, u32 c2, u32 c3, u32 c4)
{
    u32 fid = (c3 & 0xff) << 16 | c4, pos24 = (c1 & 0xff) << 16 | c2;
    CdFilter *f = cdb_filter(c3 >> 8);
    u8 rec[SAT_MAX_FILES * 12];
    reply_state();
    switch (cmd) {
    case 0x70: case 0x71: read_dir(fid); return H_EFLS;
    case 0x72: g_cr[1] = (u16)(g_ndir > 2 ? g_ndir - 2 : 0), g_cr[2] = 0x0100, g_cr[3] = 2; return 0;
    case 0x73:
        if (fid == 0xffffffu) {
            for (int i = 0; i < g_ndir; i++) put_file(rec + 12 * i, &g_dir[i]);
            g_cr[1] = (u16)(g_ndir * 6);
            xfer_bytes(rec, (u32)g_ndir * 12u);
        } else if (fid < (u32)g_ndir) {
            put_file(rec, &g_dir[fid]);
            g_cr[1] = 6;
            xfer_bytes(rec, 12);
        }
        return H_DRDY;
    case 0x74:
        if (fid < (u32)g_ndir && f) {
            u32 first = g_dir[fid].fad + pos24, n = (g_dir[fid].size + 2047u) / 2048u - pos24;
            f->mode = 1, f->fad = first, f->count = n;
            cdb_connect_cd(c3 >> 8);
            play(first, first, first + n, 0);
            reply_state();
        }
        return 0;
    default: stop(); reply_state(); return H_EFLS; /* 0x75 abort file */
    }
}

static u32 cmd_filter(u32 cmd, u32 c1, u32 c2, u32 c3, u32 c4)
{
    CdFilter *f = cdb_filter(c3 >> 8);
    reply_state();
    switch (cmd) {
    case 0x30: cdb_connect_cd(c3 >> 8); break;
    case 0x31: g_cr[2] = (u16)(cdb_cd_selector() << 8); return 0;
    case 0x32: g_cr[2] = (u16)(cdb_last_part() << 8); return 0;
    case 0x40:
        if (f) f->fad = (c1 & 0xff) << 16 | c2, f->count = (c3 & 0xff) << 16 | c4;
        break;
    case 0x41:
        if (f) g_cr[0] |= (u16)(f->fad >> 16 & 0xff), g_cr[1] = (u16)f->fad, g_cr[2] = (u16)(f->count >> 16 & 0xff), g_cr[3] = (u16)f->count;
        return 0;
    case 0x42:
        if (f) f->chan = (u8)c1, f->smmask = (u8)(c2 >> 8), f->cimask = (u8)c2, f->fid = (u8)c3, f->smval = (u8)(c4 >> 8), f->cival = (u8)c4;
        break;
    case 0x44:
        if (f && (c1 & 0x80)) memset(f, 0, offsetof(CdFilter, ctrue));
        else if (f) f->mode = (u8)c1;
        break;
    case 0x45: if (f) g_cr[0] |= f->mode; return 0;
    case 0x46:
        if (f && (c1 & 1)) f->ctrue = (u8)(c2 >> 8);
        if (f && (c1 & 2)) f->cfalse = (u8)c2;
        break;
    case 0x47: if (f) g_cr[1] = (u16)(f->ctrue << 8 | f->cfalse); return 0;
    default: /* 0x48 reset selector */
        if ((c1 & 0xff) == 0) cdb_delete(c3 >> 8, 0, 0xffff);
        else cdb_reset((c1 & 0xfb) != 0);
        break;
    }
    return H_ESEL;
}

static u32 cmd_buffer(u32 cmd, u32 c1, u32 c2, u32 c3, u32 c4)
{
    u32 sel = c3 >> 8;
    reply_state();
    switch (cmd) {
    case 0x50: g_cr[1] = CD_BLOCKS, g_cr[2] = CD_SELECTORS << 8, g_cr[3] = (u16)cdb_free(); return 0;
    case 0x51: g_cr[3] = (u16)cdb_count(sel); return 0;
    case 0x52: g_actual = cdb_actual_size(sel, c2, c4); return H_ESEL;
    case 0x53: g_cr[0] |= (u16)(g_actual >> 17 & 0xff), g_cr[1] = (u16)(g_actual >> 1); return 0;
    case 0x54: {
        u32 fad = 0;
        u8 fn = 0, cn = 0, sm = 0, ci = 0;
        if (cdb_info(sel, c2 & 0xff, &fad, &fn, &cn, &sm, &ci))
            g_cr[0] |= (u16)(fad >> 16 & 0xff), g_cr[1] = (u16)fad, g_cr[2] = (u16)(fn << 8 | cn), g_cr[3] = (u16)(sm << 8 | ci);
        return 0;
    }
    case 0x60:
        cdb_set_lengths((c1 & 0xff) == 0xff ? -1 : (int)(c1 & 0xff), (c2 >> 8) == 0xff ? -1 : (int)(c2 >> 8));
        return H_ESEL;
    case 0x61: case 0x63: xfer_blocks(sel, c2, c4, cmd == 0x63); return H_DRDY;
    default: cdb_delete(sel, c2, c4); return H_EHST; /* 0x62: the host's I/O with the buffer is over */
    }
}

static u32 command(void)
{
    u32 c1 = g_cr[0], c2 = g_cr[1], c3 = g_cr[2], c4 = g_cr[3], cmd = c1 >> 8, pos24 = (c1 & 0xff) << 16 | c2;
    if ((cmd >= 0x30 && cmd <= 0x32) || (cmd >= 0x40 && cmd <= 0x48 && cmd != 0x43)) return cmd_filter(cmd, c1, c2, c3, c4);
    if ((cmd >= 0x50 && cmd <= 0x54) || cmd == 0x60 || (cmd >= 0x61 && cmd <= 0x63)) return cmd_buffer(cmd, c1, c2, c3, c4);
    if (cmd >= 0x70 && cmd <= 0x75) return cmd_file(cmd, c1, c2, c3, c4);
    switch (cmd) {
    case 0x00: status_regs(); g_cr[0] &= (u16)~(ST_PERIODIC << 8); return 0; /* a command's answer: Robo Pit starts its music only on a status of exactly "paused" */
    case 0x01: reply_state(); g_cr[1] = 0x0201, g_cr[3] = 0x0400; return 0;
    case 0x02: reply_state(); g_cr[1] = 0x00cc; toc(); return H_DRDY;
    case 0x03:
        reply_state();
        g_cr[2] = (u16)(1u << 8 | (c1 & 0xff ? 0u : (sat_disc_leadout() >> 16) & 0xff));
        g_cr[3] = (u16)(c1 & 0xff ? 0u : sat_disc_leadout() & 0xffff); /* a session's start is its LBA (0): the game adds the 150 */
        return 0;
    case 0x04:
        if (c1 & 1) stop(), cdb_reset(1);
        reply_state();
        return H_ESEL;
    case 0x06: {
        int active = xfer_active();
        u32 n = xfer_end();
        reply_state();
        g_cr[0] |= active ? (u16)((n >> 17) & 0xff) : 0xff;
        g_cr[1] = active ? (u16)((n >> 1) & 0xffff) : 0xffff;
        g_hirq &= ~(u32)H_DRDY;
        return H_EHST;
    }
    case 0x10: cmd_play(c3, c4, pos24); reply_state(); return 0;
    case 0x11: /* seek: 0xffffff pauses where the play is (a game's pause; play 0xffffff resumes it) */
        if (pos24 != 0xffffffu && (pos24 & 0x800000u)) g_pos = pos24 & 0xfffffu;
        stop(); reply_state(); return 0;
    case 0xe0: reply_state(); return H_EFLS;
    case 0xe1: reply_state(); g_cr[1] = 4; return 0;
    default: {
        static u32 seen[8];
        static int n;
        int known = 0;
        for (int i = 0; i < n; i++) known |= seen[i] == cmd;
        if (!known && n < 8) {
            seen[n++] = cmd;
            port_log("cd: command %02x is not implemented (rejected)\n", cmd);
        }
        g_cr[0] = 0xff00, g_cr[1] = g_cr[2] = g_cr[3] = 0;
        return 0;
    }
    }
}

/* ---- the registers */
/* The NetLink modem's window, 0x25895001 + 4 * n (a 16550 UART), lies inside the CD block's 64 KB. No NetLink is
 * fitted: its reads are open bus and its writes go nowhere. Decoded as CD registers by their low bits, a game's modem
 * probe (Saturn Bomberman's H2HLIBUS writes 0 to the UART's register 2 at 0x25895009) cleared HIRQ, CMOK with it, so the
 * game's CD library failed its first command, its file system did not start and the game took its exit to the CD player. */
static int netlink(u32 p, int write)
{
    static int seen;
    if ((p & 0xf000u) != 0x5000u) return 0;
    if (!seen++) port_log("cd: %s at %08x is the NetLink modem's window: no NetLink is fitted (open bus)\n", write ? "write" : "read", p);
    return 1;
}

static u32 reg_read(u32 p, u32 size)
{
    u32 v = 0;
    if ((p & 0xffffu) == 0x8000u) return xfer_read(size); /* the data transfer register's mirror in the register block */
    if (netlink(p, 0)) return size == 1 ? 0xffu : size == 2 ? 0xffffu : 0xffffffffu;
    switch (p & 0x3cu) {
    case 0x08:
        v = g_hirq;
        if (sat_cd_log_left) {
            static u32 last = 0xffffffffu;
            if (v != last) sat_cd_log_left--, port_log("cd-log: vb %u HIRQ read %04x\n", sat_vblank_count(), v);
            last = v;
        }
        break;
    case 0x0c: v = g_mask; break;
    case 0x18: v = g_cr[0]; break;
    case 0x1c: v = g_cr[1]; break;
    case 0x20: v = g_cr[2]; break;
    case 0x24:
        v = g_cr[3], g_unread = 0;
        if (instant_now()) status_regs(); /* the instant drive: its periodic report again at once, not at the next frame */
        break;
    default:
        if (sat_cd_log_left) sat_cd_log_left--, port_log("cd-log: vb %u read of %08x (size %u): not modelled, 0\n", sat_vblank_count(), p, size);
        break;
    }
    return v;
}

static void reg_write(u32 p, u32 size, u32 value)
{
    u32 o = p & 0x3cu;
    (void)size;
    if (netlink(p, 1)) return;
    if (o == 0x08) {
        if (sat_cd_log_left) sat_cd_log_left--, port_log("cd-log: vb %u HIRQ &= %04x -> %04x\n", sat_vblank_count(), value & 0xffffu, g_hirq & value);
        g_hirq &= value;
    } else if (o == 0x0c) {
        g_mask = value & 0xffff;
    } else if (o >= 0x18 && o <= 0x24) {
        g_cr[(o - 0x18) / 4] = (u16)value;
        if (o == 0x24) {
            u32 asked = g_cr[0] >> 8, in[4] = {g_cr[0], g_cr[1], g_cr[2], g_cr[3]};
            int at_once = instant_now();
            if (at_once && (asked == 0x00u || asked == 0x51u) && g_big && g_slow && g_asks++ >= g_pace)
                at_once = 0; /* a loading screen's read: this blank's share of sectors taken, the rest at the next */
            if (at_once) instant_feed(); /* the instant drive: the buffer as full as it goes before every command */
            g_hirq |= command() | H_CMOK;
            if (sat_cd_log_left)
                sat_cd_log_left--, port_log("cd-log: vb %u command %04x %04x %04x %04x -> %04x %04x %04x %04x HIRQ %04x\n", sat_vblank_count(),
                                            in[0], in[1], in[2], in[3], g_cr[0], g_cr[1], g_cr[2], g_cr[3], g_hirq);
            g_unread = 1;
            if ((asked == 0x00u || asked == 0x51u) && !at_once) sat_idle_ask(); /* the drive delivers once a frame; the instant drive as asked */
        }
    }
}

static u32 dtr_read(u32 p, u32 size)
{
    (void)p;
    return xfer_read(size);
}

static void dtr_write(u32 p, u32 size, u32 value) { (void)p, (void)size, (void)value; }

static u32 deliver(u32 n, int data)
{
    u32 got = 0;
    for (u32 i = 0; i < n && g_playing; i++) {
        u8 raw[SAT_SECTOR];
        if (g_pos >= g_play_end) {
            if (!g_repeat) {
                if (g_quick && g_play_end - g_play_start >= HOLD_SECTORS) {
                    port_log("cd: a quick read of %u sectors ended at vertical blank %u, %u blanks and %.0f ms after it began%s\n",
                             g_play_end - g_play_start, sat_vblank_count(), sat_vblank_count() - g_play_vb,
                             (double)(sat_sys_qpc() - g_play_t0) * 1000.0 / (double)sat_sys_qpf(),
                             g_instant > 0 ? (g_paced ? " (instant drive, a loading screen's)" : " (instant drive)") : "");
                }
                stop();
                g_hirq |= H_PEND;
                break;
            }
            g_pos = g_play_start;
            if (g_repeat != 15) g_repeat--;
        }
        if (data) {
            int stored;
            if (!sat_disc_read(g_pos, raw)) {
                g_state = ST_ERROR;
                g_playing = 0;
                break;
            }
            stored = cdb_store(raw, g_pos);
            if (!stored) {
                g_hirq |= H_BFUL;
                break;
            }
            g_hirq |= H_CSCT;
        } else if (sat_disc_read(g_pos, raw)) {
            sat_cdda_push(raw);
        }
        g_pos++, got++;
    }
    return got;
}

/* the instant drive is answering now: a quick data play is going or its sectors wait in the buffer */
static int instant_now(void) { return g_quick && sat_cd_instant() && (cdb_free() < CD_BLOCKS || (g_playing && pace_left())); }

static void instant_feed(void)
{
    const SatTrack *t = track_at(g_pos, NULL);
    if (g_playing && g_quick && t && (t->ctrl & 0x40)) g_pace_used += deliver(pace_left(), 1); /* cdb_store stops at full; a paced read its blank's share */
}

/* once a frame: the drive delivers sectors, the periodic status refreshes */
static u64 audio_at; /* sat_cd_frame: the CD audio's clock at the last frame */
void sat_cd_frame(void)
{
    int live = !sat_sys_det() && !sat_sys_virtual() && !sat_sys_fast();
    u64 audio_now = live ? sat_clock_ticks(75u) : 0, audio_due = audio_now - audio_at;
    audio_at = audio_now;
    if (sat_cd_instant()) pace_blank();
    if (g_playing) {
        const SatTrack *t = track_at(g_pos, NULL);
        int data = t && (t->ctrl & 0x40);
        u32 n = FRAME_SECTORS;
        if (data && g_quick) {
            n = pace_left(); /* as many as the buffer takes (cdb_store stops at full), a paced read its blank's share */
        } else if (data) {
            g_acc += sat_cd_data_rate;
            n = g_acc / sat_sys_hz();
            g_acc %= sat_sys_hz();
        } else if (live || session_clock_replay(0)) { /* the music keeps its speed when a frame runs late; kept for a replay */
            n = session_clock(0, audio_due < 75u ? (u32)audio_due : 75u, 75u / sat_sys_hz());
        } else {
            g_acc += 75u;
            n = g_acc / sat_sys_hz();
            g_acc %= sat_sys_hz();
        }
        g_pace_used += deliver(n, data);
    }
    if (!g_unread) status_regs();
    g_hirq |= H_SCDQ;
    if (sat_cd_log_from && sat_vblank_count() >= sat_cd_log_from) sat_cd_log_left = sat_cd_log_held, sat_cd_log_from = 0;
}

/* The boot ROM's hand-over when the image starts at a program in a folder (game.json "boot_dir"), not at the disc's
 * first-read file: that file is a loader the tool replaced (Saturn Bomberman's /0 before /BOMSS/0KRNL.BIN). The boot ROM
 * leaves the CD block's file system holding the root and tells the game's file system (SBL's GFS) so at 0x06000ccc
 * (1: the CD block's directory is set), 0x06000ccd (the file ids' offset) and 0x06000cce (the directory to start in, a
 * file id in the CD block's current directory); GFS_Init then starts in that directory. Without the hand-over GFS read
 * the root from the volume descriptor, did not find 0KRNL.BIN's PROGRAM.BIN (it is in /BOMSS) and took its error exit
 * to the CD player. Leaves the parent of the last folder as the CD block's current directory and returns the folder's
 * file id there, 0 for the root itself, -1 when the disc has no such folder. sat_main.c writes the words. */
int sat_cd_boot_dir(const char *path)
{
    int fid = 0;
    read_dir(0xffffffu);
    while (path && *path) {
        size_t len = strcspn(path, "/");
        if (len) {
            int i = 2;
            if (fid) read_dir((u32)fid); /* the folder above becomes the current directory */
            while (i < g_ndir && !((g_dir[i].attr & 2) && strlen(g_dir[i].name) == len && !_strnicmp(g_dir[i].name, path, len))) i++;
            if (i >= g_ndir) {
                port_log("cd: boot folder %s is not on the disc: the game's file system starts at the root\n", path);
                return -1;
            }
            fid = i;
        }
        path += len + (path[len] == '/');
    }
    port_log("cd: the boot ROM's hand-over: the game's file system starts in file id %d of the CD block's directory\n", fid);
    return fid;
}

/* sat_movie.c: the host played a movie itself; the drive is left paused where the original's play of the file left it */
void sat_cd_played(u32 start, u32 at, u32 end) { stop(), g_play_start = start, g_pos = at, g_play_end = end; }

int sat_cd_playing_audio(u32 *fad, u32 *end) /* for the sound path: CD-DA is playing */
{
    const SatTrack *t = track_at(g_pos, NULL);
    if (!g_playing || !t || (t->ctrl & 0x40)) return 0;
    *fad = g_pos, *end = g_play_end;
    return 1;
}

void sat_cd_init(const char *cue)
{
    if (sat_disc_open(cue)) port_log("cd: no disc (%s)\n", cue && *cue ? cue : "no cue given");
    cdb_reset(1);
    status_regs();
    sat_map(0x05890000u, 0x058a0000u, "CD", reg_read, reg_write);
    sat_map(0x05810000u, 0x05820000u, "CDDTR", dtr_read, dtr_write);
}

void sat_cd_state(SatSt *io)
{
    sat_st(io, &g_hirq, 4), sat_st(io, &g_mask, 4), sat_st(io, g_cr, sizeof g_cr), sat_st(io, &g_unread, 4);
    sat_st(io, &g_playing, 4), sat_st(io, &g_repeat, 4), sat_st(io, &g_quick, 4), sat_st(io, &g_state, 4);
    sat_st(io, &g_pos, 4), sat_st(io, &g_play_start, 4), sat_st(io, &g_play_end, 4), sat_st(io, &g_actual, 4);
    sat_st(io, &g_acc, 4), sat_st(io, g_dir, sizeof g_dir), sat_st(io, &g_ndir, 4), sat_st(io, &audio_at, 8);
}
