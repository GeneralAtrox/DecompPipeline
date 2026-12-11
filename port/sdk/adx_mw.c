/* Platform layer: CRI ADX (ADXT, streamed music) and Sofdec (movies).
 *
 * ADXT_StartFname reads the whole file through the kit's gdFs and plays it into the kit's mix (base/media, the Core: the
 * ADX decoder and the talk, mixed beside the AICA's voices at each vertical blank), looping as its header says, at
 * the handle's output volume (0.1 dB steps, 0 the loudest); ADXT_GetStat answers the talk's state, ADXT_Pause holds
 * it and ADXT_GetErrCode has no error to report. A game that fades music by reading the volume back
 * (ADXT_GetOutVol, then ADXT_SetOutVol a step further) sees its own steps and the fade ends. Sofdec's start-up and
 * the middleware servers do nothing. The error callback is kept and never called.
 *
 * A file the game's clip table names (game.json "media", base/media/media_clip.c) plays with that clip's rate, loop,
 * volume and skip; any other file, or every file with --media-table off (kept in the recording), plays as before.
 *
 * mwPlyCreateSofdec hands out a player that plays movies (base/media/video.h, movie.c): a game calls the player's methods
 * through its table (the handle's first word). StartFname reads the whole movie through gdFs and starts it; GetStat
 * answers playing until its last picture and sound are out, then ended; Stop and Destroy end it and take its picture
 * away; Pause and SetOutVol act on it; every other method does nothing and returns 0. The handle and the table are
 * host memory in the guest's 32-bit address space: guest code reads them as words and calls the methods as host
 * function pointers with its argument words (runtime/tx/tx_rt.c, runtime/dispatch.c). A movie of 4 MB or more is
 * read behind (runtime/disc_fill.c): StartFname returns with it coming in, and the player reads only what has come.
 *
 * Needs from the game's headers: ADXT (a handle pointer), AdxtErrFunc, MWS_PLY_INIT_SFD and the function names below
 * as the game's registry has them; and the kit's gdfs module in the game's "sdk" list. */
#include "game.h"
#include "platform.h"
#include "port_config.h"
#include "media/media.h"
#include "media/video.h"

#define GD_SECTOR 2048
#define BEHIND_SECTORS 2048 /* 4 MB: a movie this large starts while it is read in (disc_fill.c) */

#ifndef PORT_GUEST_ADXT /* gen_port.py selects the whole ADXT handle API together */
#define HANDLES 8u
#define VOLUME_DEFAULT 0 /* ADX volumes are in 0.1 dB below full, 0 the loudest */

static struct {
    int used;
    s32 volume;
    s32 recover;
    MediaTalk *talk;
} g_talks[HANDLES];
static AdxtErrFunc g_err_fn;
static void *g_err_obj;

static u32 slot(ADXT adxt)
{
    u32 i = (u32)((uintptr_t)adxt - (uintptr_t)g_talks) / sizeof g_talks[0];
    return adxt && (uintptr_t)adxt >= (uintptr_t)g_talks && i < HANDLES ? i : HANDLES;
}

ADXT ADXT_Create(s32 maxChannels, void *work, s32 workSize)
{
    (void)maxChannels;
    (void)work;
    (void)workSize;
    for (u32 i = 0; i < HANDLES; i++) {
        if (g_talks[i].used) continue;
        g_talks[i].used = 1;
        g_talks[i].volume = VOLUME_DEFAULT;
        g_talks[i].recover = 0;
        if (!g_talks[i].talk) g_talks[i].talk = media_talk_new();
        return (ADXT)(void *)&g_talks[i];
    }
    port_log("adx: no free ADXT handle\n");
    return NULL;
}

void ADXT_Destroy(ADXT adxt)
{
    u32 i = slot(adxt);
    if (i >= HANDLES) return;
    media_talk_stop(g_talks[i].talk);
    g_talks[i].used = 0;
}

void ADXT_StartFname(ADXT adxt, const char *fname)
{
    u32 i = slot(adxt);
    s32 size = 0;
    GDFS fs;
    u8 *buf;
    const AdxInfo *h;
    const PgMediaClip *clip;
    if (i >= HANDLES || !g_talks[i].talk || !fname) return;
    fs = gdFsOpen(fname, NULL);
    if (!fs) {
        media_talk_stop(g_talks[i].talk);
        port_log("adx: stream %s: no such file\n", fname);
        return;
    }
    gdFsGetFileSize(fs, &size);
    buf = size > 0 ? media_talk_load(g_talks[i].talk, (u32)(size + GD_SECTOR - 1) & ~(u32)(GD_SECTOR - 1)) : NULL;
    if (!buf || gdFsRead(fs, (size + GD_SECTOR - 1) / GD_SECTOR, buf) != 0 ||
        !media_talk_start(g_talks[i].talk, (u32)size)) {
        gdFsClose(fs);
        port_log("adx: stream %s (%d bytes) is not ADX the kit plays\n", fname, size);
        return;
    }
    gdFsClose(fs);
    media_talk_volume(g_talks[i].talk, g_talks[i].volume);
    clip = pg_media_find(fname);
    media_talk_clip(g_talks[i].talk, clip);
    if (clip)
        port_log("media: clip %s: rate %.2f, volume %+d (0.1 dB), loop %d\n", clip->id, (double)clip->play_rate,
                 clip->volume_cb, clip->loop);
    h = media_talk_info(g_talks[i].talk);
    port_log("adx: stream %s: %u Hz, %u channel(s), %u.%02u s%s (vblank %u)\n", fname, h->rate, h->channels,
             h->samples / h->rate, h->samples % h->rate * 100u / h->rate, h->loop ? ", looping" : "",
             port_vblank_count());
}

void ADXT_Stop(ADXT adxt)
{
    u32 i = slot(adxt);
    if (i < HANDLES) media_talk_stop(g_talks[i].talk);
}

/* ADXT_STAT: base/media's talk states are ADXT's numbers (STOP 0, PLAYING 3, PLAYEND 5, ERROR 6) */
s32 ADXT_GetStat(ADXT adxt)
{
    u32 i = slot(adxt);
    return i < HANDLES && g_talks[i].talk ? media_talk_state(g_talks[i].talk) : MEDIA_TALK_STOP;
}

/* sw 1 holds the stream where it is (a game's pause menu), 0 plays on from there */
void ADXT_Pause(ADXT adxt, s32 sw)
{
    u32 i = slot(adxt);
    if (i < HANDLES && g_talks[i].talk) media_talk_pause(g_talks[i].talk, sw != 0);
}

/* Never a read error: the whole file was read at the start */
s32 ADXT_GetErrCode(ADXT adxt)
{
    (void)adxt;
    return 0;
}

void ADXT_SetOutVol(ADXT adxt, s32 volume)
{
    u32 i = slot(adxt);
    if (i >= HANDLES) return;
    g_talks[i].volume = volume;
    media_talk_volume(g_talks[i].talk, volume);
}

s32 ADXT_GetOutVol(ADXT adxt)
{
    u32 i = slot(adxt);
    return i < HANDLES ? g_talks[i].volume : VOLUME_DEFAULT;
}

/* How the stream recovers from a read error; nothing reads the disc for it here. */
void ADXT_SetAutoRcvr(ADXT adxt, s32 rmode)
{
    u32 i = slot(adxt);
    if (i < HANDLES) g_talks[i].recover = rmode;
}

void ADXT_EntryErrFunc(AdxtErrFunc func, void *obj)
{
    g_err_fn = func;
    g_err_obj = obj;
}

/* The per-frame ADX server: the base's media mix advances the streams. */
void ADXT_ExecServer(void) {}
#endif

void Mw_ExecServer(void) {}

void mwPlyInitSofdec(MWS_PLY_INIT_SFD *param) { (void)param; }

#define PLY_METHODS 32u /* the slots a player table may have; Sofdec's has fewer */
/* Sofdec's player methods, by their place in the table (word index) */
#define PLY_DESTROY 5u
#define PLY_START_FNAME 6u
#define PLY_STOP 7u
#define PLY_GET_STAT 8u
#define PLY_PAUSE 10u
#define PLY_SET_OUT_VOL 11u
/* MWE_PLY_STAT: what GetStat answers */
#define PLY_STAT_STOP 0u
#define PLY_STAT_PLAYING 2u
#define PLY_STAT_PLAYEND 3u
#define PLY_STAT_ERROR 4u

static u32 g_ply_table[PLY_METHODS];
static u32 g_ply[16]; /* the handle: its table, then words a game may read; one player at a time */
static u32 g_video; /* the player's video (base/media/video.h), 0 before its first */
/* the opener's file, closed once the start has taken it (as the start always closed it after media_movie_start) */
static GDFS g_open_fs;
static DiscFill *g_open_fill;
static s32 g_open_size;

static u32 ply_nothing(u32 ply) { (void)ply; return 0; }

static u32 ply_stop(u32 ply)
{
    MediaMovie *m = pg_video_movie(g_video);
    (void)ply;
    if (m && media_movie_state(m) != MEDIA_TALK_STOP)
        port_log("sofdec: stopped after %u pictures (vblank %u)\n", media_movie_pictures(m), port_vblank_count());
    pg_video_stop(g_video);
    return 0;
}

static u32 ply_destroy(u32 ply) { return ply_stop(ply); }

/* the video interface's opener (pg_video_opener): the movie read whole through gdFs, or read behind its player when it
 * is large (disc_fill.c); the file is left open for ply_start_fname to close after the start */
static int ply_open(const char *name, MediaMovie *m, u32 *out)
{
    s32 size = 0, sectors, r;
    u8 *buf;
    DiscFill *fill = NULL;
    GDFS fs = gdFsOpen(name, NULL);
    g_open_fs = NULL, g_open_fill = NULL, g_open_size = 0;
    if (!fs) {
        port_log("sofdec: movie %s: no such file\n", name);
        return 0;
    }
    gdFsGetFileSize(fs, &size);
    sectors = (size + GD_SECTOR - 1) / GD_SECTOR;
    buf = size > 0 ? media_movie_load(m, (u32)sectors * GD_SECTOR) : NULL;
    if (buf && sectors >= BEHIND_SECTORS && (fill = disc_fill_start(gdfs_lba(fs), (u32)sectors, buf)) != NULL) {
        port_log("gdfs: read %s: %d of %d sectors at pos 0 -> %08x, behind\n", name, sectors, sectors,
                 (u32)(uintptr_t)buf);
        media_movie_behind(m, fill, disc_fill_wait_v, disc_fill_end_v);
        disc_fill_reader(fill, DISC_READER_ADX); /* the first bytes, waited for inside the start */
    }
    r = !buf ? -1 : fill ? 0 : gdFsRead(fs, sectors, buf);
    if (r != 0) {
        gdFsClose(fs);
        port_log("sofdec: movie %s (%d bytes) could not be read (%d)\n", name, size, r);
        return 0;
    }
    g_open_fs = fs, g_open_fill = fill, g_open_size = size;
    *out = (u32)size;
    return 1;
}

/* fname: the guest's address of the file name, which the host reads where the guest's RAM is mapped */
static u32 ply_start_fname(u32 ply, u32 fname)
{
    const char *name = (const char *)(uintptr_t)fname;
    PgVideoStatus st;
    ply_stop(ply);
    if (!fname) return 0;
    g_video = pg_video_play(name, 0.0f); /* the clip's rate; a failed start ends at once (the game moves on) */
    if (!g_open_fs) return 0;
    gdFsClose(g_open_fs);
    g_open_fs = NULL;
    pg_video_query(g_video, &st);
    if (st.why == PG_VIDEO_FAILED) return 0;
    disc_fill_reader(g_open_fill, DISC_READER_MOVIE);
    port_log("sofdec: movie %s: %d bytes (vblank %u)\n", name, g_open_size, port_vblank_count());
    return 0;
}

static u32 ply_get_stat(u32 ply)
{
    (void)ply;
    switch (media_movie_state(pg_video_movie(g_video))) {
    case MEDIA_TALK_PLAYING: return PLY_STAT_PLAYING;
    case MEDIA_TALK_PLAYEND: return PLY_STAT_PLAYEND;
    case MEDIA_TALK_ERROR: return PLY_STAT_ERROR;
    default: return PLY_STAT_STOP;
    }
}

static u32 ply_pause(u32 ply, u32 on)
{
    (void)ply;
    pg_video_pause(g_video, (s32)on != 0);
    return 0;
}

static u32 ply_set_out_vol(u32 ply, u32 volume)
{
    (void)ply;
    pg_video_volume(g_video, (s32)volume);
    return 0;
}

void *mwPlyCreateSofdec(void *cprm)
{
    (void)cprm;
    for (u32 i = 0; i < PLY_METHODS; i++) g_ply_table[i] = (u32)(uintptr_t)ply_nothing;
    g_ply_table[PLY_DESTROY] = (u32)(uintptr_t)ply_destroy;
    g_ply_table[PLY_START_FNAME] = (u32)(uintptr_t)ply_start_fname;
    g_ply_table[PLY_STOP] = (u32)(uintptr_t)ply_stop;
    g_ply_table[PLY_GET_STAT] = (u32)(uintptr_t)ply_get_stat;
    g_ply_table[PLY_PAUSE] = (u32)(uintptr_t)ply_pause;
    g_ply_table[PLY_SET_OUT_VOL] = (u32)(uintptr_t)ply_set_out_vol;
    g_ply[0] = (u32)(uintptr_t)g_ply_table;
    pg_video_opener(ply_open);
    port_log("sofdec: player created\n");
    return g_ply;
}
