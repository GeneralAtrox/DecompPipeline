/* The Core media library (base/media/): decoders written from the published format descriptions (see CLEANROOM.md):
 * CRI's ADX ADPCM (streamed music and movie sound), the MPEG-1 system stream that holds a Sofdec movie (.sfd), and
 * MPEG-1 video (ISO/IEC 11172-2); the player (movie.c), the mixer (media_mix.c) and the game's clip table
 * (media_clip.c, generated from game.json "media"), and the one video interface every kit and game uses (video.h:
 * play, stop, skip, query, the events at a video's end). They know no game and no console: a console kit fills one
 * PgMediaKit (the Dreamcast's: runtime/media_dc.c), and its SDK modules (sdk/adx_mw.c) feed them a game's files.
 * A kit that does not fill it does not compile this folder (tools/build_saturn.py, the Xbox 360 kit). */
#ifndef MEDIA_H
#define MEDIA_H

#include "../base.h" /* u8 .. s64 over <stdint.h>, the base's own types; port_log, the pads, the play options */

/* What a console kit gives the Core media library: its tick, its sound output and its picture. A kit defines
 * pg_media_kit once (const); every hook is called on the game's thread. */
typedef void (*PgMediaTickFn)(void *arg);
typedef struct PgMediaKit {
    /* a file read whole into host memory (*buf from malloc): 1 if read. NULL: the kit's SDK module reads the file
     * and hands it over (the Dreamcast's adx_mw.c through gdFs) */
    int (*read)(const char *name, u8 **buf, u32 *size);
    void (*on_tick)(PgMediaTickFn fn, void *arg); /* fn at every tick of the game's clock from now on */
    u32 (*ticks)(void);                           /* the ticks so far (a Dreamcast's vertical blanks) */
    void (*audio_begin)(void);                    /* the kit's sound output mixes media_mix from now on */
    void (*show)(const u8 *y, const u8 *cb, const u8 *cr, u32 y_stride, u32 c_stride, u32 w, u32 h); /* a picture */
    void (*hide)(void);                           /* the movie's picture taken away */
    void (*log)(const char *fmt, ...);            /* the game's log */
} PgMediaKit;
extern const PgMediaKit pg_media_kit;

/* media_clip.c: a game's clips, game.json "media" (tools/media_table.py writes the table into the build's
 * port_media.c). A field left out of game.json is its default here, which plays the file as before the table. */
#define PG_LOOP_ASIS 0   /* loop as the caller (the SDK) always has */
#define PG_LOOP_OFF 1    /* never loop */
#define PG_LOOP_HEADER 2 /* the ADX header's loop points */
#define PG_LOOP_RANGE 3  /* loop_start..loop_end (samples) */
#define PG_SKIP_ENDED 0   /* a skipped clip tells the game it ended */
#define PG_SKIP_ABORTED 1 /* it tells the game it was stopped (where the SDK has such a state) */
#define PG_DECODER_CORE 0 /* this library's decoders */
#define PG_DECODER_GAME 1 /* the game's own player; the kit shows the pictures it hands over */
typedef struct PgMediaClip {
    const char *id;      /* the name in logs, replays and options */
    const char *file;    /* the disc path the game asks for; '*' matches any run of characters */
    float play_rate;     /* picture and sound together, 1 the original */
    float pitch;         /* sound pitch alone (only 1 is played so far) */
    s32 volume_cb;       /* the clip's gain in 0.1 dB (game.json volume_db x 10), on top of the game's own volume */
    s32 loop;            /* PG_LOOP_* */
    u32 loop_start, loop_end;
    s32 skip_after;      /* pictures before a skip is taken; -1: the clip cannot be skipped by the table */
    u32 skip_buttons;    /* HOST_PAD_* bits (player 1) */
    s32 skip_returns;    /* PG_SKIP_* */
    s32 decoder;         /* PG_DECODER_*: who decodes it */
} PgMediaClip;
extern const PgMediaClip pg_media_clips[]; /* generated; pg_media_clip_count entries */
extern const u32 pg_media_clip_count;
/* The clip for the file the game asks for, or NULL: none, or --media-table off (kept in the recording, read once,
 * at the first file a game with clips asks for; on by default). NULL means the caller plays it exactly as before the table. */
const PgMediaClip *pg_media_find(const char *file);
s32 pg_media_clip_gain(const PgMediaClip *c); /* the clip's volume as a 1.15 factor (may be above 1.0: 32768) */
u32 pg_media_skip_wanted(const PgMediaClip *c, u32 pictures, u32 *held); /* 1: a skip button newly down (player 1) */

/* adx.c: a whole ADX stream in memory (a file, or what has arrived of a movie's sound so far) */
typedef struct AdxInfo {
    u32 data;        /* the first frame's byte offset */
    u32 channels;    /* 1 or 2 */
    u32 rate;        /* samples a second */
    u32 samples;     /* per channel */
    u32 loop;        /* 1: the header loops loop_start..loop_end (samples) */
    u32 loop_start, loop_end;
    s32 c1, c2;      /* the prediction coefficients, 4.12 fixed point */
} AdxInfo;

typedef struct AdxStream {
    AdxInfo h;
    const u8 *buf;   /* the file's bytes from offset 0 */
    u32 size;        /* bytes there so far */
    u32 done;        /* 1: size is the whole stream (else more may come) */
    u32 pos;         /* the next sample to hand out */
    u32 loops;       /* 1: loop as the header says (ADXT's loop flag) */
    u32 loop_count;  /* loops taken */
    u32 decoded;     /* the frame whose samples pcm holds, +1 (0: none) */
    s32 hist[2][2];  /* per channel: the last two samples */
    s16 pcm[2][32];
} AdxStream;

#define ADX_FRAME_SAMPLES 32u
int adx_parse(const u8 *p, u32 n, AdxInfo *h); /* 1 if p starts an ADX header this decoder plays */
void adx_coefs(u32 cutoff, u32 rate, s32 *c1, s32 *c2);
void adx_frame(const u8 *in, s16 out[32], s32 hist[2], s32 c1, s32 c2); /* one channel's 18-byte frame */
void adx_open(AdxStream *s, const u8 *buf, u32 size, u32 done); /* after adx_parse(buf) filled s->h */
/* Up to n interleaved stereo frames (mono doubled) from the position; fewer at the end or where the bytes have not
 * arrived yet. */
u32 adx_read(AdxStream *s, s16 *out, u32 n);
int adx_ended(const AdxStream *s); /* every sample handed out (a looping stream never ends) */
void adx_clip_loop(AdxStream *s, const PgMediaClip *c); /* the clip's loop (PG_LOOP_ASIS: s as it is) */

/* media_mix.c: sound sources mixed into the kit's output at its 44,100 Hz (on the Dreamcast after the AICA's voices) */
typedef u32 (*MediaPullFn)(void *ctx, s16 *stereo, u32 frames); /* frames given (the rest is silence) */
void media_add(MediaPullFn fn, void *ctx); /* once per ctx; media_remove(ctx) takes it out */
void media_remove(void *ctx);
void media_mix(s16 *stereo, u32 frames);   /* adds each source, saturating */
s32 media_gain(s32 centibels);             /* ADX/Sofdec volume (0.1 dB steps, 0 full, -960 silent) as 1.15 */

/* A talk: one ADX file played into the mix, as CRI's ADXT plays it. Its states are ADXT's numbers. */
#define MEDIA_TALK_STOP 0
#define MEDIA_TALK_PLAYING 3
#define MEDIA_TALK_PLAYEND 5
#define MEDIA_TALK_ERROR 6
typedef struct MediaTalk MediaTalk;
MediaTalk *media_talk_new(void);
void media_talk_free(MediaTalk *t);
u8 *media_talk_load(MediaTalk *t, u32 size); /* stops it; the buffer to read the file into (NULL: no memory) */
int media_talk_start(MediaTalk *t, u32 size); /* plays the file loaded; 0 if it is not ADX this decoder plays */
void media_talk_clip(MediaTalk *t, const PgMediaClip *c); /* after a start: the clip's rate, loop and volume */
void media_talk_stop(MediaTalk *t);
void media_talk_volume(MediaTalk *t, s32 centibels);
void media_talk_pause(MediaTalk *t, int on);
void media_talk_loop(MediaTalk *t, int on); /* ADXT's loop flag (on by default) */
s32 media_talk_state(const MediaTalk *t);
const AdxInfo *media_talk_info(const MediaTalk *t);
u32 media_talk_pos(const MediaTalk *t);   /* samples played */
u32 media_talk_loops(const MediaTalk *t); /* loops taken */

/* movie.c: a Sofdec movie (read whole into host memory) shown and heard; states as a talk's */
typedef struct MediaMovie MediaMovie;
MediaMovie *media_movie_new(void);
void media_movie_free(MediaMovie *m);
u8 *media_movie_load(MediaMovie *m, u32 size); /* stops it; the buffer to read the file into (NULL: no memory) */
void media_movie_clip(MediaMovie *m, const PgMediaClip *c); /* before a start: its clip (NULL: none) */
void media_movie_rate(MediaMovie *m, float rate); /* before a start: its rate (0: the clip's, or 1) */
void media_movie_skip(MediaMovie *m); /* ended now as a skip asked for by the game or the Core (video.h) */
int media_movie_start(MediaMovie *m, u32 size); /* plays the file loaded; 0: none, or no room for another movie */
void media_movie_stop(MediaMovie *m); /* and takes its picture away */
void media_movie_fail(MediaMovie *m); /* a movie that could not start: it has ended */
void media_movie_volume(MediaMovie *m, s32 centibels);
void media_movie_pause(MediaMovie *m, int on);
s32 media_movie_state(const MediaMovie *m);
u32 media_movie_pictures(const MediaMovie *m); /* pictures shown so far */
int media_movie_skipped(const MediaMovie *m);  /* PG_SKIP_* + 1 when its clip's skip ended it, else 0 */
void media_movie_frame(void); /* the renderer draws a frame: each movie's picture due now */
/* The file loaded is still coming in (runtime/disc_fill.c): before start, after load. The movie reads none of it
 * before wait(fill, bytes) says its first bytes are in, and calls end(fill) before it lets the file go. */
void media_movie_behind(MediaMovie *m, void *fill, int (*wait)(void *fill, u32 bytes), void (*end)(void *fill));

#endif
