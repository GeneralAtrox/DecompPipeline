/* The Maple bus at register level, for a game whose peripheral library (Shinobi's pd* and bu* calls and the mpdrv_*
 * driver under them) runs as translated C: the kit's sdk/maple_pad.c and sdk/bu_vmu.c take the library over by name,
 * but they need the game's headers, so a game with none (Dynamite Cop) keeps its own library, which talks to the bus's
 * DMA registers. Bring-up only: emulated hardware, listed in docs/RUNTIME_TARGET.md's emulated-layers table.
 *
 * The registers are plain storage (guest_mem.c). A transfer starts when SB_MDEN (0x005f6c14) is on and the game sets
 * SB_MDST (0x005f6c18), or at each vertical blank when SB_MDTSEL (0x005f6c10) asks for the blank as its trigger. It
 * is done here at once and SB_MDST reads 0 again, which is what the driver polls for (mpdrv_frame_send and
 * mpdrv_frame_recv_pre both answer "busy" while it is set). It is looked at each vertical blank and, once the game has
 * turned SB_MDEN on, before each guest call too (tx_rt.c port_hook_call), so a game that never touches the bus pays
 * nothing. Polling drivers see completion immediately; the DMA end interrupt is delivered at the next kit blank.
 *
 * The transfer list at SB_MDSTAR: per entry a word (bit 31 the last entry, bits 16..17 the connector A..D, bits 8..10
 * the pattern: 0 a frame, others one word with nothing sent), a word with the reply's address, then for a frame its
 * words, the first the frame's header (command, recipient, sender, word count). The reply goes to that address: a
 * header (reply code, the sender's address, the device's address with bits for the sub-devices it holds, word
 * count) and its data, or 0xffffffff where no device is. Words go as they are: SB_MMSEL (0x005f6ce8) is only logged
 * (an emulator swaps each word while it reads 0, the boot ROM's setting there; Dynamite Cop leaves it 0 and sends its
 * frames in plain order, as the first transfer's logged list shows). Device answers are the devices' own, as an emulator gives them (Flycast's, read for
 * the facts only):
 *   - Connector A..D: the standard controller, player 1 always and players 2..4 while base/input.c gives them one.
 *     Its condition is the frame's host_pads_read (a --input script or a replay's recording in a headless run).
 *   - Socket 1 or 2 of a connector with a controller: a memory card (VMU: storage, LCD and clock) where --vmu puts one
 *     (default A1, maple_card_sockets below), as sdk/bu_vmu.c does. Its image is the same file as bu_vmu.c keeps
 *     (<save dir>/vmu_save_<socket>.bin, sdk/vmu_flash.c's layout), so saves move between ports and emulators; a
 *     missing file is a blank formatted card, and a --fixed-clock run without --save-dir keeps none. A write reaches
 *     the file at the next vertical blank. LCD writes go to the host's VMU screen (gfx/gfx_vmu.c).
 *   - Everything else is empty: no vibration pack (sdk/maple_pad.c gives one; here it is not modelled yet). */
#include <string.h>
#include "port.h"
#include "platform.h"
#include "../sdk/vmu_flash.h"

#define REG(off) ((off) / 4u) /* a register's index in guest_hw_regs(), which starts at 0x005f0000 */
#define SB_ISTNRM 0x6900u
#define SB_IML2NRM 0x6920u
#define IRQ_MAPLE_DMA (1u << 12)
#define SB_MDSTAR 0x6c04u
#define SB_MDTSEL 0x6c10u
#define SB_MDEN 0x6c14u
#define SB_MDST 0x6c18u
#define SB_MMSEL 0x6ce8u
#define MAX_ENTRIES 64u      /* a list longer than this is not ended: logged and cut */
#define LOG_FRAMES 8u        /* the first frames a device answers, logged */
#define MAX_WORDS 256u       /* a frame's words, its header's count plus the header */
#define NO_DEVICE 0xffffffffu
#define ADDR_MAIN 0x20u
#define CARD_SOCKETS 8u      /* A1, A2, B1, .. D2: bit c * 2 + s is connector c's socket s + 1 */
#define FN_CONTROLLER 0x01000000u
#define FN_STORAGE 0x02000000u
#define FN_LCD 0x04000000u
#define FN_CLOCK 0x08000000u
#define PAD_BUTTONS 0x06feu   /* B A Start, the d-pad, Y X: the buttons a standard controller has */
#define LCD_W 48u
#define LCD_H 32u
#define LCD_BYTES (LCD_W * LCD_H / 8u)
enum { CMD_DEVICE = 1, CMD_ALL_STATUS = 2, CMD_RESET = 3, CMD_KILL = 4, CMD_CONDITION = 9, CMD_MEDIA_INFO = 10,
       CMD_READ = 11, CMD_WRITE = 12, CMD_LAST_ERROR = 13, CMD_SET_CONDITION = 14 };
enum { RE_STATUS = 5, RE_STATUS_ALL = 6, RE_ACK = 7, RE_DATA = 8, RE_NO_FUNCTION = 0xfe, RE_NO_COMMAND = 0xfd,
       RE_FILE_ERROR = 0xfb };
static const char k_brand[] = "Produced By or Under License From SEGA ENTERPRISES,LTD.";

typedef struct Card {
    int loaded, dirty;
    u8 lcd[LCD_BYTES];
    u8 image[VMFS_SIZE];
} Card;
static Card g_cards[CARD_SOCKETS];
static int g_hooked, g_dma_done;
static HostPad g_pads[HOST_PADS];
static u32 g_connected = 1u; /* bit p: connector p has a controller (the last transfer's sample) */
static u32 g_dmas, g_frames[3], g_cut, g_logged; /* g_frames: to a controller, to a card, to nothing */

/* --vmu: socket names (A1..D2) to a mask of CARD_SOCKETS bits; "off"/"none": no card; default A1. Also sdk/maple_pad.c's and
 * sdk/bu_vmu.c's (platform.h). */
u32 maple_card_sockets(void)
{
    const char *s = host_arg("--vmu");
    u32 mask = 0;
    if (!s) return 1u;
    if (!strcmp(s, "off") || !strcmp(s, "none")) return 0u;
    for (; s[0] && s[1]; s++)
        if (s[0] >= 'A' && s[0] <= 'D' && (s[1] == '1' || s[1] == '2'))
            mask |= 1u << ((u32)(s[0] - 'A') * 2u + (u32)(s[1] - '1'));
    return mask;
}

/* Guest RAM (area 3, any of its four copies) at physical address phys for n bytes; NULL elsewhere. */
static u8 *ram(u32 phys, u32 n)
{
    u32 off = phys & 0x00ffffffu;
    if ((phys >> 26 & 7u) != 3u || off + n > GUEST_RAM_SIZE) return NULL;
    return (u8 *)(uintptr_t)(GUEST_RAM_BASE + off);
}

static u32 swap32(u32 v) { return v >> 24 | (v >> 8 & 0xff00u) | (v << 8 & 0xff0000u) | v << 24; }

static void card_name(char *out, u32 socket)
{
    memcpy(out, "vmu_save_A1.bin", 16);
    out[9] = (char)('A' + socket / 2u);
    out[10] = (char)('1' + socket % 2u);
}

static Card *card(u32 socket)
{
    Card *c = &g_cards[socket];
    char name[16];
    int got;
    if (c->loaded) return c;
    c->loaded = 1;
    card_name(name, socket);
    got = host_save_read(name, c->image, VMFS_SIZE);
    if (got != 1 || !vmfs_formatted(c->image)) {
        vmfs_format(c->image);
        port_log("maple: %c%u: a blank card%s\n", 'A' + socket / 2u, 1u + socket % 2u,
                 got < 0 ? " (not kept: a --fixed-clock run without --save-dir)" : "");
    } else if (vmfs_fix_root(c->image)) {
        c->dirty = 1;
    }
    port_log("maple: %c%u: memory card, %u of %u blocks free\n", 'A' + socket / 2u, 1u + socket % 2u,
             vmfs_free(c->image), VMFS_USER_BLOCKS);
    return c;
}

/* A reply's data, written little-endian byte by byte as the device sends it */
typedef struct Out {
    u8 *p;
    u32 n;
} Out;
static void w8(Out *o, u32 v) { o->p[o->n++] = (u8)v; }
static void w16(Out *o, u32 v) { w8(o, v), w8(o, v >> 8); }
static void w32(Out *o, u32 v) { w16(o, v), w16(o, v >> 16); }
static void wbytes(Out *o, const u8 *src, u32 n) { memcpy(o->p + o->n, src, n), o->n += n; }
static void wstr(Out *o, const char *s, u32 n) /* blank-padded */
{
    for (u32 i = 0; i < n; i++) w8(o, *s ? (u8)*s++ : (u8)' ');
}

/* The device record a status request returns: functions, their data, area code, direction, names, power. */
static void status(Out *o, u32 fn, const u32 data[3], const char *name, u32 standby, u32 max)
{
    w32(o, fn);
    for (u32 i = 0; i < 3u; i++) w32(o, data[i]);
    w8(o, 0xffu);
    w8(o, 0u);
    wstr(o, name, 30u);
    wstr(o, k_brand, 60u);
    w16(o, standby);
    w16(o, max);
}

static u32 controller(u32 bus, u32 cmd, Out *o)
{
    static const u32 caps[3] = {0xfe060f00u, 0u, 0u}; /* 4 analog axes, X Y A B Start and the d-pad */
    const HostPad *h = &g_pads[bus];
    switch (cmd) {
    case CMD_DEVICE:
    case CMD_ALL_STATUS:
        status(o, FN_CONTROLLER, caps, "Dreamcast Controller", 0x01aeu, 0x01f4u);
        return cmd == CMD_DEVICE ? RE_STATUS : RE_STATUS_ALL;
    case CMD_CONDITION:
        w32(o, FN_CONTROLLER);
        w16(o, (~h->buttons & PAD_BUTTONS) | (~PAD_BUTTONS & 0xffffu)); /* held: 0; absent buttons always up */
        w8(o, h->r);
        w8(o, h->l);
        w8(o, (u32)(h->x + 128));
        w8(o, (u32)(h->y + 128));
        w8(o, 0x80u);
        w8(o, 0x80u);
        return RE_DATA;
    case CMD_RESET:
    case CMD_KILL:
        return RE_ACK;
    default:
        return RE_NO_COMMAND;
    }
}

/* The clock's date: the game's clock (recorded, or a replay's). */
static void clock_bytes(Out *o)
{
    HostTime t;
    host_local_time(&t);
    w16(o, t.year);
    w8(o, t.month), w8(o, t.day), w8(o, t.hour), w8(o, t.minute), w8(o, t.second), w8(o, 0u);
}

/* An LCD block reaches the host's screen: dot (x, y) is bit x % 8 of the row's byte 5 - x / 8, 1 dark. */
static void lcd_show(u32 socket, const u8 *block)
{
    u8 dots[LCD_W * LCD_H];
    for (u32 y = 0; y < LCD_H; y++)
        for (u32 x = 0; x < LCD_W; x++) dots[y * LCD_W + x] = (u8)(block[y * 6u + 5u - x / 8u] >> (x % 8u) & 1u);
    host_vmu_lcd(socket, dots);
}

/* in: the frame's words after the header (n of them, host order). */
static u32 memory_card(u32 socket, u32 cmd, const u32 *in, u32 n, Out *o)
{
    static const u32 fns[3] = {0x403f7e7eu, 0x00100500u, 0x00410f00u}; /* clock, LCD, storage */
    Card *c = card(socket);
    u32 fn = n ? in[0] : 0u, at = n > 1u ? swap32(in[1]) : 0u; /* at: partition, phase, block (big-endian) */
    u32 block = at & 0xffffu, phase = at >> 16 & 0xffu;
    switch (cmd) {
    case CMD_DEVICE:
    case CMD_ALL_STATUS:
        status(o, FN_STORAGE | FN_LCD | FN_CLOCK, fns, "Visual Memory", 0x007cu, 0x0082u);
        return cmd == CMD_DEVICE ? RE_STATUS : RE_STATUS_ALL;
    case CMD_MEDIA_INFO:
        if (fn == FN_STORAGE) { /* blocks, partition, root, FAT, its size, directory, its size, icon, save area */
            w32(o, FN_STORAGE);
            w16(o, 0xffu), w16(o, 0u), w16(o, 0xffu), w16(o, 0xfeu), w16(o, 1u), w16(o, 0xfdu), w16(o, 0x0du);
            w8(o, 0u), w8(o, 0u), w16(o, 0xc8u), w16(o, 0x1fu), w32(o, 0u);
            return RE_DATA;
        }
        if (fn == FN_LCD) {
            w32(o, FN_LCD);
            w8(o, LCD_W - 1u), w8(o, LCD_H - 1u), w8(o, 0x10u), w8(o, 2u); /* one colour, no contrast levels */
            return RE_DATA;
        }
        return RE_NO_FUNCTION;
    case CMD_READ:
        if (fn == FN_STORAGE && n > 1u) {
            w32(o, FN_STORAGE);
            w32(o, in[1]);
            wbytes(o, c->image + (block & 0xffu) * VMFS_BLOCK, VMFS_BLOCK);
            return RE_DATA;
        }
        if (fn == FN_LCD && n > 1u) {
            w32(o, FN_LCD);
            w32(o, in[1]);
            wbytes(o, c->lcd, LCD_BYTES);
            return RE_DATA;
        }
        if (fn == FN_CLOCK) {
            w32(o, FN_CLOCK);
            clock_bytes(o);
            return RE_DATA;
        }
        return RE_NO_FUNCTION;
    case CMD_WRITE:
        if (fn == FN_STORAGE && n > 1u) {
            u32 adr = block * VMFS_BLOCK + phase * (VMFS_BLOCK / 4u), len = (n - 2u) * 4u;
            if (adr + len > VMFS_SIZE) return RE_FILE_ERROR;
            memcpy(c->image + adr, in + 2, len);
            c->dirty = 1;
            return RE_ACK;
        }
        if (fn == FN_LCD && n >= 2u + LCD_BYTES / 4u) {
            memcpy(c->lcd, in + 2, LCD_BYTES);
            lcd_show(socket, c->lcd);
            return RE_ACK;
        }
        return fn == FN_CLOCK ? RE_ACK : RE_NO_FUNCTION;
    case CMD_SET_CONDITION:
        return fn == FN_CLOCK ? RE_ACK : RE_NO_FUNCTION; /* the clock's beep: not sounded */
    case CMD_LAST_ERROR:
    case CMD_RESET:
    case CMD_KILL:
        return RE_ACK;
    default:
        return RE_NO_COMMAND;
    }
}

/* The sockets of connector bus that hold a card, as the main device's address bits (0x01 socket 1, 0x02 socket 2). */
static u32 attached(u32 bus)
{
    return maple_card_sockets() >> (bus * 2u) & 3u;
}

/* One frame (in: n words, host order, the header first) to connector bus; the reply into out. Returns its words. */
static u32 frame(u32 bus, const u32 *in, u32 n, u32 *out)
{
    u32 cmd = in[0] & 0xffu, to = in[0] >> 8 & 0xffu, from = in[0] >> 16 & 0xffu, code, sub = 5u;
    Out o = {(u8 *)(out + 1), 0u};
    for (u32 i = 0; i < 5u; i++)
        if (to >> i & 1u) {
            sub = i;
            break;
        }
    if (!(g_connected >> bus & 1u) || (sub != 5u && (sub > 1u || !(attached(bus) >> sub & 1u)))) {
        g_frames[2]++;
        out[0] = NO_DEVICE;
        return 1u;
    }
    if (sub == 5u) {
        g_frames[0]++;
        code = controller(bus, cmd, &o);
        to |= attached(bus);
    } else {
        g_frames[1]++;
        code = memory_card(bus * 2u + sub, cmd, in + 1, n - 1u, &o);
    }
    out[0] = code | from << 8 | to << 16 | (o.n / 4u) << 24;
    if (g_logged < LOG_FRAMES)
        g_logged++, port_log("maple: frame %u: command %u to %02x from %02x, %u word(s): reply %u, %u word(s)\n", g_logged, cmd,
                             in[0] >> 8 & 0xffu, from, n - 1u, code, o.n / 4u);
    return 1u + o.n / 4u;
}

static void dma(volatile u32 *r)
{
    u32 at = r[REG(SB_MDSTAR)] & 0x1fffffe0u, e = 0;
    static u32 in[MAX_WORDS], out[MAX_WORDS];
    g_connected = (host_pads_read(g_pads) & ((1u << HOST_GAME_PADS) - 1u)) | 1u; /* the frame's input poll */
    if (!g_dmas++ && ram(at, 32u)) {
        const u32 *w = (const u32 *)ram(at, 32u);
        port_log("maple: first transfer (SB_MMSEL %u), list %08x: %08x %08x %08x %08x %08x %08x %08x %08x: controllers "
                 "and memory cards answer at register level (bring-up)\n", r[REG(SB_MMSEL)], at, w[0], w[1], w[2], w[3],
                 w[4], w[5], w[6], w[7]);
    }
    for (; e < MAX_ENTRIES; e++) {
        const u32 *d = (const u32 *)ram(at, 8u);
        u32 h, len;
        if (!d) break;
        h = d[0];
        len = (h & 0xffu) + 1u;
        if ((h >> 8 & 7u) == 0u) {
            const u32 *f = (const u32 *)ram(at + 8u, len * 4u);
            u8 *dst = ram(d[1] & 0x1fffffe0u, 4u);
            if (f && dst) {
                u32 words;
                memcpy(in, f, len * 4u);
                words = frame(h >> 16 & 3u, in, len, out);
                if (ram(d[1] & 0x1fffffe0u, words * 4u)) memcpy(dst, out, words * 4u);
            }
            at += (2u + len) * 4u;
        } else {
            at += 4u;
        }
        if (h >> 31) break;
    }
    if (e >= MAX_ENTRIES && !g_cut++) port_log("maple: a transfer list with no last entry: cut at %u entries\n", e);
    r[REG(SB_MDST)] = 0u;
    g_dma_done = 1;
}

static void poll(void)
{
    volatile u32 *r = guest_hw_regs();
    if (r && (r[REG(SB_MDST)] & 1u) && (r[REG(SB_MDEN)] & 1u)) dma(r);
}

static void before_call(u32 target, void *arg)
{
    (void)target, (void)arg;
    poll();
}

/* At each vertical blank (host.c): the blank's trigger, a transfer waiting, the cards written since the last one. */
void maple_bus_vblank(void)
{
    volatile u32 *r = guest_hw_regs();
    if (!r || !(r[REG(SB_MDEN)] & 1u)) return;
    if (!g_hooked) {
        g_hooked = 1;
        port_hook_call(0u, before_call, NULL, NULL);
    }
    if (r[REG(SB_MDTSEL)] & 1u) r[REG(SB_MDST)] = 1u;
    poll();
    if (g_dma_done && (r[REG(SB_IML2NRM)] & IRQ_MAPLE_DMA)) {
        u32 status = r[REG(SB_ISTNRM)];
        g_dma_done = 0;
        r[REG(SB_ISTNRM)] = IRQ_MAPLE_DMA;
        port_sh4_irq(0x360u, 0x22cu); /* Shinobi's ASIC interrupt dispatcher */
        r[REG(SB_ISTNRM)] = status & ~IRQ_MAPLE_DMA;
    }
    for (u32 s = 0; s < CARD_SOCKETS; s++)
        if (g_cards[s].dirty) {
            char name[16];
            g_cards[s].dirty = 0;
            card_name(name, s);
            if (!host_save_write(name, g_cards[s].image, VMFS_SIZE))
                port_log("maple: cannot write %s: the change lasts only until the port exits\n", name);
        }
}

void maple_bus_report(void)
{
    if (g_dmas)
        port_log("maple: %u transfer(s); frames to a controller %u, to a memory card %u, to nothing %u\n", g_dmas,
                 g_frames[0], g_frames[1], g_frames[2]);
}
