/* A movie played as a middleware player plays it: the file (a Sofdec MPEG-1 system stream, in host memory) is
 * demultiplexed a little ahead of the picture, its ADX sound goes into the kit's mix (media_mix) and the sound's
 * clock picks each picture: at each tick of the kit's clock (pg_media_kit.on_tick: a Dreamcast's vertical blank) the
 * video is decoded up to the frame whose time the sound has reached, and that frame is handed to the kit
 * (pg_media_kit.show: the Dreamcast's gfx/gfx_movie.c). A movie without sound runs on the ticks (60 a second). The
 * movie ends when its last picture has been shown and its sound has played out. A file still coming in
 * (media_movie_behind) is read only as far as its fill has reached: demux waits for it. A clip from the game's table
 * (media_movie_clip) may change its rate (sound stepped faster or slower, the pictures following it), its sound's loop
 * and volume, and let player 1 skip it; without one it plays as it always has. */
#include <stdlib.h>
#include <string.h>
#include "media.h"
#include "sfd.h"
#include "video.h"

#define CHUNK (256u * 1024u)    /* file bytes demultiplexed at a time */
#define AHEAD_FRAMES (44100u / 2u) /* sound kept demultiplexed ahead of the clock: half a second */
#define MAX_DECODES 4u          /* pictures decoded in one vertical blank at most (catching up) */

struct MediaMovie {
    u8 *file;         /* the whole file, read in by the caller (media_movie_load) */
    void *fill;       /* the file still coming in, or NULL (media_movie_behind) */
    int (*fill_wait)(void *fill, u32 bytes);
    void (*fill_end)(void *fill);
    u32 size, fpos;
    SfdDemux d;
    Mpv v;
    int have_seq;
    AdxStream a;
    int have_sound, sound_done;
    u32 played;       /* sound frames handed to the mix */
    u32 vblanks;      /* since the start (the clock without sound) */
    u32 shown;        /* pictures handed out by the decoder */
    int video_done;   /* the last picture has been shown */
    s32 state, gain, paused;
    const PgMediaClip *clip; /* the game's table's settings, or NULL */
    float rate_want;         /* media_movie_rate: the caller's rate, 0 the clip's */
    float rate;              /* the rate it plays at (1: the original) */
    s32 clip_gain;           /* 1.15 */
    u32 step, frac;          /* the clip's rate: source frames a mixed frame, 16.16 */
    s16 last[2];
    u32 skip_held;           /* skip buttons already down */
    int skipped;             /* PG_SKIP_* + 1 once skipped */
};

static MediaMovie *g_live[4];
static int g_task;

static void demux(MediaMovie *m)
{
    u32 n = m->size - m->fpos > CHUNK ? CHUNK : m->size - m->fpos;
    int eof = m->fpos + n >= m->size;
    if (m->d.ended) return;
    if (m->fill && !m->fill_wait(m->fill, m->fpos + n)) { /* a read error: the movie ends where the file did */
        pg_media_kit.log("movie: the file stops at %u of %u bytes (a read error)\n", m->fpos, m->size);
        m->size = m->fpos, n = 0, eof = 1;
    }
    m->fpos += sfd_parse(&m->d, m->file + m->fpos, n, eof);
    if (eof && m->fpos >= m->size) m->d.ended = 1;
    if (!m->have_sound && adx_parse(m->d.audio, m->d.alen, &m->a.h)) {
        adx_open(&m->a, m->d.audio, m->d.alen, 0);
        m->a.loops = 0;
        adx_clip_loop(&m->a, m->clip);
        m->have_sound = 1;
    }
    if (m->have_sound) {
        m->a.buf = m->d.audio; /* sfd_parse may have moved it */
        m->a.size = m->d.alen;
        m->a.done = m->d.ended;
    }
}

/* pull with a clip: the sound stepped at its rate (nearest sample), scaled by the game's volume and then the clip's */
static u32 pull_clip(MediaMovie *m, s16 *out, u32 frames)
{
    u32 got = 0;
    if (m->step == 0x10000u) {
        got = adx_read(&m->a, out, frames);
        m->played += got;
    } else
        for (; got < frames; got++) {
            for (; m->frac >= 0x10000u; m->frac -= 0x10000u) {
                if (!adx_read(&m->a, m->last, 1)) break;
                m->played++;
            }
            if (m->frac >= 0x10000u) break;
            out[2 * got] = m->last[0], out[2 * got + 1] = m->last[1];
            m->frac += m->step;
        }
    for (u32 k = 0; k < 2u * got; k++) {
        s32 v = (s32)(((s64)(out[k] * m->gain >> 15) * m->clip_gain) >> 15);
        out[k] = (s16)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
    }
    if (got < frames && m->a.done && adx_ended(&m->a)) m->sound_done = 1;
    return got;
}

static u32 pull(void *ctx, s16 *out, u32 frames)
{
    MediaMovie *m = ctx;
    u32 got;
    if (m->state != MEDIA_TALK_PLAYING || m->paused || !m->have_sound || m->sound_done) return 0;
    if (m->clip || m->step != 0x10000u) return pull_clip(m, out, frames); /* a clip, or a caller's rate */
    got = adx_read(&m->a, out, frames);
    for (u32 k = 0; k < 2u * got; k++) out[k] = (s16)(out[k] * m->gain >> 15);
    m->played += got;
    if (got < frames && m->a.done && adx_ended(&m->a)) m->sound_done = 1;
    return got;
}

static void show(const Mpv *v, const MpvFrame *f)
{
    pg_media_kit.show(f->y, f->cb, f->cr, v->mb_w * 16u, v->mb_w * 8u, v->width, v->height);
}

/* the picture the clock has reached: frame index = seconds x frame rate */
static u32 due(const MediaMovie *m)
{
    u64 num = m->v.rate_num ? m->v.rate_num : 30u, den = m->v.rate_den ? m->v.rate_den : 1u;
    if (m->have_sound && !m->sound_done) return (u32)((u64)m->played * num / (den * m->a.h.rate));
    if (m->have_sound) return (u32)-1; /* the sound has played out: the rest of the pictures at once */
    if (m->rate > 0.0f && m->rate != 1.0f)
        return (u32)((u64)((double)m->vblanks * m->rate) * num / (den * 60u));
    return (u32)((u64)m->vblanks * num / (den * 60u));
}

/* the file demultiplexed far enough ahead for the sound */
static void feed(MediaMovie *m)
{
    m->vblanks++;
    while (!m->d.ended && (!m->have_sound || m->d.alen < m->a.h.data + (m->played + AHEAD_FRAMES) / 32u * 18u *
                                                             m->a.h.channels))
        demux(m);
}

/* the pictures decoded up to the one due now, the last of them shown; and the end */
static void pictures(MediaMovie *m)
{
    u32 st, sz, decodes = 0;
    const MpvFrame *f, *last = NULL;
    while (!m->video_done && m->shown <= due(m) && decodes < MAX_DECODES) {
        if (!sfd_unit(&m->d, &st, &sz)) {
            if (!m->d.ended) {
                demux(m);
                continue;
            }
            if ((f = mpv_flush(&m->v)) != NULL) last = f, m->shown++;
            m->video_done = 1;
            break;
        }
        const u8 *u = m->d.video + st;
        if (u[3] == 0xb3) m->have_seq = mpv_sequence(&m->v, u, sz);
        else if (u[3] == 0x00 && m->have_seq) {
            decodes++;
            if ((f = mpv_decode(&m->v, u, sz)) != NULL) last = f, m->shown++;
        }
        sfd_compact(&m->d);
    }
    if (last) show(&m->v, last);
    if (m->video_done && (!m->have_sound || m->sound_done)) {
        m->state = MEDIA_TALK_PLAYEND;
        pg_media_kit.log("movie: ended: %u pictures, %u.%02u s of sound (vblank %u)\n", m->shown,
                 m->have_sound ? m->played / m->a.h.rate : 0u,
                 m->have_sound ? m->played % m->a.h.rate * 100u / m->a.h.rate : 0u, pg_media_kit.ticks());
    }
}

static int live(const MediaMovie *m) { return m && m->state == MEDIA_TALK_PLAYING && !m->paused; }

/* The picture is picked when the frame is drawn (media_movie_frame, from the renderer), so the frame shows the
 * picture of the sound heard then; a game that draws no frames while its movie plays gets them at the vertical
 * blanks. */
static u32 g_drawn_at;

static void tick(void *arg)
{
    int drawing = pg_media_kit.ticks() - g_drawn_at <= 4u;
    (void)arg;
    for (u32 i = 0; i < 4u; i++) {
        MediaMovie *m = g_live[i];
        if (live(m) && m->clip && pg_media_skip_wanted(m->clip, m->shown, &m->skip_held)) {
            m->state = MEDIA_TALK_PLAYEND; /* the game sees it end; its sound stops and its picture goes */
            m->skipped = m->clip->skip_returns + 1;
            pg_media_kit.hide();
            pg_media_kit.log("movie: %s skipped after %u pictures (vblank %u)\n", m->clip->id, m->shown,
                             pg_media_kit.ticks());
        }
        if (live(m)) {
            feed(m);
            if (!drawing) pictures(m);
        }
    }
    pg_video_tick(); /* the videos that ended in this tick: their events, after the picture step */
}

void media_movie_frame(void)
{
    g_drawn_at = pg_media_kit.ticks();
    for (u32 i = 0; i < 4u; i++)
        if (live(g_live[i])) pictures(g_live[i]);
}

/* the fill stopped before the file is let go: nothing writes to it after */
static void let_go(MediaMovie *m)
{
    if (m->fill) m->fill_end(m->fill);
    m->fill = NULL;
    free(m->file);
    m->file = NULL;
}

static void drop(MediaMovie *m)
{
    for (u32 i = 0; i < 4u; i++)
        if (g_live[i] == m) g_live[i] = NULL;
    media_remove(m);
    sfd_free(&m->d);
    mpv_free(&m->v);
    if (m->state == MEDIA_TALK_PLAYING || m->state == MEDIA_TALK_PLAYEND) pg_media_kit.hide();
}

MediaMovie *media_movie_new(void)
{
    MediaMovie *m = calloc(1, sizeof *m);
    if (m) m->gain = 32768;
    return m;
}

u8 *media_movie_load(MediaMovie *m, u32 size)
{
    if (!m) return NULL;
    media_movie_stop(m);
    let_go(m);
    m->file = malloc(size ? size : 1u);
    return m->file;
}

int media_movie_start(MediaMovie *m, u32 size)
{
    s32 gain;
    u8 *file;
    void *fill;
    int (*fill_wait)(void *fill, u32 bytes);
    void (*fill_end)(void *fill);
    const PgMediaClip *clip;
    float rate_want;
    u32 i;
    if (!m || !m->file) return 0;
    gain = m->gain;
    file = m->file;
    fill = m->fill, fill_wait = m->fill_wait, fill_end = m->fill_end;
    clip = m->clip;
    rate_want = m->rate_want;
    media_movie_stop(m);
    memset(m, 0, sizeof *m);
    m->gain = gain;
    m->file = file;
    m->fill = fill, m->fill_wait = fill_wait, m->fill_end = fill_end;
    m->clip = clip;
    m->clip_gain = pg_media_clip_gain(clip);
    m->rate_want = rate_want;
    m->rate = rate_want > 0.0f ? rate_want : clip && clip->play_rate > 0.0f ? clip->play_rate : 1.0f;
    m->step = m->rate != 1.0f ? (u32)(65536.0 * m->rate + 0.5) : 0x10000u;
    m->frac = 0x10000u;
    m->size = size;
    for (i = 0; i < 4u && g_live[i]; i++) {}
    if (i == 4u) return 0;
    m->state = MEDIA_TALK_PLAYING;
    g_live[i] = m;
    if (!g_task) pg_media_kit.on_tick(tick, NULL), g_task = 1;
    demux(m);
    media_add(pull, m);
    return 1;
}

void media_movie_stop(MediaMovie *m)
{
    if (!m || m->state == MEDIA_TALK_STOP) return;
    drop(m);
    m->state = MEDIA_TALK_STOP;
    let_go(m); /* a movie's file is large: not kept for the next */
}

void media_movie_free(MediaMovie *m)
{
    media_movie_stop(m);
    if (m) let_go(m);
    free(m);
}

void media_movie_fail(MediaMovie *m)
{
    media_movie_stop(m);
    if (m) let_go(m), m->state = MEDIA_TALK_PLAYEND;
}

void media_movie_behind(MediaMovie *m, void *fill, int (*wait)(void *fill, u32 bytes), void (*end)(void *fill))
{
    if (!m || !fill) return;
    m->fill = fill, m->fill_wait = wait, m->fill_end = end;
}

void media_movie_volume(MediaMovie *m, s32 centibels) { if (m) m->gain = media_gain(centibels); }
void media_movie_pause(MediaMovie *m, int on) { if (m) m->paused = on != 0; }
s32 media_movie_state(const MediaMovie *m) { return m ? m->state : MEDIA_TALK_STOP; }
u32 media_movie_pictures(const MediaMovie *m) { return m ? m->shown : 0u; }
void media_movie_clip(MediaMovie *m, const PgMediaClip *c) { if (m) m->clip = c; }
int media_movie_skipped(const MediaMovie *m) { return m ? m->skipped : 0; }
void media_movie_rate(MediaMovie *m, float rate) { if (m) m->rate_want = rate > 0.0f ? rate : 0.0f; }

void media_movie_skip(MediaMovie *m)
{
    if (!m || m->state != MEDIA_TALK_PLAYING) return;
    m->state = MEDIA_TALK_PLAYEND; /* as a skip by the clip's buttons: the game sees it end, its picture goes */
    m->skipped = PG_SKIP_ENDED + 1;
    pg_media_kit.hide();
    pg_media_kit.log("movie: skipped after %u pictures (vblank %u)\n", m->shown, pg_media_kit.ticks());
}
