/* Dreamcast port kit: the runtime's own declarations (readable game code never includes this). The game's values
 * (entry, image base, boot file) come from port_config.h, which tools/gen_port.py writes from the game's game.json. */
#ifndef PORT_H
#define PORT_H

#include <stdio.h>
#include "rd_rt.h"
#include "port_config.h"
#include "base.h"    /* the port base (base/base.h) */
#include "console.h" /* what this kit supplies the base */

#define GUEST_RAM_BASE 0x8c000000u
#define GUEST_RAM_SIZE 0x01000000u /* 16 MB main RAM */
#define GUEST_MIRROR_BASE 0x0c000000u /* the same RAM in its P0 form (MMU off) */
#define GUEST_UNCACHED_BASE 0xac000000u /* and in its P2 (uncached) form */
/* game.json extra_ram (PORT_EXTRA_RAM): a second 16 MB the console does not have, in area 2 (unused on a Dreamcast), for
 * data a port moves out of the full main RAM (more fighters' tables). P1, P0 and P2 forms like the main RAM, since games
 * strip pointers with & 0x1fffffff or & 0x0fffffff. */
#define GUEST_EXTRA_BASE 0x88000000u
#define GUEST_EXTRA_MIRROR 0x08000000u
#define GUEST_EXTRA_UNCACHED 0xa8000000u
/* The SH-4 store-queue window, 0xe0000000..0xe3ffffff: with QACR0/1 set to area 3, as the SDKs leave them, a
 * store-queue write to 0xe0000000 + offset lands in area 3 at offset, where the 16 MB of RAM repeats four times.
 * Games write their PowerVR vertex lists this way (an uncached list address XOR 0x4c000000) and read them back
 * through the cached form (XOR 0x6c000000). */
#define GUEST_SQ_BASE 0xe0000000u
#define GUEST_SQ_VIEWS 4u
#define GUEST_G2_EXT_PHYS 0x01000000u
#define GUEST_G2_WINDOW_SIZE 0x10000u /* one host allocation granule per G2 slot */
/* The SH-4's P4 control registers at 0xff000000..0xff00ffff (CCN: CCR, QACR0/1, TEA, EXPEVT, ...): plain read/write
 * memory, so a register reads as the last value written (0 before any write). Readable C writes them as stores
 * (a display mode set writes QACR0/1 = 12, area 3; the port starts them so). A store into the window still lands in
 * area 3 (RAM), as the oracle (TcSq) and xemu model it, unless game.json sq_queue_only (on with sdk/kamui_ta.c); the
 * play build's translated sends honour QACR0/1 (port/tools/tx_sqfast.py, port_sq_away). */
#define GUEST_P4_CCN 0xff000000u
#define GUEST_P4_QACR0 0xff000038u
#define GUEST_P4_QACR1 0xff00003cu
#define QACR_AREA3 0x0cu
typedef void (*PortSqSink)(u32 phys, const u32 *block);
void port_sq_away(u32 a, u32 qacr, const u32 *block); /* a send to an area other than RAM (guest_mem.c) */
void port_sq_set_ta(PortSqSink sink);                  /* where area 4's sends go (sdk/kamui_ta.c) */

/* guest_mem.c */
int guest_mem_init(void);
#define GUEST_RF_STACKS 16u
#define GUEST_RF_STACK_SIZE 0x10000u
u32 guest_rf_stack_top(u32 slot); /* map and clear a worker's translated stack; 0 on failure */
u32 guest_rf_stack_span(u32 addr); /* bytes left in a mapped worker stack at a folded address */
extern unsigned int g_move_count[32]; /* game.json move_tables counts: 0 = the original entry count */
int guest_is_ram(u32 addr);
u32 guest_fold(u32 addr); /* 0x0c... -> 0x8c... */
int guest_load(u32 addr, const u8 *data, u32 size);
void port_bios_init(void); /* bios_dc.c: the boot ROM's system-call vectors, set once the boot file is loaded */
const u8 *port_boot_image(u32 *size); /* main.c: the boot file as loaded, before the thunks (its base: PORT_IMAGE_BASE) */
/* guest_mem.c: the register block 0x005f0000..0x005fffff (index = (phys - 0x005f0000) / 4), a view only the kit uses */
#define PVR_CHIP_ID 0x005f8000u
#define PVR_CHIP_REVISION 0x005f8004u
#define PVR_CHIP_ID_VALUE 0x17fd11dbu
#define PVR_CHIP_REVISION_VALUE 0x00000011u
volatile u32 *guest_hw_regs(void);
u8 *guest_g2_modem_ram(void);
void holly_g2_init(void);
void holly_g2_irq(void);
void holly_vblank_irq(void);
void holly_sdk_vblank(int active);
void port_sh4_irq_event(u32 event, u32 vector_offset);
int holly_g2_guarded(u32 addr);
void guest_p4_report(void); /* QACR0/1 at exit, and whether they leave area 3 */

/* gdi.c: a Dreamcast disc image (.gdi or Redump .cue), read-only */
typedef struct PortDisc PortDisc;
PortDisc *disc_open(const char *path);
void disc_close(PortDisc *d);
int disc_boot_name(PortDisc *d, char *out, int cap); /* IP.BIN's boot file name */
/* Reads a file of the ISO 9660 volume (path relative to the root, '/' separated) into a malloc'd buffer. */
u8 *disc_read_file(PortDisc *d, const char *path, u32 *size_out);
void disc_loose_start(const char *image); /* game.json loose_dir / --loose-dir, beside image (gdi.c) */
void disc_set_run(PortDisc *d); /* the disc gdFs reads at run time (platform.h host_disc_*) */

/* host.c (the rest is in platform.h and base.h) */
void host_extra_state(void);               /* registers the virtual clock with frame_extra.c */

/* sh4_rt.c */
int sh4_rt_init(const char *check_table); /* check_table: an optional fsca table file to compare */
void sh4_rt_set_fpu_mode(void);           /* MXCSR/x87 as the game's FPSCR (0x00040001: DN=1, RM=toward zero) */
void sh4_rt_extra_state(void);            /* registers the register file with frame_extra.c */
u32 sh4_rt_regs(u8 *out, u32 cap);         /* the register file and SR into out (a save state's check): the bytes written */

/* dc_state.c: save states, replayed from boot (its comment) */
int dc_state_option(const char *arg, const char *value); /* --state-save, --state-load, --state-resume; 0 if not ours */
void dc_state_start(void);                 /* after the options: the provider, and a state to load turned into its replay */
void dc_state_vblank(u32 vblank);          /* each vertical blank, first: the load's check, a test's request, the safe point */

/* port_libm.c */
void port_libm_extra_state(void); /* registers rand's state with frame_extra.c */
u32 port_rand_state(void);         /* rand's state (lockstep.c) */
volatile u32 *port_rand_word(void); /* where rand keeps it (the write watch on @rand, lockstep_spec.c) */

/* frame_extra.c: --present tick|interp, --interp-frames N, --interp-verify 1; 0 if not ours */
int extra_option(const char *arg, const char *value);

/* dispatch.c */
int dispatch_install(void);
int dispatch_count(void);
void dispatch_report(void); /* the calls through guest pointers, most called first */
void dispatch_thunks(u32 lo, u32 hi); /* jump thunks at the function starts of guest code lo..hi (P1) */

/* diag.c: --diag-skip FILE, --diag-cover FILE (tools/bu_sweep.py; off by default); 0 if not ours */
int diag_option(const char *arg, const char *value);
void diag_install(void);         /* after dispatch_install */
void diag_fault_chain(u32 esp); /* at a fault, with a switch on: the host return addresses up the stack */

/* rom_read.c: finishes a read of the boot ROM area as if the ROM held zeros, skips a store there; 0 if it cannot */
struct _EXCEPTION_POINTERS;
int rom_read(struct _EXCEPTION_POINTERS *ep);
/* guest_vram.c: video memory's guest views (64-bit path = texture memory, 32-bit path merged into it); a store into
 * a closed page opens it (1 if it was one); the report at exit */
void guest_vram_init(void);
int guest_vram_fault(struct _EXCEPTION_POINTERS *ep);
void guest_vram_report(void);
void maple_bus_vblank(void); /* maple_bus.c: the Maple bus's DMA at register level (bring-up) */
void maple_bus_report(void);

/* base/input.c: --input NAME@VBLANK[+N],.. (a scripted press, held N vertical blanks, default 6); 0 if not ours */
/* base/live.c: --live-input on|off; notes the arguments that make a run play by itself (never consumes them) */
/* gfx/gfx_audio.c: --audio on|off, --audio-dump FILE.wav; 0 if not ours */
int audio_option(const char *arg, const char *value);

/* gfx/gfx_vmu.c: --vmu-screen off|side|over (the menu bar's Display > VMU screen, runtime/console_dc.c) */
void gfx_vmu_set_mode(int mode);
int gfx_vmu_mode(void);
const char *gfx_vmu_mode_name(int mode);
/* pvr/pvr_pack.c: --texture-pack on|off|NAME|DIR (the menu bar's Display > Texture pack, runtime/console_dc.c) */
u32 pvr_pack_choices(const char *const **labels, const char *const **values); /* off, the game's default, packs/ */
int pvr_pack_choice(void);
void pvr_pack_set_choice(int choice);
int pvr_pack_available(void); /* there is a pack to choose */
void pvr_pack_refresh(void);   /* read the packs again: a setting an index line's if= word names changed */

/* port_stub.c */
void port_stub_report(void);
void port_stub_hot(int top); /* the most-called stubs */
/* Reads the must-work list (one function name per line, '#' comments): the first call of a listed stub ends the
 * run with exit code 3, since start-up cannot go on correctly past it. Returns 0 if the file cannot be read. */
int port_stub_must_work(const char *path);

/* port_entry.c (generated): calls the game's entry function, game.json "entry"; port_version is --version's line */
extern const char port_version[];
void port_game_entry(void);

/* main.c */
void port_exit(const char *why, int code); /* report, then exit */

#endif
