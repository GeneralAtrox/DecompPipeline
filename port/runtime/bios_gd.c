/* The boot ROM's GD-ROM drive calls (the vector word at RAM + bc, bios_dc.c), over the user's disc image.
 *
 * The console's way (Shinobi's gdc_lib: r6 0 names a gdGdc call by r7, r6 -1 a gdBtGdc call): 0 ReqCmd(cmd, param)
 * queues a drive command and returns its request id; 1 GetCmdStat(id, stat[4]) says how it went (0 no such request,
 * 1 busy, 2 done, 3 streaming, -1 failed; stat[2] the bytes moved); 2 ExecServer runs the drive's server; 3
 * InitSystem; 4 GetDrvStat(stat[2]) the drive's state and the disc's type; 5 G1DmaEnd(func, obj) sets the call made
 * when a DMA transfer ends; 6 ReqDmaTrans(id, {buffer, bytes}) and 7 CheckDmaTrans(id, &bytes left) move a
 * stream's data; 8 ReadAbort(id); 9 Reset; 10 ChangeDataType(param) sets the sector form. Commands: 16 PIO read and
 * 17 DMA read {frame address, sectors, buffer}, 18 and 19 TOC {session or area, buffer}, 28 DMA stream and 37 PIO
 * stream {frame address, sectors}, 34 sub-channel {format, bytes, buffer}, 40 GETVER {buffer} the drive's version text;
 * the rest move no data. CD audio (cdda.c, as FlycastRedux's GD-ROM HLE drives its CDDA): 20 PLAY {first track, last
 * track, repeat}, 21 PLAY2 {start frame address, end frame address (not played), repeat}, 22 PAUSE, 23 RELEASE (a
 * paused play goes on), 24 INIT and 33 STOP end it, and a read (16, 17) ends it too, as the drive's head moves to the
 * data.
 *
 * The port's way: a command is done when ReqCmd returns (the image is read at once: host_disc_read, frame address
 * - 150 = sector), and GetCmdStat reports it done once, then forgets it. ReqCmd returns 0 until the current request
 * is collected or aborted. A stream is read as the game asks for its
 * pieces. A DMA end call set by G1DmaEnd is made at the game's next ExecServer or GetCmdStat after a DMA read (the
 * console makes it from an interrupt after the read, never inside ReqCmd). Sectors are the 2048-byte data form;
 * another form set by ChangeDataType is logged, and reads stay 2048-byte. The sub-channel's audio status byte is
 * cdda.c's: 0x11 playing, 0x12 paused, 0x13 ended, 0x15 none; GetDrvStat says 3 (playing) while it plays. */
#include <stdlib.h>
#include <string.h>
#include "platform.h"
#include "bios_dc.h"
#include "aica.h"

#define GD_VEC (0x8c000000u + 0xbcu) /* the vector word: bios_first's key for this service's log lines */
#define SECTOR 2048u
#define FAD0 150u
#define REQS 16u

#define ST_NONE 0u
#define ST_BUSY 1u
#define ST_DONE 2u
#define ST_STREAM 3u
#define ST_FAILED 0xffffffffu

u32 tc_call(u32 target, const PortTcArgs *args);

typedef struct {
    u32 id, state, bytes; /* state: ST_DONE, ST_STREAM or ST_FAILED; bytes moved so far */
    u32 lba, pos, left;   /* a stream: its first sector, the next byte, the bytes still to move */
} Req;

static Req g_req[REQS];
static u32 g_next_id = 1, g_dma_fn, g_dma_obj, g_dma_due;
static int g_server_depth;

void port_gdfs_server_scope(int delta) { g_server_depth += delta; }

#ifdef PORT_GUEST_GDFS_SERVER
/* The BIOS has moved the data, but translated GDFS still needs to collect the status into its own handles. */
void bios_gd_vblank(void)
{
    static int servicing, logged;
    if (servicing || g_server_depth) return;
    for (u32 i = 0; i < REQS; i++) {
        if (!g_req[i].id) continue;
        if (!logged) {
            logged = 1;
            port_log("bios: vblank services translated GDFS at %08x (GD-ROM request %u)\n",
                     PORT_GUEST_GDFS_SERVER, g_req[i].id);
        }
        servicing = 1;
        port_tx_interrupt_call(PORT_GUEST_GDFS_SERVER);
        servicing = 0;
        return;
    }
}
#endif

static u32 rd(u32 addr, u32 i)
{
    u8 *p = bios_ram(addr + 4u * i, 4);
    u32 v = 0;
    if (p) memcpy(&v, p, 4);
    return v;
}

static void wr(u32 addr, u32 i, u32 v)
{
    u8 *p = bios_ram(addr + 4u * i, 4);
    if (p) memcpy(p, &v, 4);
}

static Req *find(u32 id)
{
    for (u32 i = 0; i < REQS; i++)
        if (g_req[i].id && g_req[i].id == id) return &g_req[i];
    return NULL;
}

static Req *take(void)
{
    Req *r = &g_req[0];
    for (u32 i = 0; i < REQS; i++)
        if (!g_req[i].id) {
            r = &g_req[i];
            break;
        } else if (g_req[i].id < r->id)
            r = &g_req[i]; /* all in use: the oldest goes */
    memset(r, 0, sizeof *r);
    r->id = g_next_id++;
    if (!g_next_id) g_next_id = 1;
    return r;
}

/* A read's destination: guest RAM, or the sound RAM (area 0 at 0x00800000, any mirror), which games fill straight
 * from the disc (Hydro Thunder's sound banks); FlycastRedux's HLE writes any mapped address. NULL elsewhere. */
static u8 *dst_bytes(u32 dst, u32 n)
{
    u32 off = (dst & 0x1fffffffu) - 0x00800000u;
    u8 *p = bios_ram(dst, n);
    if (p || !n || off >= AICA_RAM_SIZE || n > AICA_RAM_SIZE - off || (p = aica_ram()) == NULL) return p;
    return p + off;
}

/* n bytes from byte pos of the run starting at sector lba into guest RAM at dst: whole sectors straight in, a part
 * sector through a buffer. 0 on a read error or a buffer outside RAM and sound RAM. */
static int disc_bytes(u32 lba, u32 pos, u32 dst, u32 n)
{
    static u8 sec[SECTOR];
    u8 *out = dst_bytes(dst, n);
    if (!out && n) return 0;
    while (n) {
        u32 s = lba + pos / SECTOR, in = pos % SECTOR, take_n = SECTOR - in;
        if (!in && n >= SECTOR) {
            u32 whole = n / SECTOR;
            if (!host_disc_read(s, whole, out)) return 0;
            out += whole * SECTOR, pos += whole * SECTOR, n -= whole * SECTOR;
            continue;
        }
        if (take_n > n) take_n = n;
        if (!host_disc_read(s, 1, sec)) return 0;
        memcpy(out, sec + in, take_n);
        out += take_n, pos += take_n, n -= take_n;
    }
    return 1;
}

static u32 lba_of(u32 fad) { return fad >= FAD0 ? fad - FAD0 : 0; }

static void command(Req *r, u32 cmd, u32 p)
{
    u32 toc[102], n;
    r->state = ST_DONE;
    switch (cmd) {
    case 16: /* PIO read */
    case 17: /* DMA read */
        n = rd(p, 1) * SECTOR;
        if (!disc_bytes(lba_of(rd(p, 0)), 0, rd(p, 2), n)) r->state = ST_FAILED;
        else r->bytes = n;
        if (cmd == 17 && g_dma_fn) g_dma_due = 1;
        host_cd_stop();
        break;
    case 18: /* TOC of a session */
    case 19: /* TOC of an area */
        if (!host_disc_toc(toc)) {
            r->state = ST_FAILED;
            break;
        }
        for (u32 i = 0; i < 102u; i++) wr(rd(p, 1), i, toc[i]);
        r->bytes = sizeof toc;
        break;
    case 28: /* DMA stream */
    case 37: /* PIO stream */
        r->lba = lba_of(rd(p, 0));
        r->left = rd(p, 1) * SECTOR;
        r->state = r->left ? ST_STREAM : ST_DONE;
        break;
    case 20: /* PLAY: tracks */
        if (!host_cd_play(rd(p, 0), rd(p, 1), rd(p, 2))) r->state = ST_FAILED;
        break;
    case 21: /* PLAY2: frame addresses */
        n = (rd(p, 1) & 0xffffffu) - (rd(p, 0) & 0xffffffu);
        if (n > 0x7fffffffu || !host_cd_play_sectors(lba_of(rd(p, 0) & 0xffffffu), n, rd(p, 2))) r->state = ST_FAILED;
        break;
    case 22: /* PAUSE */
        if (host_cd_playing()) host_cd_pause(1);
        break;
    case 23: host_cd_pause(0); break; /* RELEASE */
    case 24: /* INIT */
    case 33: host_cd_stop(); break; /* STOP */
    case 34: /* sub-channel: the audio status (byte 1) */
        n = rd(p, 1);
        if (n && bios_ram(rd(p, 2), n)) {
            memset(bios_ram(rd(p, 2), n), 0, n);
            if (n > 1u) bios_ram(rd(p, 2), n)[1] = (u8)host_cd_status();
        }
        r->bytes = n;
        break;
    case 40: /* GETVER: the drive firmware's version text, then the byte 2 the drive sends after it (28 bytes) */
    {
        static const char ver[] = "GDC Version 1.10 1999-03-31\x02";
        u8 *out = bios_ram(rd(p, 0), sizeof ver - 1u);
        if (!out) {
            r->state = ST_FAILED;
            break;
        }
        memcpy(out, ver, sizeof ver - 1u);
        r->bytes = sizeof ver - 1u;
        break;
    }
    default:
        if (bios_first(GD_VEC, 0x10000u | cmd)) port_log("bios: GD-ROM command %u done with no data moved\n", cmd);
        break;
    }
}

/* the DMA end call the game set, once a DMA read has ended (see the file's comment) */
static void dma_end(void)
{
    PortTcArgs args;
    if (!g_dma_due || !g_dma_fn) return;
    g_dma_due = 0;
    memset(&args, 0, sizeof args);
    args.r[0] = g_dma_obj;
    tc_call(g_dma_fn, &args);
}

static u32 cmd_stat(u32 id, u32 st)
{
    Req *r = find(id);
    u32 state;
    dma_end();
    for (u32 i = 0; i < 4u; i++) wr(st, i, 0);
    if (!r) return ST_NONE;
    wr(st, 2, r->bytes);
    state = r->state;
    if (state == ST_FAILED) wr(st, 0, 2u); /* not ready */
    if (state != ST_STREAM) r->id = 0;
    return state;
}

static u32 dma_trans(u32 id, u32 p)
{
    Req *r = find(id);
    u32 n = rd(p, 1);
    if (!r || r->state != ST_STREAM) return (u32)-1;
    if (n > r->left) n = r->left;
    if (!disc_bytes(r->lba, r->pos, rd(p, 0), n)) return (u32)-1;
    r->pos += n, r->left -= n, r->bytes += n;
    if (!r->left) r->state = ST_DONE;
    if (g_dma_fn) g_dma_due = 1;
    return 0;
}

static u32 bios_gd_call(const PortTcArgs *a);

/* DP_GD_TRACE=N: the first N drive calls and what each returned, in port.log (diagnosis only; off by default). */
u32 bios_gd(const PortTcArgs *a)
{
    static int left = -1, every;
    static u32 n;
    u32 v = bios_gd_call(a);
    if (left < 0) {
        const char *e = getenv("DP_GD_TRACE");
        left = e ? atoi(e) : 0;
        every = left;
    }
    n++;
    if (left > 0 || (every && n % 20000u == 0u)) {
        left -= left > 0;
        port_log("gd: #%u r4..r7 %08x %08x %08x %08x -> %08x (param %08x %08x %08x)\n", n, a->r[0], a->r[1], a->r[2],
                 a->r[3], v, a->r[3] ? 0u : rd(a->r[1], 0), a->r[3] ? 0u : rd(a->r[1], 1), a->r[3] ? 0u : rd(a->r[1], 2));
    }
    return v;
}

static u32 bios_gd_call(const PortTcArgs *a)
{
    u32 r4 = a->r[0], r5 = a->r[1];
    Req *r;
    if (a->r[2]) return 0; /* r6 -1: the gdBtGdc calls (initialise the entry again, add a descriptor): nothing to do */
    switch (a->r[3]) {
    case 0:
        /* A completed request still owns the drive until the caller collects its status. */
        for (u32 i = 0; i < REQS; i++)
            if (g_req[i].id) return 0;
        r = take();
        command(r, r4, r5);
        return r->id;
    case 1: return cmd_stat(r4, r5);
    case 2: dma_end(); return 0;
    case 4:
        wr(r4, 0, host_cd_playing() ? 3u : 1u); /* playing CD audio, else paused: a disc is in and idle */
        wr(r4, 1, 0x80u); /* a GD-ROM */
        return 0;
    case 5:
        g_dma_fn = r4, g_dma_obj = r5;
        return 0;
    case 6: return dma_trans(r4, r5);
    case 7:
        r = find(r4);
        wr(r5, 0, r ? r->left : 0);
        return 0;
    case 8:
        if ((r = find(r4)) != NULL) r->id = 0;
        return 0;
    case 9: memset(g_req, 0, sizeof g_req); return 0;
    case 10:
        if (rd(r5, 3) != SECTOR && bios_first(GD_VEC, 0x20000u | rd(r5, 3)))
            port_log("bios: GD-ROM sector form %u asked for; reads stay 2048-byte\n", rd(r5, 3));
        return 0;
    default: return 0; /* 3 InitSystem and anything newer: nothing to do */
    }
}
