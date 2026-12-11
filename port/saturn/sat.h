/* Saturn port kit: the SH-2 side's own declarations (port/saturn/*). A Saturn game's translated C includes only the
 * judge's tc_rt.h (rd/wr, tc_call, ...); this header is for the kit's files. No game names or guest code addresses:
 * a game's values come from port_config.h (tools/gen_saturn.py from game.json). */
#ifndef SAT_H
#define SAT_H

#include "tc_rt.h"

#define SAT_WRAM_H_BASE 0x06000000u
#define SAT_WRAM_SIZE 0x00100000u
#define SAT_WRAM_L_BASE 0x00200000u

/* port_log is the base's (base.h); port_exit ends the run: the base's reports, then this kit's (sat_main.c) */
#include "base.h"
#include "autoload.h"
void port_exit(const char *why, int code);

/* sat_mem.c: the SH-2's bus. Memory is big-endian; a hardware address goes to the region that claims it */
typedef u32 (*SatRead)(u32 phys, u32 size);
typedef void (*SatWrite)(u32 phys, u32 size, u32 value);
void sat_mem_init(void);
void sat_map(u32 lo, u32 hi, const char *name, SatRead rd, SatWrite wr); /* physical addresses, 64 KB granularity */
void sat_map_regs(u32 lo, u32 hi, const char *name); /* a plain register file that logs each first access */
u8 *sat_ram_h(void);
u8 *sat_ram_l(void);
void sat_load(u32 addr, const u8 *data, u32 size); /* into work RAM (high or low) */
u32 sat_dma_rd32(u32 addr);                         /* a word read by the SCU's DMA: not a CPU's poll */
u32 sat_peek32(u32 addr);                           /* a word without side effects (RAM only, else 0) */
/* gen_saturn.py --guard: a translation of code loaded at run time runs only while the 16 bytes at its start are the ones it
 * was translated from (an overlay over the same address is other code); else sat_absent logs it as a STUB, returns 0 */
int sat_resident(u32 addr, u32 w0, u32 w1, u32 w2, u32 w3);
int sat_sig_ok(const u32 *sig); /* every {addr, word} of a sig is in memory (Dragon Force's FIELD0..7.BIN share their first 0x64 bytes) */
u32 sat_absent(u32 addr);
void sat_mem_report(void);                          /* hardware regions touched, at exit */
u32 sat_frt_count(void);
void sat_mem_cpu(int id);                           /* which SH-2's on-chip registers the bus shows */
void sat_mem_icf(int cpu);                          /* sets that CPU's FTCSR.ICF (the other CPU signalled it) */                            /* the free-running timer, 16 bits */

/* sat_call.c: calls between translated functions and the interrupt model */
typedef struct {
    u32 addr;
    u32 (*fn)(u32 a0, u32 a1, u32 a2, u32 a3);
    u32 frame; /* bytes its body can push below its entry sp (tools/gen_saturn.py) */
    const u32 *guard; /* code loaded at run time (gen_saturn.py --guard/--overlay): the 4 words it was translated from; NULL: always there */
    const u32 *sig;   /* another file at its address starts it alike (gen_saturn.py tell_apart): {n, addr, word, ...} of its own file; NULL: none */
    unsigned char ovl; /* gen_saturn.py --overlay: a translation of code the port ran in the interpreter before (sat_ovl_call) */
} SatFn;
extern const SatFn sat_fns[];
extern const int sat_nfns;
extern u32 sat_entry_sp; /* the sp a translated function takes as its own on entry (the bring-up form's r15) */
void sat_call_init(void);
/* The return address a call hands its callee as PR, as the SH-2's bsr/jsr set it (gen_saturn.py from the translator's
 * --call-sites marks): sat_at sets it just before the call, tc_call takes it at once and keeps it per frame with r8..r14
 * (SatCpu site, saved: where each open frame resumes, for save states), and the callee's prologue reads it (sat_pr_in).
 * SAT_PR_NONE, the judge's return sentinel, where the call had no mark (an entry, an interrupt, C without marks). */
#define SAT_PR_NONE 0x060ff000u
extern u32 sat_ret;
static __inline u32 sat_at(u32 ret, u32 target) { sat_ret = ret; return target; }
u32 sat_pr_in(void);
extern int sat_task_on;                 /* sat_task.c: the game switches guest tasks by setjmp/longjmp, each context on a fiber */
extern unsigned char *sat_task_flags;   /* per sat_fns entry: the function calls the setjmp, so it runs in sat_task_run */
void sat_task_init(void);               /* finds the pair by their code (after the image is loaded) */
u32 sat_task_run(const SatFn *f, u32 top, const TcArgs *a);
int sat_task_call(u32 target, const TcArgs *a, u32 *ret);
void sat_task_cpu_off(int cpu);
u32 tc_tail(u32 target, const TcArgs *args);   /* a jump to another function as the last thing a function does */
u32 tc_call_sp(u32 target, const TcArgs *args, u32 sp);   /* a call from a translated function at r15 = sp: the callee starts there, as on the CPU */
void sat_sp_at(u32 sp);                                  /* a computed stack move's real sp: the kit's frames and interrupts go below it */
u32 tc_tail_sp(u32 target, const TcArgs *args, u32 sp);   /* the same, from a frame that is still open: the target runs with r15 = sp */
u32 sat_in_t(void);       /* T at entry: a jump's (sat_set_t before tc_tail_sp), else 0, as a call always gave */
void sat_set_t(u32 t);    /* T for the function a jump (tc_tail_sp) goes to: a block split at a bt/bf reads it */
u32 sat_in_r(int i); /* r0..r3 as the caller held them at this call: a function that never writes r0 returns it unchanged; SGL's inner routines read r1..r3 */
void sat_pr_popped(void);                         /* the running function restored pr from its stack */
void sat_sp_popped(u32 n);                        /* the running function returns with r15 n bytes above its entry (it took its caller's stack arguments) */
void sat_wide_cull_at(u32 fn);                  /* sat_wide.c: a function entered: the game's culling widened when it reads it */
void sat_window_back(u32 sp);                      /* the call that came back to a label hands the caller its stack words back */
int sat_pr_took(void);                            /* the function just called did (and clears the mark) */
u32 sat_call(u32 sp, u32 addr, u32 a0, u32 a1, u32 a2, u32 a3); /* runs a guest function on a stack at sp */
u32 sat_call_here(u32 addr, u32 level);                         /* an interrupt handler on a fresh frame, registers kept */
void sat_stub_report(void);
/* sat_interp.c: the SH-2 interpreter fallback (--fallback on|off; on in the onboard tool's boot runs; else game.json "fallback", off) */
extern int sat_fallback_on;
void sat_fallback_option(const char *value);
void sat_ovl_interp_option(const char *value);  /* --ovl-interp LO-HI[,..]: those overlay rows left out (sat_call.c) */
void sat_time_trace_option(const char *value);  /* --time-trace on: a log line per blank of what drives the fixed clock */
void sat_time_trace_vb(void);                   /* sat_vdp.c sat_vblank_in */
u32 sat_mem_reads(void);                        /* sat_mem.c: the plain reads counted (their polls) */
void sat_interp_range_option(const char *value); /* --interp-range LO-HI[,LO-HI..]: those translations left to the interpreter (sat_call.c) */
int sat_fallback_ok(u32 addr);                                      /* code the interpreter may run: work RAM */
u32 sat_interp(u32 entry, u32 top, const TcArgs *a, int stack_args); /* untranslated code as a function, on the shared CPU state */
/* sat_interp with the frame at depth marked interpreted for the sampler (sat_perf.c, sat_interp_depth) */
u32 sat_interp_marked(u32 cpu, int depth, u32 entry, u32 top, const TcArgs *a, int stack_args);
/* The calls interpreted code made to interpreted code and has open, per CPU (host-side bookkeeping only, never read by
 * guest code; kept always, outside the judge's pure runs, because an interpreted main loop entered before the sampler
 * starts never returns): the innermost sat_interp's are sat_ist[cpu][sat_ist_base .. sat_ist_n), so the
 * sampler's stack (sat_perf.c) and --prof-calls name the interpreted function a sample or call is in, not only the one
 * the interpreter was entered at. sat_ist_n counts past SAT_IST_MAX; only the first SAT_IST_MAX are kept. */
enum { SAT_IST_MAX = 64 };
extern u32 sat_ist[2][SAT_IST_MAX];
extern int sat_ist_n[2], sat_ist_base[2];
/* --prof-calls FILE (sat_prof.c): every tc_call counted by its caller and target from the measured segment's start
 * (--perf-from), written at exit, for port/tools/nativiser.py report. Off (no option): one test per call. */
extern int sat_prof_calls_on;
void sat_prof_calls_option(const char *value);
void sat_prof_call(u32 target);
void sat_prof_calls_report(void);
u32 sat_interp_pure(u32 entry, u32 top, const TcArgs *a, int *ok); /* --fallback check: work RAM only, nothing kept but RAM */
void sat_interp_tail_next(void);                                    /* the next sat_interp runs for an open frame's jump */
u32 sat_interp_resume(u32 r0, u32 pc, u32 csp); /* after a load: the open frames from the pending call's return address (sat_state.c) */

/* The time model (--time-model interp|calls; interp the default). The interpreter counts the SH-2 instructions it runs
 * in sat_steps (both CPUs, saved in states) and calls tc_spin each time the count reaches a multiple of SAT_STEP_Q (a
 * frame of SH-2 time), except when the instruction that reaches it is a branch's delay slot. Translated C charges time by
 * its calls (every 4096th tc_call polls interrupts and lets the other CPU run). Code the port ran interpreted before and
 * now runs translated (gen_saturn.py --overlay rows, translated with overlay.py --count-steps: Dragon Force's overlays)
 * keeps the interpreter's time: its tc_steps(K, S) points charge the K instructions run since the last point, S the
 * 1-based place of an unchecked delay slot among them (0: none). The translator puts a point before every bus access,
 * transfer and label, charging the instructions before it, so a spin due inside the K comes after the same bus accesses
 * and before the same ones as in the interpreter; moving it past register-only instructions cannot be seen, because an
 * interrupt handler and the other CPU see only memory and the kit's counters. The counts at each check are the
 * interpreter's: the slow path walks the K a quantum at a time and reads sat_steps again after each spin (the other CPU
 * may have counted steps of its own during it). calls: tc_steps does nothing, as before this model. */
extern int sat_time_calls;
extern unsigned long long sat_steps;
#ifndef SAT_STEP_Q
#define SAT_STEP_Q (1u << 19) /* about one frame of a 28.6 MHz SH-2 (tests set a small one) */
#endif
void sat_time_model_option(const char *value); /* --time-model interp|calls */
void sat_steps_slow(u32 k, u32 slot);          /* tc_steps over a quantum's end */
/* Advances the count by n steps with the spins at each quantum reached, as the interpreter's would; no delay slot is
 * skipped. sat_wait_pass uses it below a quantum's end only. */
void sat_steps_advance(unsigned long long n);
/* sat_wait.c, the nativiser's wait_loops transform (tools/nativiser_wait.py): after a pass of a wait loop that goes round
 * again, the counts (steps, plain reads) of the further passes that cannot reach an event, added at once */
void sat_wait_pass(u32 fn, u32 loop, u32 steps, const u32 *addr, u32 n);
void sat_wait_report(void);               /* at exit: "wait loops:" and a line per loop */
void sat_wait_option(const char *value); /* --wait-loops skip (default) | off: every pass runs, the counts still logged */
static __inline void tc_steps(u32 k, u32 slot)
{
    if (!sat_time_calls) {
        u32 lo = (u32)sat_steps & (SAT_STEP_Q - 1u);
        if (lo + k < SAT_STEP_Q) sat_steps += k;
        else sat_steps_slow(k, slot);
    }
}
/* Calls and jumps from an overlay row (gen_saturn.py rewrites its tc_call/tc_call_sp/tc_tail_sp/tx_call; its stack words
 * are read without side effects, sat_peek32). As the interpreter's call out in the live build: to a function that was
 * translated there (an image row whose code is in memory, or a BIOS service) 8 counted stack reads and a full call; to
 * anything else (another overlay row, untranslated code) a quiet call, as interpreted code ran it in place: no call count
 * or poll, no save point, no kit hooks (logos, movie, menus, sat_feat and the wide culling it calls), no work count, no
 * bus reads. --time-model calls: 8 stack reads and the plain tc_call_sp / tc_tail_sp, as translated code before. */
u32 sat_ovl_call(u32 target, const TcArgs *a, u32 sp);
u32 sat_ovl_tail(u32 target, const TcArgs *a, u32 sp);

/* sat_state.c: save states (base/save_state.h): the safe point at a call, the resume after a load, each device's state */
extern int sat_body_nest; /* gen_saturn.py: the levels a recursive function is inside itself (no safe point there) */
static __inline void sat_body_in(void) { sat_body_nest++; }
static __inline u32 sat_body_out(u32 r) { sat_body_nest--; return r; }
typedef struct SatSt SatSt;                  /* a device's state being measured, written or read back */
void sat_st(SatSt *io, void *p, u32 len);    /* one field, its bytes as they are */
int sat_st_loading(const SatSt *io);         /* 1 while a state is read back (a field's fix-up comes after it) */
enum { SAT_ST_FRAME = 44 };                  /* one open frame's bytes in the SH2 block (sat_call_state) */
void sat_state_register(void);               /* sat_main.c: the provider, unless the game runs KRNL tasks */
void sat_state_ready(void);                  /* sat_main.c: the game thread's resume point is set */
void sat_state_point(u32 target, const TcArgs *a, u32 site, u32 csp); /* tc_call while a request waits */
void sat_state_resume(void);                 /* the game thread after a load */
const char *sat_call_unsafe(int saving, u32 site, u32 csp); /* sat_call.c: why this call cannot be the safe point, or NULL */
void sat_call_state(SatSt *io);              /* sat_call.c: the SH-2s, their open frames, the slave */
void sat_call_loaded(void);                  /* sat_call.c: after a load: the master runs, the slave starts again at its entry */
void sat_interp_loaded(void);                /* sat_interp.c: after a load: no interpreted run is open */
void sat_sys_state(SatSt *io);
void sat_scu_dev_state(SatSt *io); /* not sat_scu_state: sat_sys.h has that name (the watchdog's report) */
void sat_scu_timer0_state(SatSt *io);
void sat_smpc_state(SatSt *io);
void sat_cd_state(SatSt *io);
void cdb_state(SatSt *io);
void sat_scsp_state(SatSt *io);
void sat_mix_state(SatSt *io);
void sat_mem_state(SatSt *io);
void sat_bios_state(SatSt *io);
void sat_vdp_state(SatSt *io);
void sat_interp_state(SatSt *io);
int sat_fn_resident(const SatFn *f);                                /* its guard's words are in memory (or it has none) */
int sat_interp_declines(u32 addr);                                  /* sat_absent: the interpreter's own branch to a translation not in memory */
void sat_interp_resident_seen(void);                                /* sat_resident: the guard held */
void sat_check_report(void);                                        /* sat_call.c: --fallback check's summary line */
void sat_check_counts(u32 n[5]);                                    /* same, differ, hardware, moved, other r0 */
void sat_pr_popped(void);
int sat_fallback_count(void);
void sat_fallback_report(void);                                    /* "fallbacks:" and a "fallback:" line per address, at exit */
int sat_cpu_id(void);                                           /* 0 master, 1 slave */
void sat_cpu_yield(void);                                       /* the other SH-2 takes a turn, if it has a program */
void sat_poll_hint(u32 every);
typedef u32 (*SatNative)(u32, u32, u32, u32);
SatNative sat_bios_native(u32 addr); /* a BIOS service's native function, or 0 */
void sat_bios_init(void);            /* the BIOS' service pointers in work RAM (after the image is loaded) */
SatNative sat_bup_native(u32 addr);  /* sat_bup.c: the backup-RAM library's services, or 0 */
void sat_bup_init(void);             /* its pointers in work RAM (called by sat_bios_init) */
void sat_bup_path(const char *path); /* --save: the host file that holds the console's backup memory */
const char *sat_bup_where(void);     /* and its name (sat_heads.c keeps its own save beside it) */
void sat_bup_save_dir(const char *dir); /* --save-dir: the files in DIR unless --save names one (either order); an old save in the current folder is copied there once */
/* sat_image.c: the code image made from the open disc (game.json image_files): 0 and a malloc'd image, else 4 (no disc,
 * unreadable), 5 (a file missing or the SHA-256 differs: another revision), 1 (memory) or -1 (no table: image.bin) and why */
int sat_image_from_disc(u8 **image, u32 *size, char *why, size_t cap);
int sat_image_sha256_hex(const u8 *data, u32 size, char hex[65]);
extern u32 sat_movie_fn; /* sat_movie.c: the game's movie routine the host plays instead (0: none, or emulated in this run) */
int sat_movie_play(const TcArgs *a, u32 *ret); /* 1 and the routine's result when the host played it */
void sat_movie_start(int play_run, int audio_on);
int sat_movie_option(const char *arg, const char *value); /* --movie-native on|off|always, --movie-dump DIR[,N] */
int sat_movie_get(void);
void sat_movie_set(int on);
extern u32 sat_logo_fn; /* sat_logos.c: the movie routine while the opening logos are skipped (0: off) */
int sat_logos_skip(const TcArgs *a, u32 *ret); /* 1 and the skipped answer when this call plays a logo to skip */
void sat_logos_start(int play_run);
void sat_logos_option(const char *value); /* --skip-logos on|off */
int sat_logos_on(void);
u32 sat_movie_find(const char *path, u32 *sectors); /* sat_movie.c: a file's first frame on the disc (0: none) */
void sat_bup_auto_load(int play_run); /* at the start: the game's load path driven when its file is in the save (autoload.c) */
void sat_scsp_init(void);                                       /* sound RAM and the SCSP's registers */
u8 *sat_sound_ram(void);
void sat_scsp_cpu(int on);                                      /* SMPC SNDON / SNDOFF */
void sat_scsp_frame(void);                                      /* once a frame: the absent 68K answers the SH-2's mailboxes */
void sat_vblank_wait(void);                                /* a loop on a flag only the vertical-blank handler sets */
void sat_idle_turn(void);                                  /* the game's main loop came round (game.json "main_loops") */
void sat_set_vblank_wait(int on);
void sat_busy_poll(void);                                  /* a read that looks like a wait on the other CPU */
void sat_slave_off(void);                                       /* SMPC SSHOFF: the slave stops; MINIT starts it afresh */
void sat_minit(void);                                           /* MINIT written: the master signals the slave */
void sat_sinit(void);                                           /* SINIT written: the slave signals the master */
void sat_set_slave_sp(u32 sp);
void sat_trace_icall(u32 tgt, u32 sp);                         /* --trace: an interpreted call made in place */
void sat_set_trace(u32 n);                                      /* log the next n calls (--trace) */
void sat_set_trace_vb(u32 vb, u32 n);                           /* log n calls from vertical blank vb (--trace-vb) */
void sat_set_watch_saved(u32 on);                                  /* log callees that hand back a changed r8..r14 (--watch-saved) */
void sat_set_trace_from(u32 addr, u32 n);                      /* log n calls from the first call of addr (--trace-from) */
void sat_set_profile(int on);                                   /* --profile: sample the master each vertical blank */
void sat_sample(void);
void sat_profile_report(void);
void sat_where(void);                                           /* logs the running call chain and the last calls */
void sat_irq_raise(u32 vector, u32 level);                      /* a pending interrupt, delivered at the next safe point */
void sat_irq_poll(void);                                        /* delivers pending interrupts the mask allows */

/* sat_call_feat.c: the feature hooks sat_call.c's call runs around a game function, in their order */
typedef struct { TcArgs team, lvl, head; } SatFeat;                   /* the arguments a hook hands the function instead */
const TcArgs *sat_feat_enter(u32 fn, const TcArgs *a, SatFeat *t); /* before it: the arguments it runs with */
u32 sat_feat_leave(u32 fn, const TcArgs *a, u32 r);             /* after it: its result */

/* the switches the game's hooks set (sat_hooks.c holds them; sat_hooks.h is the table) */
extern int sat_team_on, sat_heads_on;
extern u8 sat_heads_mark[256];                                  /* the hooked functions, by (address >> 1) & 255: a call checks one byte */

/* sat_menus.c: the kit's entries in the game's own menus (game.json menus) */
extern int sat_menus_on;
void sat_fight_choice_option(const char *value);                /* --fight-choice on|off */
void sat_menus_start(int play_run);
int sat_menus_enter(u32 fn, const TcArgs **a, TcArgs *tmp, u32 *ret); /* sat_call.c, while sat_menus_on: 1 when answered */
u32 sat_menus_leave(u32 fn, const TcArgs *a, u32 r);
void sat_menus_end(void);
void sat_online_menu_option(const char *value);                 /* --online-menu on|off: JOIN GAME and HOST GAME in the hub */
u32 sat_menu_frame(u32 hub_row, const u32 box[3], const char *const *lines, int n, int sel); /* a kit box's frame; sel < 0: no bar */
void sat_menu_keep(const u32 box[3], int n, int put);           /* the cells under it, kept and put back */
u32 sat_menu_step(void (*draw)(void));                          /* a kit screen's frame (sat_tlobby.c): the newly pressed buttons */
void sat_menu_sfx(u32 id);                                      /* one of the game's sounds */
const char *sat_online_addr(void);                              /* the address a friend joins, when hosting; else "" */
void sat_menu_sound(void);                                      /* the game's cursor sound */

/* the game's own online screens (game.json netplay "menu": "in-game"; the game's code, reached through sat_hooks.h) */
extern int sat_lobby_match;                                     /* --net-menu on: a match they started */

/* sat_online.c: a game the game's own online screens started, while it runs (hosted in the background, status, notices) */
void sat_online_begin(const char *addr);           /* sat_net_setup.c: the address to show */
void sat_online_frame(u32 f, int port2);           /* sat_net.c: each frame's pads decided; port 2 in or not */
void sat_online_hub(u32 x, u32 y, int on);         /* sat_menus.c: the hub drawn (its line under the items), or left */
void sat_online_call(u32 fn);                      /* sat_menus.c: a call of the game's returned */
void sat_online_choose(void);                      /* sat_menus.c: STOP HOSTING */
void sat_online_refused(void);                     /* the host turned away another version */
int sat_menus_online(void);                        /* sat_menus.c: the hub's online lines are on */
u32 sat_menu_cell(char ch, u32 slot);                           /* sat_menus.c: a letter's map word in the small type */
u32 sat_menu_map(void);                                         /* the game's text map */
void sat_menu_line(u32 x, u32 y, const char *s, u32 width, u32 slot); /* sat_menus.c: small type, palette slot (~0u: the hub's) */

/* sat_panel.c: the game's half-transparent menu panel drawn by the presenter (game.json menu_panel) */
extern int sat_panel_on;
extern u32 sat_panel_seen;
void sat_panel_option(const char *value);                      /* --menu-panel original|shader */
void sat_panel_start(int play_run);
void sat_panel_mark(u32 pmod, u32 colr);                       /* sat_vdp1.c: each command */
int sat_panel_frame(void);                                     /* sat_vdp2.c: this picture may show the panel */
u32 sat_panel_dot(u32 (*word)(u32 x, u32 y), u32 x, u32 y, u32 rgb, int spr_pr, int pn, u32 under, u32 left);
u32 sat_panel_mix(u32 rgb, u32 x, u32 y);                      /* a kit screen's panel dot (sat_screen.c) */
u32 sat_panel_shade(u32 c);                                    /* a marked dot as shown */                          /* a match they started that cannot go on: alone again */
u32 sat_pad_seats(u32 data[4]);                                 /* sat_input.c: all four pads; bit p: pad p + 1 is there */

/* sat_level*.c: an edited arena (game.json level_edit; Game > Edited arena) and the level editor's Saturn side */
extern int sat_level_on;
int sat_level_option(const char *a, const char *v);             /* --level-mod on|off, --level-play on, --level-file, --level-test-* */
void sat_level_start(void);                                     /* at start: the replay's edits or the file's */
void sat_level_loaded(void);                                    /* the image is in work RAM (--level-test-save runs here) */
const TcArgs *sat_level_enter(u32 fn, const TcArgs *a, TcArgs *tmp); /* sat_call.c, while sat_level_on: before a call */
u32 sat_level_leave(u32 fn, const TcArgs *a, u32 r);            /* and after it: its result */
void sat_level_end(void);

#include "sat_hooks.h"

#endif
