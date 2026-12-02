/* The Core's one video interface (base/media/video.c), the same on every console: a game, or the console kit standing
 * in for the game's movie middleware, says which video to play and how fast; the Core plays it; when it ends, every
 * listener hears why, once.
 *
 *  - pg_video_play(file, rate): a video the Core decodes (today Sofdec: MPEG-1 + ADX, movie.c). The file is the disc
 *    path the game asks for; its clip in game.json "media" (media_clip.c) supplies rate, volume, loop and skip; rate
 *    0 takes the clip's (1 without one), any other value overrides it. The file is opened by the opener the kit's
 *    file layer registers (pg_video_opener; the Dreamcast's is sdk/adx_mw.c's, gdFs with read-behind).
 *  - pg_video_game_begin / _picture / _end: a video the game's own player decodes (decoder "game": e.g. a
 *    TrueMotion 2X movie); the kit reports its life so the same events and queries cover it.
 *  - Events: PG_VIDEO_FINISHED, _SKIPPED, _FAILED, _STOPPED. Listeners (pg_video_listen) are called on the game's
 *    thread. A Core video's end fires at the end of the Core media tick that follows it (movie.c's tick, a
 *    Dreamcast's vertical blank), after that tick's picture step; a failed start fires inside pg_video_play; a stop
 *    inside pg_video_stop; a game's own video inside pg_video_game_end, the game's call. All of these points are fixed
 *    in the game's own time, so a replay hears the same events at the same ticks. Listeners only observe: what the
 *    game does next is the game's (or its data's); a listener that changes play goes through port_play_option.
 *
 * Ids are small positive numbers never reused in a run (0: none). */
#ifndef PG_VIDEO_H
#define PG_VIDEO_H

#include "media.h"

#define PG_VIDEO_FINISHED 1 /* its last picture shown and its sound played out */
#define PG_VIDEO_SKIPPED 2  /* a skip: the clip's skip buttons, or pg_video_skip */
#define PG_VIDEO_FAILED 3   /* it could not start (no such file, not a format the decoder plays, no room) */
#define PG_VIDEO_STOPPED 4  /* the game stopped it before its end (pg_video_stop) */

#define PG_VIDEO_IDLE 0     /* states: no such video, or stopped */
#define PG_VIDEO_PLAYING 1
#define PG_VIDEO_PAUSED 2
#define PG_VIDEO_ENDED 3

typedef struct PgVideoEvent {
    u32 video;                /* its id */
    s32 why;                  /* PG_VIDEO_FINISHED .. STOPPED */
    const PgMediaClip *clip;  /* its clip in the game's table, or NULL */
    const char *file;         /* the file the game named ("" when the game's player named none) */
    u32 pictures;             /* pictures shown */
    u32 tick_start, tick_end; /* the kit's clock (pg_media_kit.ticks) at its start and at its end */
} PgVideoEvent;
typedef void (*PgVideoListener)(const PgVideoEvent *e, void *arg);
int pg_video_listen(PgVideoListener fn, void *arg); /* 1: listening (at most 8; the same fn and arg once) */
void pg_video_unlisten(PgVideoListener fn, void *arg);

typedef struct PgVideoStatus {
    s32 state;                /* PG_VIDEO_IDLE .. ENDED */
    s32 why;                  /* once ended or stopped: PG_VIDEO_FINISHED .. STOPPED, else 0 */
    u32 pictures;
    u32 tick_start;
    u32 ticks;                /* ticks since its start (to its end, once ended) */
    float rate;               /* the rate it plays at */
    const PgMediaClip *clip;
} PgVideoStatus;

/* the kit's file layer: the file read into m (media_movie_load, and media_movie_behind for a file still coming in);
 * *size its length. 0: no such file or a read error (the opener logs which). */
typedef int (*PgVideoOpenFn)(const char *file, MediaMovie *m, u32 *size);
void pg_video_opener(PgVideoOpenFn fn);

u32 pg_video_play(const char *file, float rate); /* its id (a failed start: an ended video, FAILED); 0: no room */
void pg_video_stop(u32 video);         /* stopped where it is, its picture taken away (STOPPED if it was playing) */
void pg_video_skip(u32 video);         /* ended now as a skip (SKIPPED): the game sees it end */
void pg_video_pause(u32 video, int on);
void pg_video_volume(u32 video, s32 centibels); /* the game's volume (0.1 dB, 0 full); the clip's applies on top */
int pg_video_query(u32 video, PgVideoStatus *s); /* 0: no such video (s says IDLE) */
MediaMovie *pg_video_movie(u32 video); /* a Core video's player, for an SDK's own states (adx_mw.c's GetStat) */

u32 pg_video_game_begin(const char *file); /* the game's player starts a video (one still open ends STOPPED) */
void pg_video_game_picture(void);          /* it hands over a picture (begins an unnamed video if none is open) */
void pg_video_game_end(s32 why);           /* it ends the open one */

/* Any button skips a skippable movie, in every game (the user, 2026-11-14): 1 when a button of any player's pad is
 * newly down since the last ask during this video (the frame's pad read, the recording's in a replay). The first ask
 * of a video only notes what is held, so a button held from before it does not skip it. Whether a movie can be
 * skipped at all stays the game's: only the game's own skip check asks (a movie the original never lets go asks
 * nothing). */
int pg_video_skip_pressed(u32 video);
u32 pg_video_game_open(void); /* the game's own player's open video, or 0 */

void pg_video_tick(void); /* movie.c's tick, after its picture step: the Core videos that ended, fired */

#endif
