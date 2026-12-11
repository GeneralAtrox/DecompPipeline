/* The DSP's side of Flipper (0xcc005000): its mailboxes and control register, ARAM and its DMA, the audio DMA's
 * registers (played by gc_ai.c); and the audio interface's sample counter (0xcc006c00). There is no DSP core: ARAM DMA
 * copies at once, and the mailboxes speak the SDK's task protocol for the one microcode the kit stands in for:
 *   - HALT released: the boot ROM's greeting (8071feed), polled by __DSP_boot_task;
 *   - the task's boot mails (80f3a001 .. 80f3d001 and its init vector): DSP_INIT (dcd10000) with DSPINT, so the task's
 *     init callback runs;
 *   - with game.json "musyx": "run", MusyX's frame (babe0000 | the first list's size, then its address): the command list
 *     mixed at once (gc_musyx_dsp.c), then DSP_RESUME (dcd10001) with DSPINT, so its resume callback runs.
 *   - with game.json "dsp": "ax", Nintendo's AX microcode: each frame's command list (the same babe mail pair) is run at
 *     once (ax_list below: its voices' parameter blocks are mixed from ARAM into one 5 ms frame, 160 stereo samples at
 *     32 kHz, written where its output command says), then DSP_YIELD (dcd10002), so the CPU may continue or resume.
 * With MusyX cut at its API (gc_snd.c) no MusyX task is booted.
 *
 * Nearest existing: none (the first GameCube kit); the protocol is the SDK's dsp_task.c as the game's own __DSPHandler
 * (80244060 in Skies) reads it. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gc.h"
#include "base.h"

#define MAILS 64u
static u32 s_ar_dmas, s_ar_bytes, s_mails, s_lists, s_ax_lists, s_out[MAILS], s_out_n, s_last, s_babe, s_zelda;
static u8 s_out_irq[MAILS];
static void ax_list(u32 addr, u32 size);
static void ax_report(void);

static void dspint(void)
{
    gc_reg_set(0x500Au, gc_reg(0x500Au, 2) | 0x80u, 2);
    if (gc_reg(0x500Au, 2) & 0x100u) gc_irq_raise_later(GC_PI_DSP);
}

/* A mail from the DSP: queued for 0x5004/0x5006; with irq it raises DSPINT (the SDK's handler reads it there) once it
 * is the one waiting, so each mail that asks for one gets its own interrupt */
static void mail_out(u32 m, int irq)
{
    if (s_out_n < MAILS) s_out_irq[s_out_n] = (u8)irq, s_out[s_out_n++] = m;
    if (irq && s_out_n == 1u) dspint();
}

void gc_dsp_mail_out(u32 m, int irq) { mail_out(m, irq); }

static void mail_pop(void)
{
    if (!s_out_n) return;
    --s_out_n;
    memmove(s_out, s_out + 1, s_out_n * sizeof s_out[0]);
    memmove(s_out_irq, s_out_irq + 1, s_out_n);
    if (s_out_n && s_out_irq[0]) dspint();
}

/* A whole mail to the DSP (the low half's write completes it) */
static void mail_in(u32 m)
{
    s_mails++;
    if (s_zelda) { /* JAudio's microcode has its own protocol (gc_dsp_zelda.c) */
        gc_dsp_zelda_mail(m);
        s_last = m;
        return;
    }
    if (s_last == 0x80F3D001u && gc_dsp_zelda) s_zelda = 1, gc_dsp_zelda_init();
    else if (s_last == 0x80F3D001u) mail_out(0xDCD10000u, 1); /* the init vector: the task runs and says so */
    else if (s_babe) {
        u32 size = s_babe & 0xFFFFu;
        s_babe = 0;
        if (gc_dsp_ax) {
            s_ax_lists++;
            ax_list(m, size);
            mail_out(0xDCD10002u, 1);
        } else {
            s_lists++;
            gc_musyx_dsp_frame(m, size);
            mail_out(0xDCD10001u, 1);
        }
        s_last = m;
        return;
    }
    if (gc_dsp_ax && m == 0xCDD10000u) mail_out(0xDCD10001u, 1);
    if ((m >> 16) == 0xBABEu) s_babe = m; /* the next mail is the list's address */
    s_last = m;
}

static void ar_dma(void)
{
    u32 mm = gc_reg(0x5020u, 4) & 0x03FFFFE0u, ar = gc_reg(0x5024u, 4) & 0x03FFFFE0u & (GC_ARAM_SIZE - 1u), cnt = gc_reg(0x5028u, 4);
    /* the address registers keep 10 high bits and 32-byte units (ARStartDMA leaves the other bits as they were) */
    u32 len = cnt & 0x7FFFFFFFu;
    u8 *m = gc_ram(mm, len);
    if (m && len <= GC_ARAM_SIZE - ar) {
        if (cnt >> 31) memcpy(m, gc_aram + ar, len), gc_mem_dma(mm, len, "aram dma"); /* ARAM to main memory */
        else memcpy(gc_aram + ar, m, len);
    }
    s_ar_dmas++;
    s_ar_bytes += len;
    gc_reg_set(0x5028u, cnt & 0x80000000u, 4);
    gc_reg_set(0x500Au, gc_reg(0x500Au, 2) | 0x20u, 2); /* ARINT */
    if (gc_reg(0x500Au, 2) & 0x40u) gc_irq_raise_later(GC_PI_DSP);
}

int gc_dsp_write(u32 off, u32 v, int size)
{
    if (off == 0x500Au || (off == 0x5008u && size == 4)) { /* DSPCSR: AIDINT, ARINT, DSPINT acknowledged; a reset is done at once */
        u32 w = off == 0x5008u ? v & 0xFFFFu : v, old = gc_reg(0x500Au, 2), s;
        if (w & 1u) s_out_n = 0, s_babe = 0, s_last = 0, s_zelda = 0;             /* a reset empties the mailboxes */
        if ((old & 4u) && !(w & 4u)) s_out_n = 0, mail_out(0x8071FEEDu, 0); /* HALT released: the boot ROM greets the CPU */
        gc_reg_set(0x500Au, ((old & ~(w & 0xA8u)) & 0xA8u) | (w & ~0xA9u & 0xFFFFu), 2);
        s = gc_reg(0x500Au, 2);
        gc_irq_level(GC_PI_DSP, ((s >> 1) & s & 0xA8u) != 0); /* AIDINT, ARINT, DSPINT each with its mask */
        return 1;
    }
    if (off == 0x5002u || (off == 0x5000u && size == 4)) { /* a mail to the DSP: taken at once */
        u32 m = size == 4 ? v : (gc_reg(0x5000u, 2) << 16 | (v & 0xFFFFu));
        gc_reg_set(0x5000u, (m >> 16) & 0x7FFFu, 2);
        gc_reg_set(0x5002u, m & 0xFFFFu, 2);
        mail_in(m);
        return 1;
    }
    gc_reg_set(off, v, size);
    if (off == 0x502Au || (off == 0x5028u && size == 4)) ar_dma();
    if (off == 0x5036u || (off == 0x5034u && size == 4)) gc_ai_dma_control();
    return 1;
}

int gc_dsp_read(u32 off, int size, u32 *v)
{
    if (off == 0x5004u) { /* the DSP's mail: its high half with bit 15 while one waits; a 32-bit read takes it */
        u32 m = s_out_n ? s_out[0] : 0u;
        *v = size == 4 ? m : m >> 16;
        if (size == 4) mail_pop();
        return 1;
    }
    if (off == 0x5006u) {
        *v = s_out_n ? s_out[0] & 0xFFFFu : 0u;
        mail_pop();
        return 1;
    }
    if (off == 0x5016u) { /* AR_MODE: ARAM is ready */
        *v = 1u;
        return 1;
    }
    if (off == 0x503Au) { /* the audio DMA's blocks left */
        *v = gc_ai_blocks_left();
        return 1;
    }
    if (off == 0x6C08u) { /* AISCNT: samples played at 48 kHz while AICR's PSTAT is set */
        static u64 start;
        u64 tb = gc_timebase();
        if (!(gc_reg(0x6C00u, 4) & 1u)) start = tb;
        *v = (u32)((tb - start) * 48000u / GC_TB_HZ);
        return 1;
    }
    (void)size;
    return 0;
}

/* ---- AX: the microcode's command list and its voices. A list is u16 commands, each followed by its arguments
 * (addresses as two words, high first). A voice is a parameter block (PB) in main memory, chained by its first word
 * pair and naming itself in the second; its samples are in ARAM (ADPCM in nibbles, PCM16 in samples, PCM8 in bytes).
 * Each millisecond (32 samples) a PB's queued updates are applied, then its samples are read, converted to 32 kHz by
 * its ratio (16.16), scaled by its envelope and mixed into the main left and right at its mixer volumes. The PB is
 * written back, as the DSP does, so the game sees where the voice is and that it stopped. The aux buses (the game's
 * reverb callbacks) and surround are not mixed. Layout: the early AXPB (0xc0 bytes; SA2B's): Dolphin's AXStructs.h's
 * with a 7-word initial time delay and no low-pass filter, checked on the game's own blocks (each names itself). */
#define AX_MS 32u
#define AX_FRAME (5u * AX_MS)
enum {
    PB_SRC = 4, PB_MIXCTL = 6, PB_RUN = 7, PB_STREAM = 8, PB_L = 9, PB_LD, PB_R, PB_RD, PB_UPD = 34, PB_UPD_DATA = 39, PB_VOL = 50,
    PB_VOLD, PB_LOOP = 55, PB_FMT, PB_LOOPA, PB_END = 59, PB_CUR = 61, PB_COEF = 63, PB_PS = 80, PB_YN1, PB_YN2, PB_RATIO,
    PB_FRAC = 85, PB_LAST, PB_LPS = 90, PB_LYN1, PB_LYN2, PB_WORDS = 96
};
static u16 s_pb[PB_WORDS];
static s32 s_mix[2][AX_FRAME];
static u32 s_ax_voices, s_ax_bad, s_ax_unknown, s_ax_out, s_ax_ended, s_ax_formats;
static u64 s_ax_samples;
static u32 s_trace, s_dumped;

static u32 pb32(u32 i) { return (u32)s_pb[i] << 16 | s_pb[i + 1]; }
static void pb_set32(u32 i, u32 v) { s_pb[i] = (u16)(v >> 16), s_pb[i + 1] = (u16)v; }
static u32 be16(const u8 *p) { return (u32)p[0] << 8 | p[1]; }
static u8 aram8(u32 b) { return gc_aram[b & (GC_ARAM_SIZE - 1u)]; }
static s32 clamp16(s32 v) { return v > 32767 ? 32767 : v < -32768 ? -32768 : v; }

/* The next sample at the PB's current address (the accelerator), then the address moves on, loops or the voice ends */
static s32 ax_fetch(void)
{
    u32 a = pb32(PB_CUR), fmt = s_pb[PB_FMT];
    s32 v = 0;
    if (!s_pb[PB_RUN]) return 0;
    if (fmt == 0u) { /* ADPCM: 8-byte frames, a predictor/scale byte then 14 nibbles */
        if (!(a & 15u)) s_pb[PB_PS] = aram8(a >> 1), a += 2u;
        u32 ps = s_pb[PB_PS], k = (ps >> 4 & 7u) * 2u;
        s32 t = (a & 1u) ? aram8(a >> 1) & 15 : aram8(a >> 1) >> 4;
        if (t >= 8) t -= 16;
        v = clamp16((t << (ps & 15u)) +
                    ((0x400 + (s16)s_pb[PB_COEF + k] * (s16)s_pb[PB_YN1] + (s16)s_pb[PB_COEF + k + 1u] * (s16)s_pb[PB_YN2]) >> 11));
        s_pb[PB_YN2] = s_pb[PB_YN1], s_pb[PB_YN1] = (u16)v;
    } else if (fmt == 0x0Au) {
        v = (s16)(aram8(a * 2u) << 8 | aram8(a * 2u + 1u));
    } else if (fmt == 0x19u) {
        v = (s8)aram8(a) * 256;
    } else {
        s_ax_formats++;
    }
    if (a >= pb32(PB_END)) {
        if (!s_pb[PB_LOOP]) {
            s_pb[PB_RUN] = 0;
            s_ax_ended++;
        } else {
            a = pb32(PB_LOOPA);
            if (fmt == 0u) {
                s_pb[PB_PS] = s_pb[PB_LPS];
                if (!s_pb[PB_STREAM]) s_pb[PB_YN1] = s_pb[PB_LYN1], s_pb[PB_YN2] = s_pb[PB_LYN2];
            }
        }
    } else {
        a++;
    }
    pb_set32(PB_CUR, a);
    return v;
}

/* One millisecond of the voice into the mix at sample `at` */
static void ax_voice_ms(u32 at)
{
    u32 ratio = pb32(PB_RATIO), frac = s_pb[PB_FRAC], ramp = s_pb[PB_MIXCTL] & 8u;
    for (u32 i = at; i < at + AX_MS; i++) {
        s32 s0 = (s16)s_pb[PB_LAST + 2], s1 = (s16)s_pb[PB_LAST + 3], x, vol = s_pb[PB_VOL];
        x = s_pb[PB_SRC] == 2u ? s1 : s0 + (s32)(((s64)(s1 - s0) * (s32)frac) >> 16);
        for (frac += ratio; frac >= 0x10000u && s_pb[PB_RUN]; frac -= 0x10000u) {
            memmove(&s_pb[PB_LAST], &s_pb[PB_LAST + 1], 3 * sizeof s_pb[0]);
            s_pb[PB_LAST + 3] = (u16)ax_fetch();
            s_ax_samples++;
        }
        if (frac >= 0x10000u) frac = 0; /* ended: the rest is silence */
        x = x * vol >> 15;
        s_pb[PB_VOL] = (u16)clamp16(vol + (s16)s_pb[PB_VOLD] < 0 ? 0 : vol + (s16)s_pb[PB_VOLD]);
        s_mix[0][i] += x * s_pb[PB_L] >> 15;
        s_mix[1][i] += x * s_pb[PB_R] >> 15;
        if (ramp) s_pb[PB_L] = (u16)(s_pb[PB_L] + s_pb[PB_LD]), s_pb[PB_R] = (u16)(s_pb[PB_R] + s_pb[PB_RD]);
    }
    s_pb[PB_FRAC] = (u16)frac;
}

/* The PB chain from `pb`: each read, run (if running) and written back */
static void ax_process(u32 pb)
{
    for (u32 n = 0; pb && n < 128u; n++) {
        u8 *m = gc_ram(pb, PB_WORDS * 2u);
        u32 upd = 0;
        if (!m) break;
        for (u32 i = 0; i < PB_WORDS; i++) s_pb[i] = (u16)be16(m + 2u * i);
        if ((pb32(2) & 0x01FFFFFFu) != (pb & 0x01FFFFFFu)) { /* not a PB where the layout expects it: left alone */
            s_ax_bad++;
            break;
        }
        for (u32 ms = 0; ms < 5u; ms++) {
            const u8 *u = gc_ram(pb32(PB_UPD_DATA), 4u * (upd + s_pb[PB_UPD + ms]));
            for (u32 k = 0, c = s_pb[PB_UPD + ms]; u && k < c; k++, upd++)
                if (be16(u + 4u * upd) < PB_WORDS) s_pb[be16(u + 4u * upd)] = (u16)be16(u + 4u * upd + 2u);
            if (s_pb[PB_RUN]) ax_voice_ms(ms * AX_MS);
        }
        if (s_pb[PB_RUN] || upd) s_ax_voices++;
        if (s_pb[PB_RUN] && s_dumped < 2u && s_trace) {
            char t[PB_WORDS * 5 + 1];
            for (u32 i = 0; i < PB_WORDS; i++) sprintf_s(t + 5u * i, sizeof t - 5u * i, " %04x", be16(m + 2u * i));
            port_log("ax pb %08x:%s\n", pb, t);
            s_dumped++;
        }
        for (u32 i = 4; i < PB_WORDS; i++) m[2u * i] = (u8)(s_pb[i] >> 8), m[2u * i + 1u] = (u8)s_pb[i];
        gc_mem_dma(pb, PB_WORDS * 2u, "ax pb");
        pb = pb32(0);
    }
}

/* The frame to main memory: big-endian stereo, right first (as the audio DMA plays it) */
static void ax_output(u32 addr)
{
    u8 *o = gc_ram(addr, AX_FRAME * 4u);
    if (!o) return;
    for (u32 i = 0; i < AX_FRAME; i++) {
        s32 r = clamp16(s_mix[1][i]), l = clamp16(s_mix[0][i]);
        o[4 * i] = (u8)(r >> 8), o[4 * i + 1] = (u8)r, o[4 * i + 2] = (u8)(l >> 8), o[4 * i + 3] = (u8)l;
    }
    gc_mem_dma(addr, AX_FRAME * 4u, "ax out");
    s_ax_out++;
}

/* The arguments (u16 words) each command takes, by number */
static const u8 k_ax_args[] = {2, 5, 2, 0, 4, 4, 2, 2, 10, 2, 2, 0, 0, 3, 4, 0, 4, 2, 3, 8};

static void ax_list(u32 addr, u32 size)
{
    const u8 *l = gc_ram(addr, size);
    u32 pb = 0, n = size / 2u;
    static u32 traced;
    if (!l) return;
    size_t env = 0;
    if (traced < 3u && !getenv_s(&env, NULL, 0, "GC_AX_TRACE") && env) {
        traced++, s_trace = 1;
        port_log("ax list %08x (%u bytes):", addr, size);
        for (u32 i = 0; i < n && i < 48u; i++) port_log(" %04x", be16(l + 2u * i));
        port_log("\n");
    }
    memset(s_mix, 0, sizeof s_mix);
    for (u32 i = 0; i < n;) {
        u32 c = be16(l + 2u * i++), a = i + 1u < n ? be16(l + 2u * i) << 16 | be16(l + 2u * i + 2u) : 0u;
        if (c >= sizeof k_ax_args || c == 0x0Fu) {
            if (c != 0x0Fu) s_ax_unknown++;
            return;
        }
        if (c == 0x02u) pb = a;
        else if (c == 0x03u) ax_process(pb);
        else if (c == 0x0Eu && i + 3u < n) ax_output(be16(l + 2u * i + 4u) << 16 | be16(l + 2u * i + 6u)); /* surround, then the frame */
        i += k_ax_args[c];
    }
}

static void ax_report(void)
{
    port_log("dsp: %u AX lists mixed, %u frames output, %u voice frames, %llu samples read, %u voices ended; %u PBs not where "
             "expected, %u unknown commands, %u unknown sample formats\n",
             s_ax_lists, s_ax_out, s_ax_voices, (unsigned long long)s_ax_samples, s_ax_ended, s_ax_bad, s_ax_unknown, s_ax_formats);
}

u32 gc_dsp_frames(void) { return s_lists + s_ax_lists; }

void gc_dsp_report(void)
{
    port_log("dsp: %u mails to the DSP, %u MusyX frames mixed, %u ARAM DMAs (%u bytes)\n", s_mails, s_lists, s_ar_dmas, s_ar_bytes);
    if (gc_dsp_ax) ax_report();
    if (gc_dsp_zelda) gc_dsp_zelda_report();
    gc_musyx_dsp_report();
    gc_ai_report();
}
