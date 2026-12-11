/* JAudio's DSP microcode (Dolphin calls it the Zelda ucode: The Wind Waker, Super Mario Sunshine, Pikmin and others),
 * selected by game.json "dsp": "zelda". Its default protocol (not the light one of the IPL and GBA ucodes) as the CPU
 * sees it through the mailboxes, so JAudio's task, command queue and frame loop run; voices are not mixed yet (the
 * frames are silent):
 *   - boot: DSP_INIT (dcd10000) with DSPINT, then the handshake mail f3551111;
 *   - a command: a mail with its word count (low half, high bit clear), then the words; the first has the high bit and
 *     the command in bits 24..30, the sync value in the high half. Each command is answered with DSP_SYNC (dcd10004)
 *     with DSPINT and then f355 | sync;
 *   - 02 renders frames (its count in bits 16..23): for each, the CPU sends a sync mail (low half 0) and then which
 *     voices to run; the DSP answers dcd10004 / f355ff00 | frame each frame and DSP_FRAME_END (dcd10005) when done, and
 *     takes no command until the CPU's dcd1 continue (cdd10003) or new-ucode (cdd10001) mail.
 * Nearest existing: gc_dsp.c's AX lists. The protocol's facts are Dolphin's HLE (DSPHLE/UCodes/Zelda.cpp); this is
 * the kit's own code. */
#include "gc.h"
#include "base.h"

enum { WAITING, RENDERING, WRITING_CMD, HALTED };
#define BUF 64u
static u32 s_buf[BUF], s_rd, s_wr, s_pending, s_expect, s_state, s_can, s_req, s_frame, s_voice, s_per_frame, s_max_voice;
static u16 s_skip[16];
static u32 s_cmds, s_frames, s_voices, s_halts, s_unknown;

static void put(u32 v) { s_buf[s_wr] = v, s_wr = (s_wr + 1u) % BUF; }
static u32 take(void)
{
    u32 v = 0;
    if (s_rd != s_wr) v = s_buf[s_rd], s_rd = (s_rd + 1u) % BUF;
    return v;
}
static int rendering(void) { return s_frame != s_req; }

static void ack(u32 sync)
{
    gc_dsp_mail_out(0xDCD10004u, 1);
    gc_dsp_mail_out(0xF3550000u | (sync & 0xFFFFu), 0);
}

/* The requested frames, as far as the voice-sync mails allow; each frame acknowledged, the last with FRAME_END */
static void render(void)
{
    if (!rendering()) return;
    while (s_frame < s_req) {
        u32 n = s_per_frame < 256u ? s_per_frame : 256u;
        for (; s_voice < n; s_voice++) {
            if (s_voice >= s_max_voice) return;
            if (s_skip[s_voice >> 4] & (1u << (15u - (s_voice & 15u)))) s_voices++;
        }
        ack(0xFF00u | s_frame);
        s_voice = 0, s_max_voice = 0;
        s_frame++, s_frames++;
    }
    gc_dsp_mail_out(0xDCD10005u, 1);
    s_can = 0; /* no command until the CPU says to continue */
}

static void run_pending(void)
{
    if (rendering() || !s_can) return;
    while (s_pending) {
        u32 m = take(), cmd, sync;
        if (!(m & 0x80000000u)) continue;
        cmd = m >> 24 & 0x7Fu, sync = m >> 16;
        s_pending--, s_cmds++;
        switch (cmd) {
        case 0x00: case 0x03: case 0x0A: case 0x0B: case 0x0C: case 0x0F: /* no work here */
            ack(sync);
            break;
        case 0x01: /* voices per frame, the voice blocks, the coefficient tables, the reverb blocks */
            s_per_frame = m & 0xFFFFu;
            take(), take(), take(), take();
            ack(sync);
            break;
        case 0x02: /* render frames into the two output buffers */
            s_req = m >> 16 & 0xFFu;
            take(), take();
            s_frame = 0, s_voice = 0;
            render();
            return;
        case 0x0D: case 0x0E: /* one word each */
            take();
            ack(sync);
            break;
        default: /* 04..09 and the rest stop the microcode */
            s_unknown++, s_halts++;
            s_state = HALTED;
            return;
        }
    }
}

void gc_dsp_zelda_init(void)
{
    s_rd = s_wr = s_pending = s_expect = s_req = s_frame = s_voice = s_per_frame = s_max_voice = 0;
    s_state = WAITING, s_can = 1;
    gc_dsp_mail_out(0xDCD10000u, 1);
    gc_dsp_mail_out(0xF3551111u, 0);
}

void gc_dsp_zelda_mail(u32 m)
{
    switch (s_state) {
    case WAITING:
        if (m & 0x80000000u) {
            u32 k = m & 0xFFFFu; /* cdd1xxxx: 1 new microcode, 2 reset, 3 continue, 0 halt */
            if (k == 1u || k == 3u) s_can = 1, run_pending();
            else s_state = HALTED, s_halts++;
        } else if (!(m & 0xFFFFu)) {
            if (rendering()) s_state = RENDERING;
            else s_state = HALTED, s_halts++;
        } else {
            s_state = WRITING_CMD, s_expect = m & 0xFFFFu;
        }
        break;
    case RENDERING: /* which voices of one group of 16 run, up to that group */
        s_max_voice = ((m >> 16 & 0xFu) + 1u) << 4;
        s_skip[m >> 16 & 0xFu] = (u16)m;
        render();
        s_state = WAITING;
        break;
    case WRITING_CMD:
        put(m);
        if (--s_expect == 0u) {
            s_pending++;
            s_state = WAITING;
            run_pending();
        }
        break;
    default:
        break;
    }
}

void gc_dsp_zelda_report(void)
{
    port_log("dsp zelda: %u commands, %u frames rendered (silent), %u voice frames, %u halts (%u unknown commands)%s\n", s_cmds,
             s_frames, s_voices, s_halts, s_unknown, s_state == HALTED ? ", halted" : "");
}
