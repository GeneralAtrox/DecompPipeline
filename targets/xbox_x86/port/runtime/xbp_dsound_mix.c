/* DirectSound's buffers as voices (xbp_dsound.h): each playing buffer moves on by the machine's clock (xbp_now_ms,
 * which fast forward and Game speed scale), and its samples - 8- or 16-bit PCM or Xbox ADPCM (IMA, 64 samples in 36
 * bytes a channel), mono or stereo, at its own rate or SetFrequency's - are resampled to 48 kHz stereo, scaled by
 * SetVolume and summed into the base's sound output (audio_out.h). The play cursor is where the voice is, so a title
 * that waits on it (a movie's clock, a streaming loop refilling behind it) sees the console's pace. A voice not
 * looping stops at its end and goes back to the start; a looping one goes round its loop region. What the device has
 * room for is heard (at most 200 ms queued); the rest of a long catch-up moves the voices on but is not queued.
 *
 * Nearest existing: port/saturn/sat_audio.c (a console's mix put to the base's output). */
#include <string.h>
#include "xbp_dsound.h"
#include "audio_out.h"

#define OUT_RATE 48000u
#define CHUNK 2400u                    /* frames mixed at a time: 50 ms */
#define QUEUE_MAX (OUT_RATE / 5u * 4u) /* bytes the device may hold: 200 ms of 16-bit stereo */

static XdsVoice s_v[XDS_VOICES];
static AudioOut *s_out;
static int s_opened, s_live;
static u64 s_t0, s_done, s_heard, s_dropped, s_loud, s_plays, s_mixed;
static u32 s_peak, s_made, s_full;
static s32 s_acc[CHUNK * 2u];
static s16 s_pcm[CHUNK * 2u];

static const s16 k_step[89] = {
    7,     8,     9,     10,    11,    12,    13,    14,    16,    17,    19,    21,    23,    25,    28,    31,    34,    37,
    41,    45,    50,    55,    60,    66,    73,    80,    88,    97,    107,   118,   130,   143,   157,   173,   190,   209,
    230,   253,   279,   307,   337,   371,   408,   449,   494,   544,   598,   658,   724,   796,   876,   963,   1060,  1166,
    1282,  1411,  1552,  1707,  1878,  2066,  2272,  2499,  2749,  3024,  3327,  3660,  4026,  4428,  4871,  5358,  5894,  6484,
    7132,  7845,  8630,  9493,  10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767};
static const s8 k_index[8] = {-1, -1, -1, -1, 2, 4, 6, 8};

XdsVoice *xds_voice(u32 obj)
{
    for (u32 at = 0; at < 2u && obj; at++, obj += 0x1Cu)
        if (rd32(obj + 0x80u) == XDS_MAGIC) {
            u32 i = rd32(obj + 0x84u);
            return i && i <= XDS_VOICES && s_v[i - 1u].obj == obj ? &s_v[i - 1u] : NULL;
        }
    return NULL;
}

void xds_format(XdsVoice *v, u32 wfx)
{
    v->tag = 1u, v->ch = 2u, v->bits = 16u, v->rate = 48000u; /* no format: the APU's own */
    if (wfx) v->tag = rd16(wfx), v->ch = rd16(wfx + 2u), v->rate = rd32(wfx + 4u), v->bits = rd16(wfx + 14u);
    if (v->ch < 1u || v->ch > 8u) v->ch = 2u;
    if (v->bits != 8u) v->bits = 16u;
    if (v->rate < 1000u || v->rate > 192000u) v->rate = 48000u;
    v->align = v->tag == 0x69u ? 36u * v->ch : v->ch * v->bits / 8u;
    v->blk_at = 0;
}

XdsVoice *xds_voice_new(u32 obj, u32 wfx, u32 data, u32 size)
{
    for (u32 i = 0; i < XDS_VOICES; i++)
        if (!s_v[i].obj) {
            XdsVoice *v = &s_v[i];
            memset(v, 0, sizeof *v);
            v->obj = obj, v->data = data, v->size = size, v->ref = 1u, v->gain = 1.0f;
            xds_format(v, wfx);
            wr32(obj + 0x84u, i + 1u);
            s_made++;
            return v;
        }
    if (!s_full++) port_log("dsound: more than %u buffers at once; the rest are silent\n", XDS_VOICES);
    return NULL;
}

void xds_voice_free(XdsVoice *v)
{
    wr32(v->obj + 0x84u, 0);
    memset(v, 0, sizeof *v);
}

static u32 frames(const XdsVoice *v)
{
    return v->tag == 0x69u ? v->size / v->align * 64u : v->size / v->align;
}

static u32 frame_bytes(const XdsVoice *v, u32 f) { return v->tag == 0x69u ? f / 64u * v->align : f * v->align; }
static u32 bytes_frame(const XdsVoice *v, u32 b) { return v->tag == 0x69u ? b / v->align * 64u : b / v->align; }

void xds_play(XdsVoice *v, int looping)
{
    if (!s_opened) {
        s_opened = 1;
        if ((s_out = audio_out_open(OUT_RATE)) != NULL) audio_out_start(s_out);
        port_log("dsound: sound output %s (48 kHz stereo)\n", s_out ? "open" : "NOT open: voices move on silently");
    }
    if (!v->playing) s_plays++;
    v->playing = 1u, v->looping = looping != 0;
}

u32 xds_cursor(const XdsVoice *v)
{
    u32 b = frame_bytes(v, (u32)(v->pos >> 32));
    return b < v->size ? b : 0;
}

u32 xds_write_cursor(const XdsVoice *v)
{
    u32 ahead = frame_bytes(v, (v->freq ? v->freq : v->rate) / 100u + (v->tag == 0x69u ? 64u : 0));
    return v->size ? (xds_cursor(v) + ahead) % v->size : 0;
}

void xds_set_cursor(XdsVoice *v, u32 bytes)
{
    v->pos = (u64)bytes_frame(v, v->size ? bytes % v->size : 0) << 32;
}

/* One Xbox ADPCM block (a channel's 4-byte header, then 4-byte words of 8 nibbles, interleaved by channel) into blk */
static void adpcm_block(XdsVoice *v, const u8 *p)
{
    u32 nch = v->ch < 2u ? v->ch : 2u;
    for (u32 ch = 0; ch < nch; ch++) {
        s32 pred = (s16)(p[4u * ch] | p[4u * ch + 1u] << 8), idx = p[4u * ch + 2u] > 88u ? 88 : p[4u * ch + 2u];
        const u8 *d = p + 4u * v->ch;
        for (u32 k = 0; k < 64u; k++) {
            u32 byte = d[(k / 8u * v->ch + ch) * 4u + k % 8u / 2u], nib = (k & 1u) ? byte >> 4 : byte & 15u;
            s32 step = k_step[idx], diff = step >> 3;
            if (nib & 4u) diff += step;
            if (nib & 2u) diff += step >> 1;
            if (nib & 1u) diff += step >> 2;
            pred += (nib & 8u) ? -diff : diff;
            pred = pred < -32768 ? -32768 : pred > 32767 ? 32767 : pred;
            idx += k_index[nib & 7u];
            idx = idx < 0 ? 0 : idx > 88 ? 88 : idx;
            v->blk[k * 2u + ch] = (s16)pred;
        }
    }
    for (u32 k = 0; nch == 1u && k < 64u; k++) v->blk[k * 2u + 1u] = v->blk[k * 2u];
}

static void frame_at(XdsVoice *v, const u8 *p, u32 f, s32 *l, s32 *r)
{
    s16 a, b;
    if (v->tag == 0x69u) {
        if (v->blk_at != f / 64u + 1u) adpcm_block(v, p + (size_t)(f / 64u) * v->align), v->blk_at = f / 64u + 1u;
        *l = v->blk[f % 64u * 2u], *r = v->blk[f % 64u * 2u + 1u];
        return;
    }
    p += (size_t)f * v->align;
    if (v->bits == 8u) {
        *l = ((s32)p[0] - 128) * 256, *r = v->ch > 1u ? ((s32)p[1] - 128) * 256 : *l;
        return;
    }
    memcpy(&a, p, 2), b = a;
    if (v->ch > 1u) memcpy(&b, p + 2, 2);
    *l = a, *r = b;
}

static void mix_voice(XdsVoice *v, u32 n)
{
    u32 total = v->align ? frames(v) : 0, ls = bytes_frame(v, v->loop_start), le = total;
    u64 step = ((u64)(v->freq ? v->freq : v->rate) << 32) / OUT_RATE;
    const u8 *p = total ? xbp_ram(v->data, v->size) : NULL;
    s32 g = (s32)(v->gain * 256.0f + 0.5f), l, r;
    if (v->looping && v->loop_len) le = ls + bytes_frame(v, v->loop_len) < total ? ls + bytes_frame(v, v->loop_len) : total;
    if (ls >= le) ls = 0;
    v->blk_at = 0; /* the title may have written the buffer since */
    for (u32 k = 0; k < n && v->playing; k++, v->pos += step) {
        if (v->pos >> 32 >= (v->looping ? le : total)) {
            if (!v->looping || le <= ls) {
                v->playing = 0, v->pos = 0;
                break;
            }
            v->pos = ((u64)ls << 32) + (v->pos - ((u64)le << 32)) % ((u64)(le - ls) << 32);
        }
        if (!p || !g) continue;
        frame_at(v, p, (u32)(v->pos >> 32), &l, &r);
        s_acc[2u * k] += l * g / 256, s_acc[2u * k + 1u] += r * g / 256;
    }
}

static void mix(u32 n)
{
    u32 live = 0;
    memset(s_acc, 0, sizeof(s32) * 2u * n);
    for (u32 i = 0; i < XDS_VOICES; i++)
        if (s_v[i].obj && s_v[i].playing) live++, mix_voice(&s_v[i], n);
    s_mixed += n;
    if (!live) {
        if (s_out && s_live) audio_out_rest(s_out);
        s_live = 0;
        return;
    }
    s_live = 1;
    for (u32 k = 0; k < n; k++) {
        u32 loud = 0;
        for (u32 c = 0; c < 2u; c++) {
            s32 x = s_acc[2u * k + c];
            x = x < -32768 ? -32768 : x > 32767 ? 32767 : x;
            s_pcm[2u * k + c] = (s16)x;
            loud = (u32)(x < 0 ? -x : x) > loud ? (u32)(x < 0 ? -x : x) : loud;
        }
        s_peak = loud > s_peak ? loud : s_peak;
        if (loud > 256u) s_loud++;
    }
    if (!s_out) return;
    if (audio_out_queued(s_out) + n * 4u <= QUEUE_MAX) audio_out_put(s_out, s_pcm, n * 4u), s_heard += n;
    else s_dropped += n;
}

void xds_pump(void)
{
    u64 now = xbp_now_ms(), due;
    if (!s_t0) {
        s_t0 = now ? now : 1u;
        return;
    }
    due = (now - s_t0) * (OUT_RATE / 1000u) - s_done;
    if (now < s_t0 || due < OUT_RATE / 200u) return; /* 5 ms at least */
    for (; due; s_done += CHUNK < due ? CHUNK : due, due -= CHUNK < due ? CHUNK : due) mix(CHUNK < due ? CHUNK : (u32)due);
}

void xds_mix_report(void)
{
    u32 missing = 0, gaps = s_out ? audio_out_gaps(s_out, &missing) : 0;
    port_log("dsound mix: %u voices made, %llu plays; %.1f s mixed, %.1f s with sound (peak %u), %.1f s heard, %.1f s not "
             "queued; output %s, %u gaps\n", s_made, s_plays, (double)s_mixed / OUT_RATE, (double)s_loud / OUT_RATE, s_peak,
             (double)s_heard / OUT_RATE, (double)s_dropped / OUT_RATE, s_out ? "open" : "none", gaps);
}
