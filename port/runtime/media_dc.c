/* The Dreamcast kit's side of the Core media library (base/media/media.h PgMediaKit): its clock is the vertical blank
 * (a vertical-blank task, port_vblank_count), its sound output the AICA's vertical-blank mix (gfx/gfx_audio.c, started
 * by audio_start; media_mix is added after the AICA's voices), its picture gfx/gfx_movie.c's YCbCr layer over the frame,
 * and its log the game's. Files reach the player through the SDK module (sdk/adx_mw.c reads them with gdFs), so
 * read is left out. */
#include "platform.h" /* port_add_vblank_task, port_vblank_count, port_log, gfx_movie_show/hide */
#include "aica.h"     /* audio_start */
#include "media/media.h"

static void dc_on_tick(PgMediaTickFn fn, void *arg) { port_add_vblank_task(fn, arg); }

const PgMediaKit pg_media_kit = {
    NULL, dc_on_tick, port_vblank_count, audio_start, gfx_movie_show, gfx_movie_hide, port_log,
};
