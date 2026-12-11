/* The serial interface (0xcc006400): the controller ports. A command written to the I/O buffer runs when SICOMCSR's
 * TSTART is written and completes at once. Port 1 is a standard controller (type 0x0900); ports 2 to 4 report no
 * response.
 *
 * Polling (SIPOLL 0x6430): at each retrace (gc_vi.c) every port the game enabled (EN, bits 7..4) is polled as the
 * hardware does at its line: the response goes to the port's buffers (0x6404 high, 0x6408 low), SISR's RDST bit for the
 * port is set and RDSTINT (SICOMCSR bit 28) raises SI's cause while RDSTINTMSK (bit 27) allows it; reading the high
 * buffer clears RDST. The SDK's PADRead takes only a polled response, so without this a pad never reads.
 *
 * The pad is the base's (host_pads_read, once a shown frame: gc_si_sample): the keyboard, gamepads and --input scripts
 * through the player's assignments of the console's actions (console_gc.c), as the GameCube's buttons, its stick, its
 * C stick (the host's right stick) and its analog triggers. A headless run reads the script only.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/console_x360.c (xb_pads_poll: the same sample through
 * host_actions, given to XInput); the Dreamcast kit's maple bus answers its own pads the same way. */
#include <string.h>
#include "gc.h"
#include "base.h"

enum { ACT_A, ACT_B, ACT_X, ACT_Y, ACT_START, ACT_Z, ACT_L, ACT_R, ACT_UP, ACT_DOWN, ACT_LEFT, ACT_RIGHT }; /* console_gc.c */
/* The controller's button bits in a response's high word (bits 16..28), by action */
static const u32 k_bits[12] = {0x01000000u, 0x02000000u, 0x04000000u, 0x08000000u, 0x10000000u, 0x00100000u,
                               0x00400000u, 0x00200000u, 0x00080000u, 0x00040000u, 0x00010000u, 0x00020000u};
static u32 s_cmds, s_polls, s_reads, s_pressed;
static u32 s_hi = 0x00808080u, s_lo = 0x80800000u; /* port 1 now: no button, the sticks centred, the triggers at rest */

static u8 axis(int v, int up) { v = up ? -v : v; v += 128; return (u8)(v < 0 ? 0 : v > 255 ? 255 : v); }

void gc_si_sample(void)
{
    HostPad pad[HOST_PADS], b;
    s8 rx = 0, ry = 0;
    u32 held, hi = 0x00800000u;
    u8 l, r;
    (void)host_pads_read(pad);
    host_pad_right_stick(0, &rx, &ry);
    b = pad[0];
    b.x = b.y = 0; /* the stick reaches the game as the stick, not also as the D-pad */
    held = host_actions(&b);
    for (u32 i = 0; i < 12; i++)
        if (held >> i & 1u) hi |= k_bits[i];
    l = held >> ACT_L & 1u ? (pad[0].l ? pad[0].l : 255u) : 0u; /* analog while the host trigger is held */
    r = held >> ACT_R & 1u ? (pad[0].r ? pad[0].r : 255u) : 0u;
    s_hi = hi | (u32)axis(pad[0].x, 0) << 8 | axis(pad[0].y, 1);
    s_lo = (u32)axis(rx, 0) << 24 | (u32)axis(ry, 1) << 16 | (u32)l << 8 | r;
    if (held) s_pressed++;
}

/* SI's cause: a transfer done (TCINT with TCINTMSK) or a polled response waiting (RDSTINT with RDSTINTMSK) */
static void level(void)
{
    u32 csr = gc_reg(0x6434u, 4), rdst = gc_reg(0x6438u, 4) & 0x20202020u;
    csr = rdst ? csr | 0x10000000u : csr & ~0x10000000u;
    gc_reg_set(0x6434u, csr, 4);
    gc_irq_level(GC_PI_SI, (csr & 0xC0000000u) == 0xC0000000u || (csr & 0x18000000u) == 0x18000000u);
}

void gc_si_retrace(void)
{
    u32 poll = gc_reg(0x6430u, 4), sr = gc_reg(0x6438u, 4);
    if (!(poll & 0xF0u)) return;
    for (u32 chan = 0; chan < 4; chan++) {
        if (!(poll >> (7u - chan) & 1u)) continue;
        if (chan == 0) {
            gc_reg_set(0x6404u, s_hi, 4);
            gc_reg_set(0x6408u, s_lo, 4);
            sr |= 0x20000000u; /* RDST0 */
        } else {
            gc_reg_set(0x6404u + 12u * chan, 0x80000000u, 4); /* ERRSTAT: nothing there */
            sr |= 0x08000000u >> (8u * chan);                /* NOREP */
        }
    }
    gc_reg_set(0x6438u, sr, 4);
    s_polls++;
    level();
}

static void respond(u32 chan, const u8 *out, u32 out_len, u8 *io)
{
    u8 cmd = out_len ? out[0] : 0xFFu;
    if (chan != 0) { /* no controller: no response (SISR NOREP for the channel) */
        gc_reg_set(0x6438u, gc_reg(0x6438u, 4) | (0x08u << (8u * (3u - chan))), 4);
        return;
    }
    switch (cmd) {
    case 0x00: case 0xFF: io[0] = 0x09, io[1] = 0x00, io[2] = 0x00; break; /* type: a standard controller */
    case 0x40: /* a direct read: the pad now */
        for (u32 i = 0; i < 4; i++) io[i] = (u8)(s_hi >> (24 - 8 * i)), io[4 + i] = (u8)(s_lo >> (24 - 8 * i));
        break;
    case 0x41: case 0x42: /* origin, recalibrate: the sticks centred, the triggers at rest */
        memset(io, 0, 10);
        io[1] = 0x80, io[2] = 0x80, io[3] = 0x80, io[4] = 0x80, io[5] = 0x80;
        break;
    default: memset(io, 0, 8); break;
    }
}

int gc_si_write(u32 off, u32 v, int size)
{
    if (off == 0x6438u && size == 4) { /* SISR: error bits acknowledged by writing them */
        gc_reg_set(off, gc_reg(off, 4) & ~(v & 0x0F0F0F0Fu), 4);
        return 1;
    }
    if (off == 0x6434u && size == 4) {
        u32 chan = v >> 1 & 3u, out_len = v >> 16 & 0x7Fu, old = gc_reg(off, 4);
        u8 io[128], out[128];
        v = (v & ~0x90000000u) | (old & 0x90000000u & ~(v & 0x80000000u)); /* TCINT cleared by a 1; RDSTINT read only */
        if (v & 1u) {
            for (u32 i = 0; i < 32; i++) {
                u32 w = gc_reg(0x6480u + 4u * i, 4);
                out[4 * i] = (u8)(w >> 24), out[4 * i + 1] = (u8)(w >> 16), out[4 * i + 2] = (u8)(w >> 8), out[4 * i + 3] = (u8)w;
            }
            memcpy(io, out, sizeof io);
            respond(chan, out, out_len ? out_len : 128u, io);
            for (u32 i = 0; i < 32; i++)
                gc_reg_set(0x6480u + 4u * i, (u32)io[4 * i] << 24 | (u32)io[4 * i + 1] << 16 | (u32)io[4 * i + 2] << 8 | io[4 * i + 3], 4);
            s_cmds++;
            v = (v & ~1u) | 0x80000000u;
            gc_reg_set(off, v, 4);
            if (v & 0x40000000u) gc_irq_raise_later(GC_PI_SI);
            return 1;
        }
        gc_reg_set(off, v, 4);
        level();
        return 1;
    }
    return 0;
}

int gc_si_read(u32 off, int size, u32 *v)
{
    if (off >= 0x6400u && off < 0x6430u && size == 4) { /* a channel's poll result */
        u32 chan = (off - 0x6400u) / 12u, reg = (off - 0x6400u) % 12u;
        if (reg == 4u) { /* the high word: the response is taken (RDST goes) */
            s_reads++;
            *v = gc_reg(off, 4);
            gc_reg_set(0x6438u, gc_reg(0x6438u, 4) & ~(0x20000000u >> (8u * chan)), 4);
            level();
            return 1;
        }
    }
    return 0;
}

void gc_si_report(void)
{
    port_log("si: %u commands, %u polls, %u responses read, %u frames with a button held\n", s_cmds, s_polls, s_reads, s_pressed);
}
