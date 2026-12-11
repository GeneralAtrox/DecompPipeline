/* Platform layer: the host services that SDK replacements (the kit's sdk/ modules and a game's own sources) use.
 * Those files include game.h, so they include no CRT or Windows header (game.h declares the CRT functions the game
 * links); runtime/host.c does the host calls. */
#ifndef PLATFORM_H
#define PLATFORM_H

#include "rd_rt.h"
#include "port_config.h" /* generated from game.json */
#include "base.h"      /* the port base: log, clock, args, saves, pads (base/base.h) */
#include "console.h"   /* what this kit supplies the base */

/* host.c: the clock, args and saves are the base's (base.h) */
/* base/present.c: a frame wider or taller than 4:3 (--aspect fit|4:3|16:9|21:9|W:H; game.json "widescreen": a play run
 * follows the window's shape): the 640x480 screen is its middle, so 2D stays 4:3. port_widescreen is the frame's width over
 * the screen's, port_tallscreen its height over the screen's (each 1 at 4:3, otherwise one of them is above 1): a game
 * that supports it widens its culling by them, horizontally and vertically. port_shape_chosen is 0 only in a check at its
 * original 4:3 (not --aspect, the menu or a play run following the window): a picture upgrade that also applies to a
 * chosen 4:3, where the two above are 1, asks it. */
f32 port_widescreen(void);
/* runtime/gfx/gfx_movie.c: a movie the game decodes itself, its picture drawn by the kit in place of the textured quad
 * it would draw through the emulated renderer. port_movie_native: ask as each movie starts (--movie-native on|off|
 * always; kept in the recording). port_movie_show_yuv422: each decoded picture, the YUV422 bytes the game would load
 * into texture memory (stride bytes a row), converted as the renderer converts them; shown until port_movie_hide. */
int port_movie_native(void);
int port_movie_open(const char *file); /* port_movie_native, with the movie's game.json "media" clip in the log */
void port_movie_end(int skipped); /* the game's player ended its movie (1: skipped): the video interface's event */
int port_movie_skip_pressed(void); /* the game's own skip check: any button newly down (base/media/video.h) */
/* gfx/gfx_movie.c: a movie frame (planes Y, Cb, Cr; chroma at half size) drawn over the picture from now on, and taken
 * away: the Core media player's picture (base/media, through runtime/media_dc.c) */
void gfx_movie_show(const u8 *y, const u8 *cb, const u8 *cr, u32 y_stride, u32 c_stride, u32 w, u32 h);
void gfx_movie_hide(void);
void port_movie_show_yuv422(const void *pixels, u32 w, u32 h, u32 stride);
void port_movie_hide(void);
f32 port_tallscreen(void);
/* base/present.c, for game.json "wide_cull" (gen_port's WideCull_ wrappers): a renderer that drops what falls outside
 * the viewport (four floats W, H, X, Y at guest address viewport) sees it grown by the frame's share for one call when
 * it is centred on the 640x480 screen (the full screen, a wipe) and the frame is not 4:3. begin returns 1 if it
 * widened them (saved holds the four); end puts them back. A view off centre, a nested call or a 4:3 frame is left
 * alone. */
int port_wide_cull_begin(u32 viewport, f32 saved[4]);
void port_wide_cull_end(u32 viewport, const f32 saved[4]);
/* pvr/pvr_parts.c: game.json part_draw's wrapper brackets each call of the game's per-part 3D draw */
/* live: each TA list's write position now (PVRX order), from game.json part_draw.lists; NULL for the SDK's */
void port_part_begin(const void *obj, const void *part, u32 stamp_at, u32 world_at, const u32 *live);
void port_part_end(const u32 *live);
int port_shape_chosen(void);
/* pvr_state.c: the next render draws over the frame as it is: no background clear and the bars left as the frame's
 * earlier renders set them; no in-between frame is blended from it (a co-op overlay over views in their own renders) */
void port_render_keep_frame(void);
void port_read_whole_frame(int on); /* pvr_read.c: while on, reading the frame buffer gives the whole frame, squeezed to the size read, not the 640x480 screen in its middle */
#define PORT_VBLANK_HZ 60u
void port_wait_vblank(void); /* waits for the next vertical blank (the host clock at 60 Hz) and counts it */
typedef void (*PortVblankFn)(void *arg);
void port_set_vblank_hook(PortVblankFn fn, void *arg); /* called at each vertical blank, like an interrupt */
/* The time through the current vertical blank, 0..65536 (65536: it is over, the next one is due). look: the game
 * looks at a clock (a sound chip's position), which under --fixed-clock moves the virtual time as host_ticks does. */
u32 port_vblank_phase(int look);
int port_clock_nap(u32 polls); /* host.c: a game polling a clock in a loop sleeps up to 2 ms after a burst of polls (real clock only); 1 if it slept */
void port_spin_word(u32 addr); /* tx/tx_rt.c: a word the game spins on until an interrupt changes it */
/* dc_wait.c, the nativiser's wait_loops (port/tools/nativiser_wait_flow.py): after a pass of a wait loop that goes round
 * again, the values its exit tests read; 64 unchanged passes within one vertical blank wait for the next */
void dc_wait_pass(u32 fn, u32 loop, const u32 *v, u32 n);
void dc_wait_report(void);          /* at exit: "wait loops:" and a line per loop */
void dc_wait_option(const char *v); /* --wait-loops wait (default) | off: every pass runs, the counts still logged */
void port_tx_sound_poll(int on); /* tx/tx_spin.c: on, a sound-RAM word read twice in a row lets the ARM7 run */
/* tx/tx_rt.c: runs before(target, arg) before and after(target, arg) after each call to guest address addr that goes
 * through translator C's tc_call (any function, translated or not; whatever unit's code that is; either hook may be
 * NULL; up to 32 hooks; addr 0: every call). For a game that changes what a function reads for the length of one call (a flag word, say)
 * and puts it back, or that notes a call happened. A call the translator made direct, inside one function, is not seen. */
typedef void (*PortCallHookFn)(u32 target, void *arg);
void port_hook_call(u32 addr, PortCallHookFn before, PortCallHookFn after, void *arg);
/* From a before hook: this one call does not happen; it returns 0 and the after hooks still run. Registers the callee would
 * have kept stay as they are. The next call made takes it, so a hook that makes calls of its own says so last. For a screen a
 * game draws itself part of the time. */
void port_hook_skip_call(void);
void port_add_vblank_task(PortVblankFn fn, void *arg); /* also called at each vertical blank, after the hook
                                                         * (a library's server, such as the memory cards') */
/* host.c: nonzero while the blank's hook and tasks run (the console's vertical blank interrupt handler, as the kit calls
 * it). A wait for the next blank from there nests one blank inside another: the tasks after it (the sound mix) wait. */
int port_in_vblank_task(void);

/* frame_extra.c: in-between frames (--present interp). The simulation keeps the original tick; while a frame the
 * game rendered waits for its vertical blank, the game's draw function draws more frames, which are shown and then
 * undone (guest RAM and the registered host state go back to what the tick left). alpha: the time through the
 * tick, 0..1, for the game's blending. ready: asked once per rendered frame, whether extra frames may follow it. */
typedef int (*PortExtraDrawFn)(f32 alpha); /* 1 if it showed a frame */
typedef int (*PortExtraReadyFn)(void);
void port_set_extra_draw(PortExtraDrawFn draw, PortExtraReadyFn ready);
/* --interp-scene: a game with no draw function still gets in-between frames, from the scene before this one: the
 * renderer (pvr/pvr_blend.c) blends this scene's vertices toward where they were a tick ago. Nothing runs of the
 * game, so nothing is undone. extra_scene: it is on (the renderer keeps the old scene); pvr_blend_draw draws and shows
 * one at alpha; pvr_blend_ready: whether one can be drawn now. extra_scene_mode: --interp-scene for the menu, 0 off,
 * 1 on, 2 only; -1 when the game's own draw function makes them. */
int extra_scene(void);
int extra_scene_mode(void);
int pvr_blend_draw(f32 alpha);
int pvr_blend_ready(void);
void gfx_movie_lay_frame(void); /* gfx/gfx_present.c: a movie's picture on a rendered frame */
/* frame_copy.c: guest RAM copied in slices by helper threads (--interp-copy-threads) */
void extra_copy_init(void);
void extra_copy_ram(u8 *dst, const u8 *src);
void extra_copy_threads(u32 threads);
u32 extra_copy_thread_count(void);
/* --present-thread: in-between frames of a blended scene are drawn and shown by a thread of their own, so a tick takes no
 * time from them. hold: none until the next go; the renderer and gfx_present call it, holding gfx_lock, while the frame
 * target has a frame not yet counted or shown. go: from a vertical blank's wait: they may go on; returns whether that
 * thread is running. */
void port_extra_thread_hold(void);
void port_extra_thread_early(int on);  /* --present-thread on: hold does nothing, and rendered starts them */
void port_extra_thread_rendered(void); /* the renderer, holding gfx_lock, at a render's end */
void port_extra_thread_counted(void);  /* gfx_frame_done: the frame is counted; the thread wakes */
u64 port_extra_thread_period(void);    /* --present-thread on: microseconds between the last two renders' ends, 0 unknown */
int port_extra_thread_is_early(void);
void port_extra_shown(void);           /* gfx_present, holding gfx_lock: a frame was shown by the tick */
int gfx_capture_asked(void);           /* a dump of the frame target is asked for */
int port_extra_thread_go(void);
void port_extra_thread_own(int wanted); /* a game's own draw function: the thread shows the last frame again */
void port_extra_thread_shown(void);     /* gfx_show, holding gfx_lock */
int port_extra_thread_reshow(u64 now_us, u32 fps, u32 *count);
void gfx_lock_on(void); /* base/present.h */
void gfx_lock(void);
void gfx_unlock(void);
void gfx_lock_present_thread(void);
int gfx_lock_wanted(void);
void port_extra_thread_begin(int wanted); /* a frame was rendered; starts the thread the first time it is wanted */
int port_extra_thread_on(void);
int port_extra_thread_show(u64 now_us, u64 start_us, int *finished);
u64 port_extra_cap_wait(u64 now_us, u32 fps, u64 cost_us); /* --fps N: 0 if one started now is in its slot */
void port_extra_cap_shown(u64 at_us, u32 fps);              /* one was shown at at_us: the next slot */
/* A flip that does not wait (the game waited for the blank itself, as a Kamui 1 game's loop does) holds its frame instead:
 * port_extra_flip starts the in-between frames for it (1: held, counted and dumped, not shown); the next wait for a
 * vertical blank (port_extra_pending) draws them, then port_extra_land shows the frame if none was drawn. */
int port_extra_flip(u32 vblanks);
int port_extra_pending(void);
void port_extra_land(void);
void port_extra_state(void *p, u32 size); /* host-side state an in-between frame must leave as it found it */
typedef void (*PortUndoFn)(void *p, u32 size);
/* Inside an in-between frame: saves p[0..size) before it is overwritten, to be put back after the frame (then
 * after(p, size), e.g. to drop a cache of it). Outside one it does nothing. */
void port_extra_undo(void *p, u32 size, PortUndoFn after);
/* pvr/pvr_state.c: texture memory through its 64-bit window (0x04000000..0x047fffff, any area) for a guest copy into
 * it: the host bytes of [addr, addr + size), NULL outside the window; port_texture_written after the write. */
u8 *port_texture_window(u32 addr, u32 size);
/* runtime/guest_vram.c: at the start of a render, the pages guest code stored into video memory reach the texture cache */
void port_vram_sync(void);
/* pvr/pvr_state.c: texture memory moves to storage (8 MB) the platform also maps for guest code; its bytes go along */
void pvr_vram_use(u8 *storage);
void port_texture_written(u32 addr, u32 size);
int port_extra_begin(u32 vblanks);        /* a rendered frame that waits vblanks: 1 if extra frames follow it */
u32 port_extra_count(void);               /* in-between frames shown since port_extra_begin */
int port_extra_idle(u64 deadline_us);     /* host.c, while it waits: draws one if there is time (1 if it did) */
void port_wait_vblank_extra(void);        /* port_wait_vblank, drawing in-between frames while it waits */
void port_extra_report(void);             /* logs how many were drawn (at exit) */
void pvr_tex_report(void); /* pvr/pvr_tex.c: textures decoded, kept and decoded again (at exit) */
void pvr_oit_report(void); /* pvr/pvr_oit.c: the autosort pool, its largest pass and any overflow (at exit) */
void *host_map_fixed(u32 addr, u32 size); /* commits read/write host memory at a fixed address; NULL if taken */
/* one zeroed read/write section at addr (NULL if taken) and its second view at also (best effort, logged if taken) */
void *host_map_shared(u32 addr, u32 size, u32 also);
void host_hold(u32 addr, u32 size); /* reserve a fixed window early, for a view mapped there later */
void host_unhold(u32 addr);         /* release it (host_map_shared and the register views do, just before mapping) */
const char *host_taken_by(u32 addr); /* ": taken by ..." for a fixed view that failed, or "" */
/* Save files: host_save_read / host_save_write (base.h). A --fixed-clock run keeps none unless --save-dir is
 * given, so it is the same every time: then both return -1. */
/* The console's flash ROM image from --flash FILE (e.g. an emulator's dc_nvmem.bin), recorded and replayed like a
 * save file: 1 read, exactly size bytes; 0 no --flash; -1 unreadable or not size bytes. */
int host_flash_read(void *buf, u32 size);

/* coro.c: host coroutines, for a library's own execution contexts (sdk/lib_ctx.c). Each runs fn(arg) on a host
 * stack of its own and runs only when switched to, so everything happens in the program's own order, the same
 * every run. fn must not return. */
typedef struct HostCoro HostCoro;
typedef void (*HostCoroFn)(void *arg);
HostCoro *host_coro_self(void);                       /* the running one (the thread itself, before any switch) */
HostCoro *host_coro_create(HostCoroFn fn, void *arg); /* NULL if the host cannot make one */
void host_coro_switch(HostCoro *to);                  /* resumes to; returns when something switches back */
void host_coro_delete(HostCoro *c);                   /* one that is not running */
HostCoro *host_coro_running(void);                    /* stable identity, even before converting the startup thread */
/* tx/tx_jmp.c: the guest's longjmp back to a translated setjmp call (sdk/guest_jmp.c); does not return. */
u32 port_guest_longjmp(u32 env, u32 value);
/* dispatch.c: the host function that runs the code at addr: for guest code, the function starting there (an
 * overlay's or the program's), NULL if the port has none; host code in its P0 form (addr & 0x1fffffff) as that host
 * function; any other address is a host function already. */
typedef void (*PortCodeFn)(void);
PortCodeFn port_code_function(u32 addr);
u32 sh4_stc_sr(void);
void port_sh4_irq(u32 event, u32 vector_offset); /* call a registered SDK interrupt dispatcher */
u32 port_guest_fiber_jump(u32 env, u32 value); /* the SDK's fiber-aware longjmp */

/* base/input.c: up to HOST_PADS controllers; a game's own pad layer has HOST_GAME_PADS, the rest port_pad_player (base.h) */
s32 session_timer(s32 live); /* session.c: the SDK timer's count as the game sees it (recorded, or replayed) */
/* runtime/maple_bus.c: the memory card sockets (--vmu A1,B1,..|none; default A1): bit c * 2 + s is connector c's (A..D)
 * socket s + 1. gfx/gfx_vmu.c: a block reached that card's LCD; dots[48 * 32] row by row as the player sees the
 * screen in the controller, 1 dark. */
u32 maple_card_sockets(void);
void host_vmu_lcd(u32 card, const u8 *dots);

/* gfx/: the window, the Direct3D 11 device and the frame target (gfx.h) */
void gfx_clear(u32 argb); /* fills the frame with one colour (the alpha is ignored) */
void gfx_present(void);   /* shows the frame (dumping it if asked) and handles window events */
void gfx_hold(int on);    /* on: frames are neither shown, counted nor dumped; the screen keeps the last one */
int gfx_held(void);       /* gfx_hold is on */
void gfx_frame_done(void); /* counts the frame and dumps it if asked, without showing it */
void gfx_show(void);       /* shows the frame without counting it (an in-between frame) */
void gfx_capture_extra(void); /* an in-between frame: dumps it if --dump-extra asks for it */
int gfx_can_show(void);    /* 1 if the display would take a frame now without blocking (gfx_show drops it if not) */
void gfx_show_wait(void);  /* --present-thread: waits a moment for that */
void gfx_present_nowait(int on); /* --present-thread's thread is up: a Present that would wait comes back (base/present.c) */
int gfx_present_nowait_wanted(void); /* --present-nowait on (default) */
int gfx_present_pending(void);   /* a frame whose Present would have waited is in the back buffer */
int gfx_present_retry(void);     /* that thread, holding no lock: presents it if it can; 1 if it still waits */
u64 gfx_last_present_us(void); /* the last Present call's duration, microseconds */
void gfx_lock_split(u64 *copy, u64 *present); /* base/present.c: in-between frames' copies and Presents so far, counter ticks */
void gfx_set_border(u32 argb); /* the colour around the 4:3 picture */
u32 gfx_border(void);          /* that colour */
/* pvr_read.c: one pixel of the displayed 640x480 frame buffer as the console's video memory holds it (RGB565, the
 * mean of the frame pixels under it when the frame is bigger). 0 if x or y is off the screen or no frame was drawn. */
int gfx_read_pixel(u32 x, u32 y, u16 *rgb565_out);

/* heap.c: the console syMalloc's allocator over one region: 32-byte units, a {next, units} header unit per block */
#define HEAP_ALIGN 32u
typedef struct Heap {
    const char *name;
    void *first, *end;
    void *rover;   /* the free block the next search starts after */
    u32 ring[2];   /* the free ring's sentinel {next, 0 units} */
    u32 used, peak;
    int failed_logged;
} Heap;
void heap_init(Heap *h, const char *name, void *region, u32 size);
void heap_finish(Heap *h);
void *heap_alloc(Heap *h, u32 size);
int heap_free(Heap *h, void *ptr); /* 0 if ptr is not a live block */

/* gdi.c: the ISO 9660 volume of the disc the port booted from, for gdFs. LBAs are absolute; sectors are 2048 bytes.
 * Names are without the ";1" version; "." and ".." name the self and parent records. */
typedef struct HostDirEnt {
    u32 lba, size;
    u8 is_dir;
    char name[32];
} HostDirEnt;
int host_disc_root(u32 *lba, u32 *size);
int host_disc_read(u32 lba, u32 count, void *out); /* 0 on a read error */
int host_disc_read_quiet(u32 lba, u32 count, void *out); /* the same, not counted as a load; any thread */
int host_disc_find(u32 lba, u32 size, const char *name, HostDirEnt *out); /* case-insensitive; 0 if absent */
/* Lists the directory at lba/size without "." and "..": the count, -1 on a read error, -2 if over max. */
int host_disc_list(u32 lba, u32 size, HostDirEnt *out, int max);
/* The loose-file folder laid over the disc (game.json loose_dir, --loose-dir), or NULL when there is none: a game
 * reads its own extra files there; its files also appear in the disc's directories through host_disc_*. */
const char *host_loose_dir(void);
int host_disc_toc(u32 *toc); /* u32[102], the high-density area's TOC in the GD-ROM form; 0 if unknown */
int host_disc_audio(u32 track, u32 *lba, u32 *sectors); /* an audio track's first sector and length; 0 if none */
int host_disc_read_audio(u32 lba, u32 count, void *out); /* raw 2352-byte CD audio sectors, 588 stereo frames each */

/* disc_fill.c: sectors read into out behind the caller, on a thread of their own, for the kit's own readers of a
 * large file (a movie). Start counts the read as host_disc_read would; NULL: no thread, read it yourself. Wait
 * returns once out's first bytes are in (1), or the fill has stopped short of them on a read error (0). End stops
 * the fill and frees it; out is not written after. The _v forms take it as void * (media.h's callbacks). */
typedef struct DiscFill DiscFill;
DiscFill *disc_fill_start(u32 lba, u32 sectors, void *out);
int disc_fill_wait(DiscFill *f, u32 bytes);
void disc_fill_end(DiscFill *f);
int disc_fill_wait_v(void *f, u32 bytes);
void disc_fill_end_v(void *f);
/* The waits, for the tick cost line: whose they are (a fill's reader; gdi is disc_lock behind a fill's chunk), the game
 * thread (prof_tc_begin), and the line's part since the last call (on the game thread; the counts start again). */
enum { DISC_READER_GDI, DISC_READER_ADX, DISC_READER_MOVIE, DISC_READERS };
void disc_fill_reader(DiscFill *f, int reader);
void disc_wait_game_thread(void);
void disc_wait_line(char *out, size_t cap);
struct GdfsHandle;
#define GD_FAD_OFFSET 150u /* frame address = LBA + 150 */
u32 gdfs_lba(struct GdfsHandle *gdfs); /* sdk/gdfs.c: the disc sector at an open file's position (0: no file) */

/* cdda.c: the drive's CD audio, which the AICA's CD input mixes (aica.h). repeat is the GD-ROM's count: 0 plays the
 * tracks once, 15 for ever. */
int host_cd_play(u32 first_track, u32 last_track, u32 repeat); /* 1 playing; 0 if they are not audio tracks */
void host_cd_stop(void);
void host_cd_pause(int paused);
int host_cd_playing(void); /* 1 while playing; 0 when stopped, paused or past the end */
int host_cd_play_sectors(u32 lba, u32 sectors, u32 repeat); /* a span of audio sectors; 0 if not audio */
u32 host_cd_status(void); /* the sub-channel's audio status: 0x11 playing, 0x12 paused, 0x13 ended, 0x15 none */

#endif
