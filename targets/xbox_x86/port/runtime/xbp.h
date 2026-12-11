/* The original Xbox port kit's own interface (translated code sees xb_rt.h only).
 *
 * The machine: 64 MB of little-endian RAM (a retail console), seen at 0x00010000.. by the title and at 0x80000000.. by
 * the kernel (contiguous memory, kernel objects); the GPU, audio, USB and network registers at 0xFD000000..0xFEFFFFFF
 * as a plain register file whose reads are counted; the flash at 0xFF000000.. reads as zeros. Translated functions
 * (void xb_fn_ADDR(XbCpu *c), targets/xbox_x86/translator) run over it; kernel imports are host calls by ordinal
 * (xbp_kernel*.c); the XDK libraries that drive hardware (D3D8, DSOUND, XInput) are cut at their API (xbp_hle.c) by the
 * names libmatch.py gives them. */
#ifndef XBP_H
#define XBP_H

#include <stdio.h>
#include "xb_rt.h"

#define XBP_RAM_SIZE 0x04000000u
#define XBP_RAM_MASK 0x03FFFFFFu
#define XBP_KSEG 0x80000000u        /* the kernel's view of physical memory */
#define XBP_STACK_TOP 0x03E00000u   /* the main thread's stack (1 MB below it) */
#define XBP_STACK_SIZE 0x00100000u
#define XBP_KRES 0x03E00000u        /* physical: the kit's kernel block, 2 MB: never handed out */
#define XBP_KRES_SIZE 0x00200000u
#define XBP_K_PCR 0x0000u           /* offsets in the kernel block */
#define XBP_K_THREAD 0x0400u
#define XBP_K_DATA 0x1000u          /* data exports (0x1000..0x7fff) */
#define XBP_K_TLS 0x8000u           /* the main thread's TLS block (32 KB) */
#define XBP_K_OBJ 0x10000u          /* kernel objects' bodies, 0x40 each */
#define XBP_K_OBJ_N 2048u
#define XBP_K_THREADS (XBP_K_OBJ + 0x40u * XBP_K_OBJ_N) /* thread bodies after the handle objects */
#define XBP_KBLK (XBP_KSEG + XBP_KRES)
#define XBP_KORD_MAX 400u

typedef struct XbpFn {
    u32 addr;
    u32 arg_regs;         /* one nibble per LTCG argument: zero for stack, x86 register number plus one otherwise */
    void (*fn)(XbCpu *c); /* the translated body (NULL: refused) */
    u16 role;             /* XBP_ROLE_*: a library boundary answered by the host, or REFUSED */
    u16 purge;            /* argument bytes the function removes at its return (a role pops them); KERNEL_JMP: the ordinal */
    const char *name;     /* a role's library name, a refused function's reason; NULL otherwise */
} XbpFn;

enum { XBP_ROLE_NONE, XBP_ROLE_D3D, XBP_ROLE_D3D_CREATE, XBP_ROLE_PRESENT, XBP_ROLE_DSOUND, XBP_ROLE_DSOUND_CREATE,
       XBP_ROLE_XIN_INIT, XBP_ROLE_XIN_DEVICES, XBP_ROLE_XIN_CHANGES, XBP_ROLE_XIN_OPEN, XBP_ROLE_XIN_STATE,
       XBP_ROLE_XIN_OTHER, XBP_ROLE_REFUSED, XBP_ROLE_KERNEL_JMP, XBP_ROLE_LIBC, XBP_ROLE_XIN_CAPS, XBP_ROLE_COUNT };
enum { XBP_LIBC_NONE, XBP_LIBC_MEMMOVE, XBP_LIBC_STRCPY, XBP_LIBC_STRSTR, XBP_LIBC_ALLDIV, XBP_LIBC_ALLREM,
       XBP_LIBC_AULLDIV, XBP_LIBC_AULLREM, XBP_LIBC_AULLDVRM, XBP_LIBC_AULLSHR, XBP_LIBC_ALLSHR, XBP_LIBC_QPC,
       XBP_LIBC_DEBUGSTR, XBP_LIBC_OUTPUT, XBP_LIBC_WOUTPUT, XBP_LIBC_SETJMP, XBP_LIBC_LONGJMP,
       XBP_LIBC_COUNT }; /* XBP_ROLE_LIBC's operation, in its purge field */

/* gen/tables.c (gen_xbox_x86.py) */
extern const XbpFn xbp_fn_table[];
extern const u32 xbp_fn_count;
extern void (*const xbp_kernel_fns[XBP_KORD_MAX])(XbCpu *c); /* code exports by ordinal (xb_kernel_stubs.c) */
extern const char *const xbp_kernel_names[XBP_KORD_MAX];
extern const u16 xbp_kdata[];                                /* the kernel's data exports' ordinals */
extern const u32 xbp_kdata_n;
extern const char xbp_game_id[], xbp_game_name[];
extern const u32 xbp_entry, xbp_xbe_timestamp, xbp_image_base, xbp_image_size;

/* ---- xbp_mem.c ---- */
extern u8 *xbp_mem;
int xbp_mem_init(void);
u8 *xbp_ram(u32 addr, u32 len); /* host bytes at a title or kernel address; NULL if not all in RAM */
void xbp_mem_report(void);

/* ---- xbp_call.c ---- */
extern XbCpu xbp_cpu;
int xbp_call_init(void);
u32 xbp_guest_call(XbCpu *c, u32 fn, u32 n, const u32 *args); /* a guest function called from the host (stdcall or cdecl) */
void xbp_trace_dump(void);
void xbp_call_report(void);

/* ---- xbp_thread.c: guest threads as fibers ---- */
enum { XBP_Y_WAIT = 1, XBP_Y_DELAY, XBP_Y_YIELD };
void xbp_thread_slice(void); /* xbp_thread.c: the running thread's time slice ends (another runs if ready) */
void xbp_thread_preempt(void); /* a higher priority thread that became ready runs now */
XbCpu *xbp_cur_cpu(void);
u64 xbp_now_ms(void);
void xbp_threads_run(u32 entry); /* the boot thread at entry, then every thread until all end */
u32 xbp_thread_new(u32 sysr, u32 start, u32 ctx, u32 stack_size, u32 tls_size, int suspended);
u32 xbp_thread_resume(u32 handle);  /* the suspend count before */
void xbp_thread_ref(u32 kthread, int add);
u32 xbp_thread_suspend(u32 handle); /* the suspend count before; the running thread stops here */
s32 xbp_thread_priority(u32 kthread, s32 value, int set); /* the base priority before */
void xbp_thread_yield(int kind, u64 wake_ms, u32 wait_on);
void xbp_thread_progress(void);
__declspec(noreturn) void xbp_thread_exit(void);
void xbp_thread_report(void);
void xbp_call_bind(u32 *stack, u32 depth);
u32 xbp_call_depth_get(void);
void xbp_call_depth_set(u32 depth);
void xbp_interrupts(XbCpu *c, u32 esp); /* xbp_d3d_state.c: due vertical blanks, from a backward jump */
int xbp_d3d_wait_vblank(XbCpu *c, u32 body, u64 deadline);
void xbp_query_system_time(u32 dest);
__declspec(noreturn) void xbp_longjmp(XbCpu *c); /* xbp_sj.c */

/* ---- xbp_main.c ---- */
__declspec(noreturn) void xbp_stop(const char *kind, const char *detail, u32 value);
void xbp_tick_end(void); /* a frame was shown: the base's per-frame work and the pace */
u32 xbp_frame_number(void);

/* ---- xbp_xbe.c ---- */
typedef struct XbpXbe {
    u32 base, hdr_size, image_size, timestamp, cert, entry, tls, thunk, stack_commit, init_flags, nsec, secs;
} XbpXbe;
extern XbpXbe xbp_xbe;
int xbp_xbe_load(const u8 *file, u32 size); /* 1 loaded, 0 not an XBE, -1 another build than the tables' */
u32 xbp_xbe_section_load(u32 hdr);          /* XeLoadSection's work on the section header at hdr */
void xbp_xbe_section_unload(u32 hdr);

/* ---- xbp_disc.c: the disc's XDVDFS file system ---- */
typedef struct XbpDiscEnt {
    u32 sector, size, dir;
} XbpDiscEnt;
int xbp_disc_open(const char *iso);
int xbp_disc_find(const char *path, XbpDiscEnt *e); /* path below the disc's root ("media\\x.bin"; "" the root) */
int xbp_disc_entry(const XbpDiscEnt *d, u32 index, char *name, u32 cap, XbpDiscEnt *out); /* a folder's index-th entry */
u32 xbp_disc_sectors(void); /* the game partition's 2048-byte sectors */
u32 xbp_disc_read(const XbpDiscEnt *e, u32 off, void *dst, u32 n); /* bytes read */
u8 *xbp_disc_slurp(const char *path, u32 *size);

/* ---- xbp_kernel*.c ---- */
typedef u32 (*XbpK)(XbCpu *c); /* a kernel export's host body: its result in eax (the dispatcher pops the arguments) */
#define KARG(i) rd32(c->esp + 4u + 4u * (u32)(i))
void xbp_k_set(u32 ordinal, XbpK h);
void xbp_kernel_init(void);
void xbp_kernel_tls(u32 tls_dir);
u32 xbp_kernel_data(u32 ordinal);
void xbp_kernel_report(void);
void xbp_kmem_register(void);
void xbp_ksync_register(void);
void xbp_kio_register(void);
void xbp_kxc_register(void); /* xbp_kernel_xc.c: SHA-1 and HMAC */
void xbp_kmem_reserve(u32 phys_lo, u32 phys_hi);
u32 xbp_alloc(u32 size, u32 align, u32 lo, u32 hi, int top); /* physical address, or 0xFFFFFFFF */
u32 xbp_alloc_stack(u32 size);
void xbp_free(u32 addr); /* an xbp_alloc block back, by its physical or kernel address */
void xbp_kmem_report(void);
void xbp_ksync_report(void);
void xbp_kio_report(void);
int xbp_gstr(u32 addr, char *out, u32 cap);  /* a guest C string; its length */
int xbp_astr(u32 pstr, char *out, u32 cap);  /* a guest ANSI_STRING */

typedef struct XbpObj {
    u32 type;  /* XBP_OBJ_*: 0 free */
    u32 body;  /* the kernel object's bytes in guest memory (its dispatcher header first) */
    u32 a, b, c, d;
    u32 open_options;
    char name[120];
} XbpObj;
enum { XBP_OBJ_FREE, XBP_OBJ_EVENT, XBP_OBJ_MUTANT, XBP_OBJ_THREAD, XBP_OBJ_FILE, XBP_OBJ_DIR, XBP_OBJ_LINK, XBP_OBJ_HFILE };
u32 xbp_obj_new(u32 type, u8 header_type);
XbpObj *xbp_obj(u32 handle);
void xbp_obj_close(u32 handle);
int xbp_trace_files(void);
u32 xbp_disc_io_read(XbCpu *c, XbpObj *o);
void xbp_disc_io_poll(void);
void xbp_disc_io_cancel(u32 handle);
void xbp_disc_io_counts(u32 *reads, u64 *bytes);

/* ---- xbp_kernel_hdd.c: the hard disk over a host folder ---- */
int xbp_hdd_path(const char *full);
u32 xbp_hdd_open(const char *full, u32 ph, u32 iosb, u32 disp, u32 opts);
void xbp_hdd_close(XbpObj *o);
u32 xbp_hdd_rw(XbCpu *c, XbpObj *o, int write);
u32 xbp_hdd_query(XbCpu *c, XbpObj *o);
u32 xbp_hdd_full_info(const char *full, u32 info);
u32 xbp_hdd_set(XbCpu *c, XbpObj *o);
u32 xbp_hdd_rename(XbpObj *o, const char *dest, u32 iosb, int replace);
u32 xbp_hdd_list(XbCpu *c, XbpObj *o);
u32 xbp_hdd_volume(XbCpu *c);
u32 xbp_hdd_ioctl(XbCpu *c, XbpObj *o);
void xbp_hdd_report(void);

/* ---- xbp_hle.c: the cut libraries ---- */
int xbp_role_cut(u32 role);
void xbp_role(const XbpFn *f, XbCpu *c);
void xbp_libc(const XbpFn *f, XbCpu *c);
void xbp_libc_report(void);
int xbp_libc_output(XbCpu *c, u32 stream, u32 fmt, u32 ap, int wide); /* xbp_libc_fmt.c: characters out, or -1 */
extern const u32 xbp_dsound_stream_vt[]; /* a DirectSound stream's (offset, vtable) words, 0xFFFFFFFF ends */
int xbp_dsound_role(const XbpFn *f, XbCpu *c, u32 *ret);
void xbp_dsound_report(void);
int xbp_event_signal(u32 handle); /* xbp_kernel_sync.c: NtSetEvent from the host */
void xbp_apc_io(XbCpu *c, u32 iosb); /* xbp_kernel_apc.c: a finished NtReadFile/NtWriteFile queues its APC */
int xbp_apc_deliver(XbCpu *c);       /* the running thread's APCs run (an alertable wait); 1 if any did */
void xbp_apc_register(void);
void xbp_apc_report(void);
extern const u32 xbp_libc_flsbuf, xbp_libc_flswbuf; /* the title's _flsbuf and _flswbuf (0: not named) */
void xbp_hle_report(void);

#endif
