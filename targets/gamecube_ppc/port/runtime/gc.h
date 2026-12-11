/* The GameCube kit's own interface (never included by translated code, which sees gc_port.h only).
 *
 * The machine: MEM1 (24 MB at 0x80000000, its uncached view at 0xc0000000), the locked cache (16 KB at 0xe0000000),
 * ARAM (16 MB, reached only by DMA) and Flipper's registers at 0xcc000000. The kit answers the registers the SDK's own
 * code drives (gc_hw.c and one file per device) and decodes the GX write-gather pipe into host draws (gc_gx_*.c); the
 * translated SDK runs over them. Host roles stand in for the time base (gc_os.c) and, cut, MusyX's API (gc_snd.c). */
#ifndef GC_H
#define GC_H

#include <stdio.h>
#include "gc_port.h"

#define GC_MEM1_SIZE 0x01800000u
#define GC_ARAM_SIZE 0x01000000u
#define GC_LC_SIZE 0x4000u
#define GC_BUS_HZ 162000000u
#define GC_CPU_HZ 486000000u
#define GC_TB_HZ (GC_BUS_HZ / 4u)

/* ---- gc_mem.c ---- */
extern u8 *gc_mem1, *gc_aram;
int gc_mem_init(void);
void gc_mem_dma(u32 addr, u32 len, const char *who); /* a device wrote [addr, addr+len): EFB copy tiles, GC_WATCH */
extern u16 gc_efb_pages[GC_MEM1_SIZE >> 12]; /* MEM1's 4 KB pages: how many kept EFB copies lie on each */
void gx_tex_efb_dirty(u32 phys, u32 len); /* the game (or a device) wrote these bytes: copy tiles there are its own */
u8 *gc_ram(u32 addr, u32 len); /* host bytes of MEM1 at a cached, uncached or physical address; NULL if not all there */
void gc_put32(u32 addr, u32 v);  /* boot-time stores (big endian) */
void gc_mem_report(void);

/* ---- gc_call.c ---- */
int gc_call_init(void);
void gc_stop(const char *kind, const char *detail, u32 value);
void gc_trace_dump(void);
void gc_call_report(void);
u32 gc_call_depth(void);
void gc_call_depth_set(u32 depth);
u64 gc_call_count(void);

/* ---- gc_main.c ---- */
void gc_tick_end(void); /* a frame was shown (an EFB copy to the XFB): the base's per-frame work and the pace */
u32 gc_frame_number(void);

/* ---- gc_hw.c: Flipper's registers (offsets from 0xcc000000) ---- */
u32 gc_mmio_read(u32 off, int size);
void gc_mmio_write(u32 off, u32 v, int size);
u32 gc_reg(u32 off, int size);             /* the register file's stored value */
void gc_reg_set(u32 off, u32 v, int size);
void gc_irq_raise(u32 pi_cause);           /* a PI interrupt cause bit (level: set until its device is acknowledged) */
void gc_irq_lower(u32 pi_cause);           /* the device was acknowledged: the cause goes */
void gc_irq_level(u32 pi_cause, int on);   /* raise or lower from the device's status and enable bits */
void gc_hw_report(void);
enum { GC_PI_ERROR = 1u << 0, GC_PI_RSW = 1u << 1, GC_PI_DI = 1u << 2, GC_PI_SI = 1u << 3, GC_PI_EXI = 1u << 4,
       GC_PI_AI = 1u << 5, GC_PI_DSP = 1u << 6, GC_PI_MI = 1u << 7, GC_PI_VI = 1u << 8, GC_PI_PE_TOKEN = 1u << 9,
       GC_PI_PE_FINISH = 1u << 10, GC_PI_CP = 1u << 11, GC_PI_DEBUG = 1u << 12, GC_PI_HSP = 1u << 13 };

/* ---- device files: each answers its block; 1 if it handled the access ---- */
int gc_vi_read(u32 off, int size, u32 *v);
int gc_vi_write(u32 off, u32 v, int size);
int gc_di_write(u32 off, u32 v, int size);
int gc_di_read(u32 off, int size, u32 *v);
int gc_si_read(u32 off, int size, u32 *v);
int gc_si_write(u32 off, u32 v, int size);
int gc_exi_write(u32 off, u32 v, int size);
int gc_exi_read(u32 off, int size, u32 *v);
int gc_dsp_read(u32 off, int size, u32 *v);  /* DSP mailboxes, ARAM DMA, AI DMA (0x5000) and the AI block (0x6c00) */
int gc_dsp_write(u32 off, u32 v, int size);
u32 gc_vi_retraces(void);
void gc_vi_update(void);   /* the beam from the time base: a retrace sets the enabled display interrupts */
u64 gc_vi_next_tb(void);  /* the time base of the next retrace */
u32 gc_vi_xfb(void);
void gc_dvd_report(void);
void gc_si_report(void);
void gc_si_sample(void);  /* the base's pad, once a shown frame */
void gc_si_retrace(void); /* gc_vi.c: SIPOLL's ports polled at the retrace */
void gc_exi_report(void);
void gc_dsp_report(void);
u32 gc_dsp_frames(void);      /* MusyX frames mixed so far */
/* gc_ai.c: the audio DMA played on the time base into the base's sound output */
void gc_ai_dma_control(void); /* 0x5036 written: started or stopped */
void gc_ai_update(void);      /* block groups whose time has come: played, AID raised */
u64 gc_ai_next_tb(void);      /* the time base of the next (all ones when stopped) */
u32 gc_ai_blocks_left(void);
void gc_ai_report(void);
/* gc_musyx_dsp.c: MusyX's DSP command lists mixed (game.json musyx run) */
void gc_musyx_dsp_frame(u32 list, u32 size);
void gc_musyx_dsp_report(void);
void gc_dsp_mail_out(u32 m, int irq);  /* a mail from the DSP; irq: DSPINT once it is the one waiting */
void gc_dsp_zelda_init(void);          /* JAudio's microcode (gc_dsp_zelda.c): booted, and its mails */
void gc_dsp_zelda_mail(u32 m);
void gc_dsp_zelda_report(void);
u32 gc_gx_efb_peek(u32 a);           /* gc_gx_fcap.c: an EFB pixel through the CPU window at 0xc8000000 */
void gc_dev_report(void); /* gc_os.c: all of the above */

/* ---- gc_dvd.c: the disc image ---- */
int gc_dvd_open(const char *iso);
int gc_dvd_read(u64 offset, void *dst, u32 len);
const u8 *gc_disc_header(void); /* the first 0x440 bytes */
int gc_dvd_boot(void);          /* the DOL, FST and bi2 into memory and the boot block (gc_os.c): what the IPL and apploader do */

/* ---- gc_os.c ---- */
u64 gc_timebase(void);
void gc_boot_block(u32 fst_addr, u32 fst_max, u32 bi2_addr, u32 arena_hi);
void gc_role(const GcFn *f, const TcArgs *a, GcRet *o);

/* ---- gc_irq.c: MSR[EE], delivery to the OS's handlers, the decrementer ---- */
extern volatile u32 gc_irq_ready; /* a cause or a deferred completion waits: gc_call polls at the next call */
int gc_irq_poll(void);
int gc_irq_enabled(void);
void gc_irq_set_enabled(int on);
typedef struct GcIrqFrame GcIrqFrame;
GcIrqFrame *gc_irq_frame(void);
void gc_irq_set_frame(GcIrqFrame *frame);
void gc_irq_return(u32 ctx);
void gc_irq_raise_later(u32 pi_cause); /* a device's completion, seen a few hundred calls after its command */
void gc_irq_drop_later(u32 pi_cause);  /* its device was acknowledged before the deferred raise: nothing to raise */
void gc_irq_role(u32 role, const TcArgs *a, GcRet *o);
void gc_irq_report(void);

/* ---- gc_thread.c: the OS's threads as host fibers ---- */
void gc_thread_init(void);
void gc_thread_irq_context(u32 ctx);
void gc_ctx_save(const GcFn *f, const TcArgs *a, GcRet *o);
void gc_ctx_load(const TcArgs *a, GcRet *o);
void gc_thread_report(void);

/* ---- gc_gx_state.c: PE's interrupt register ---- */
int gc_pe_write(u32 off, u32 v, int size);

/* ---- gc_gx_*.c: the write-gather pipe into host draws ---- */
void gc_wgp_write(u32 v, int size);
void gc_wgp_link(int linked); /* CP control's GP link bit */
void gc_wgp_reset_gather(void); /* PI redirects the write pointer to a different CPU FIFO */
void gc_gx_report(void);

/* ---- gc_snd.c: MusyX at its API ---- */
void gc_snd_call(u32 addr, const TcArgs *a, GcRet *o);
void gc_snd_report(void);

#endif
