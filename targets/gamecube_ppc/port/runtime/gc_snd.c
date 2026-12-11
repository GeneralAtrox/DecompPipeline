/* MusyX cut at its API: every entry into the game's MusyX range (game.json "libraries" "musyx") from code outside it is
 * a host role here (gen_gc.py finds them: the snd* and syn* calls the game makes). With game.json "musyx": "run" nothing
 * comes here and the translated engine runs over gc_dsp.c instead.
 *
 * M0: each entry is counted, its first calls logged with their arguments, and it returns 0 (MusyX's "no error" and
 * "no voice yet"). The host mixer the entries will drive is gc_mix below: voices of 16-bit PCM mixed into the 32 kHz
 * stereo the base's audio device plays (port/base/audio_out.h); nothing feeds it until the entries are written from the
 * evidence of these logs (which entry starts a sound, which sets volume, which streams).
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_xact.c (the Xbox 360 kit's sound API at its calls). */
#include <string.h>
#include "gc.h"
#include "base.h"

#define ENTRIES 256u
static struct { u32 addr, calls; } s_seen[ENTRIES];
static u32 s_logged, s_total;

void gc_snd_call(u32 addr, const TcArgs *a, GcRet *o)
{
    u32 k = (addr >> 2) % ENTRIES;
    for (u32 i = 0; i < ENTRIES; i++, k = (k + 1u) % ENTRIES) {
        if (s_seen[k].addr == addr || !s_seen[k].addr) {
            s_seen[k].addr = addr;
            s_seen[k].calls++;
            break;
        }
    }
    s_total++;
    if (s_logged < 48u) {
        s_logged++;
        port_log("musyx %08x (r3 %08x r4 %08x r5 %08x r6 %08x) -> 0\n", addr, a->r[0], a->r[1], a->r[2], a->r[3]);
    }
    o->kind = 1;
    o->r3 = 0;
}

/* ---- the host mixer: voices the MusyX entries will start, mixed into the base's audio stream ---- */
#define VOICES 64u
typedef struct GcVoice {
    const s16 *pcm; /* mono 16-bit samples, host order */
    u32 len, pos;   /* in samples */
    u32 step;       /* 16.16 resampling step to 32 kHz */
    s32 vol_l, vol_r; /* 0..32768 */
    u32 frac;
} GcVoice;
static GcVoice s_voice[VOICES];

/* n stereo frames of the voices playing, added to out (interleaved left, right); finished voices stop */
void gc_mix(s16 *out, u32 n)
{
    for (u32 v = 0; v < VOICES; v++) {
        GcVoice *p = &s_voice[v];
        for (u32 i = 0; p->pcm && i < n; i++) {
            s32 s = p->pcm[p->pos], l = out[2 * i] + (s * p->vol_l >> 15), r = out[2 * i + 1] + (s * p->vol_r >> 15);
            out[2 * i] = (s16)(l > 32767 ? 32767 : l < -32768 ? -32768 : l);
            out[2 * i + 1] = (s16)(r > 32767 ? 32767 : r < -32768 ? -32768 : r);
            p->frac += p->step;
            p->pos += p->frac >> 16;
            p->frac &= 0xFFFFu;
            if (p->pos >= p->len) p->pcm = NULL;
        }
    }
}

void gc_snd_report(void)
{
    u32 n = 0;
    char line[700];
    int at = 0;
    if (!s_total) return; /* "musyx": "run": nothing was cut */
    for (u32 i = 0; i < ENTRIES; i++) n += s_seen[i].addr != 0;
    at = sprintf_s(line, sizeof line, "musyx: %u calls to %u entries (cut at the API: gc_snd.c);", s_total, n);
    for (u32 i = 0; i < ENTRIES && at < 600; i++)
        if (s_seen[i].addr) at += sprintf_s(line + at, sizeof line - at, " %08x x%u", s_seen[i].addr, s_seen[i].calls);
    port_log("%s\n", line);
}
