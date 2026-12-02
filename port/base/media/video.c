/* The Core's one video interface (video.h): a record per video (who decodes it, its clip, its pictures, its ticks),
 * the events at its end and the listeners that hear them. A Core video's player is a MediaMovie (movie.c) kept with
 * its slot and used again by the next video that takes the slot, as a middleware player is used again; a game's own
 * player is only reported to (pg_video_game_*). The game's log hears every event first: one line a video. */
#include <string.h>
#include "video.h"

#define SLOTS 4u /* as movie.c's live movies */
#define LISTENERS 8u

typedef struct Video {
    u32 id;
    s32 state, why;
    int game; /* 1: the game's player decodes it */
    const PgMediaClip *clip;
    char file[96];
    u32 pictures, tick_start, tick_end;
    float rate;
    MediaMovie *m; /* a Core video's player (kept with the slot) */
    u32 held;      /* pg_video_skip_pressed: the buttons down at its last ask */
    int asked;
} Video;

static Video g_v[SLOTS];
static u32 g_next_id = 1, g_game_slot = SLOTS;
static PgVideoOpenFn g_open;
static struct {
    PgVideoListener fn;
    void *arg;
} g_listen[LISTENERS];
static const char *const WHY[] = {"?", "finished", "skipped", "failed", "stopped"};

static Video *find(u32 id)
{
    for (u32 i = 0; id && i < SLOTS; i++)
        if (g_v[i].id == id) return &g_v[i];
    return NULL;
}

static int running(const Video *v) { return v->state == PG_VIDEO_PLAYING || v->state == PG_VIDEO_PAUSED; }

/* the slot a new video takes: the lowest one not playing (a single player takes the same slot each time) */
static Video *take(const char *file, int game)
{
    Video *v = NULL;
    for (u32 i = 0; i < SLOTS && !v; i++)
        if (!running(&g_v[i]) && i != g_game_slot) v = &g_v[i];
    if (!v) return NULL;
    v->id = g_next_id++;
    v->state = PG_VIDEO_PLAYING, v->why = 0, v->game = game;
    v->clip = pg_media_find(file);
    v->pictures = 0, v->tick_start = v->tick_end = pg_media_kit.ticks();
    v->held = 0, v->asked = 0;
    v->rate = v->clip && v->clip->play_rate > 0.0f ? v->clip->play_rate : 1.0f;
    v->file[0] = 0;
    if (file) {
        size_t n = strlen(file);
        if (n >= sizeof v->file) file += n - (sizeof v->file - 1), n = sizeof v->file - 1; /* a long path's end */
        memcpy(v->file, file, n + 1);
    }
    return v;
}

static void fire(Video *v, s32 why)
{
    PgVideoEvent e;
    if (!running(v)) return;
    v->state = why == PG_VIDEO_STOPPED ? PG_VIDEO_IDLE : PG_VIDEO_ENDED;
    v->why = why;
    v->tick_end = pg_media_kit.ticks();
    e.video = v->id, e.why = why, e.clip = v->clip, e.file = v->file, e.pictures = v->pictures;
    e.tick_start = v->tick_start, e.tick_end = v->tick_end;
    pg_media_kit.log("video: %u %s (%s) %s after %u pictures, ticks %u..%u\n", v->id, v->clip ? v->clip->id : "-",
                     v->file[0] ? v->file : "unnamed", WHY[why], v->pictures, v->tick_start, v->tick_end);
    for (u32 i = 0; i < LISTENERS; i++)
        if (g_listen[i].fn) g_listen[i].fn(&e, g_listen[i].arg);
}

int pg_video_listen(PgVideoListener fn, void *arg)
{
    u32 free_at = LISTENERS;
    if (!fn) return 0;
    for (u32 i = 0; i < LISTENERS; i++) {
        if (g_listen[i].fn == fn && g_listen[i].arg == arg) return 1;
        if (!g_listen[i].fn && free_at == LISTENERS) free_at = i;
    }
    if (free_at == LISTENERS) return 0;
    g_listen[free_at].fn = fn, g_listen[free_at].arg = arg;
    return 1;
}

void pg_video_unlisten(PgVideoListener fn, void *arg)
{
    for (u32 i = 0; i < LISTENERS; i++)
        if (g_listen[i].fn == fn && g_listen[i].arg == arg) g_listen[i].fn = NULL, g_listen[i].arg = NULL;
}

void pg_video_opener(PgVideoOpenFn fn) { g_open = fn; }

u32 pg_video_play(const char *file, float rate)
{
    Video *v = take(file, 0);
    u32 size = 0;
    if (!v) {
        pg_media_kit.log("video: %s: no room (%u playing)\n", file ? file : "", SLOTS);
        return 0;
    }
    if (!v->m) v->m = media_movie_new();
    if (rate > 0.0f) v->rate = rate;
    media_movie_clip(v->m, v->clip); /* NULL: played as before the table */
    media_movie_rate(v->m, rate);
    if (v->clip)
        pg_media_kit.log("media: clip %s: rate %.2f, volume %+d (0.1 dB), loop %d, skip after %d\n", v->clip->id,
                         (double)v->rate, v->clip->volume_cb, v->clip->loop, v->clip->skip_after);
    if (!v->m || !g_open || !file || !g_open(file, v->m, &size)) {
        if (!g_open) pg_media_kit.log("video: %s: the kit has no file opener\n", file ? file : "");
        media_movie_fail(v->m); /* the game sees it end and moves on */
        fire(v, PG_VIDEO_FAILED);
        return v->id;
    }
    if (!media_movie_start(v->m, size)) {
        pg_media_kit.log("video: %s (%u bytes) could not be started\n", file, size);
        media_movie_fail(v->m);
        fire(v, PG_VIDEO_FAILED);
    }
    return v->id;
}

void pg_video_stop(u32 video)
{
    Video *v = find(video);
    if (!v) return;
    if (v->m && !v->game) {
        v->pictures = media_movie_pictures(v->m);
        /* a player the game stops after seeing it end (its last picture drawn after this tick's video step) ended
         * first: its end is heard as it was, before the stop */
        if (running(v) && media_movie_state(v->m) == MEDIA_TALK_PLAYEND)
            fire(v, media_movie_skipped(v->m) ? PG_VIDEO_SKIPPED : PG_VIDEO_FINISHED);
        media_movie_stop(v->m);
    }
    fire(v, PG_VIDEO_STOPPED);
    if (v->state == PG_VIDEO_ENDED) v->state = PG_VIDEO_IDLE; /* an ended video stopped: its picture is gone */
}

void pg_video_skip(u32 video)
{
    Video *v = find(video);
    if (!v || !running(v)) return;
    if (v->m && !v->game) media_movie_skip(v->m); /* found and fired by the next tick, as a table skip is */
    else fire(v, PG_VIDEO_SKIPPED);
}

void pg_video_pause(u32 video, int on)
{
    Video *v = find(video);
    if (!v || v->game || !running(v)) return;
    media_movie_pause(v->m, on);
    v->state = on ? PG_VIDEO_PAUSED : PG_VIDEO_PLAYING;
}

void pg_video_volume(u32 video, s32 centibels)
{
    Video *v = find(video);
    if (v && v->m && !v->game) media_movie_volume(v->m, centibels);
}

int pg_video_query(u32 video, PgVideoStatus *s)
{
    Video *v = find(video);
    memset(s, 0, sizeof *s);
    if (!v) return 0;
    s->state = v->state, s->why = v->why, s->clip = v->clip, s->rate = v->rate, s->tick_start = v->tick_start;
    s->pictures = v->m && !v->game && running(v) ? media_movie_pictures(v->m) : v->pictures;
    s->ticks = (running(v) ? pg_media_kit.ticks() : v->tick_end) - v->tick_start;
    return 1;
}

MediaMovie *pg_video_movie(u32 video)
{
    Video *v = find(video);
    return v && !v->game ? v->m : NULL;
}

void pg_video_tick(void)
{
    for (u32 i = 0; i < SLOTS; i++) {
        Video *v = &g_v[i];
        if (v->game || !v->m || !running(v)) continue;
        v->pictures = media_movie_pictures(v->m);
        if (media_movie_state(v->m) == MEDIA_TALK_PLAYEND)
            fire(v, media_movie_skipped(v->m) ? PG_VIDEO_SKIPPED : PG_VIDEO_FINISHED);
    }
}

u32 pg_video_game_begin(const char *file)
{
    Video *v;
    if (g_game_slot < SLOTS) pg_video_game_end(PG_VIDEO_STOPPED);
    if ((v = take(file, 1)) == NULL) return 0;
    g_game_slot = (u32)(v - g_v);
    return v->id;
}

void pg_video_game_picture(void)
{
    if (g_game_slot >= SLOTS && !pg_video_game_begin(NULL)) return;
    g_v[g_game_slot].pictures++;
}

void pg_video_game_end(s32 why)
{
    if (g_game_slot >= SLOTS) return;
    fire(&g_v[g_game_slot], why);
    g_game_slot = SLOTS;
}

int pg_video_skip_pressed(u32 video)
{
    Video *v = find(video);
    u32 now = 0, fresh;
    if (!v || !running(v)) return 0;
    for (int p = 0; p < HOST_PADS; p++) {
        HostPad pad;
        memset(&pad, 0, sizeof pad);
        port_pad_player(p, &pad); /* a zeroed pad for a player with no controller */
        now |= pad.buttons;
    }
    fresh = v->asked ? now & ~v->held : 0u;
    v->held = now, v->asked = 1;
    if (fresh)
        pg_media_kit.log("video: %u skip asked by buttons %x (tick %u)\n", v->id, fresh, pg_media_kit.ticks());
    return fresh != 0;
}

u32 pg_video_game_open(void) { return g_game_slot < SLOTS ? g_v[g_game_slot].id : 0u; }
