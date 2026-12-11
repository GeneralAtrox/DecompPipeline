/* What a translated function's port form (tools/gc_port_form.py) includes: the judge form's interface (tc_rt.h) plus the
 * kit's running stack pointer and the shape of a thunk. Each gen/fn_ADDR.c holds a static fn_ADDR(u32 tc_spe, ...) whose
 * stack literals are relative to tc_spe, and gx_ADDR, the thunk tc_call reaches it through. */
#ifndef GC_PORT_H
#define GC_PORT_H

#include "tc_rt.h"

/* The guest stack pointer (r1) of the running function: a thunk takes its callee's entry r1 from here and lowers it by
 * the callee's frame while the body runs. One guest thread for now (the OS's threads are host work still to come). */
extern u32 gc_sp;
extern u32 gc_in_r12; /* r12 the current call passed (TcArgs.r12): tc_inr(12u) */

/* Recursive translations hold r1 in PxState. Calls out of a recursive body start on that frame. */
static inline u32 gc_call_sp(u32 sp, u32 target, const TcArgs *args)
{
    u32 saved = gc_sp;
    gc_sp = sp;
    u32 result = tc_call(target, args);
    gc_sp = saved;
    return result;
}

static inline f64 gc_callf_sp(u32 sp, u32 target, const TcArgs *args)
{
    u32 saved = gc_sp;
    gc_sp = sp;
    f64 result = tc_callf(target, args);
    gc_sp = saved;
    return result;
}

typedef struct GcRet {
    u32 r3, r4; /* r3 (and r4 for a 64-bit result) */
    f64 f1;
    u32 kind;   /* 0 nothing returned, 1 r3, 2 f1, 3 r3:r4, 4 r3 and f1 */
} GcRet;

/* f1 at the return of a body typed u32 whose return the translator could not settle (r3 and f1 both written): its
 * tc_xrf(1u, f1) sets it, its thunk hands it back beside r3 (kind 4). */
extern f64 gc_rf1;
extern f64 gc_rf2; /* f2 a body hands back at exit (tc_xrf(2u, f2)); gc_call.c keeps it for tc_lastf2() */

typedef void (*GcThunk)(const TcArgs *a, GcRet *o);

/* One entry of gen/tables.c: a translated function (fn set) or a host role (fn NULL; role GC_ROLE_*, arg its operand). */
typedef struct GcFn {
    u32 addr;
    GcThunk fn;
    u32 role;
    u32 arg;
} GcFn;

/* Host roles (gen_gc.ROLE_IDS). CTX_SAVE wraps its translated body (fn set); the others replace theirs (fn NULL). */
enum { GC_ROLE_NONE, GC_ROLE_TB64, GC_ROLE_TB32, GC_ROLE_TB_SPIN, GC_ROLE_MUSYX, GC_ROLE_U64, GC_ROLE_IRQ_OFF, GC_ROLE_IRQ_ON,
       GC_ROLE_IRQ_RESTORE, GC_ROLE_CTX_SAVE, GC_ROLE_CTX_LOAD, GC_ROLE_MTDEC, GC_ROLE_MFDEC, GC_ROLE_COUNT };

/* The body the port form gives an empty loop that waits on memory (gc_irq.c): interrupts are taken there */
void gc_spin(void);

extern const GcFn gc_fn_table[];
extern const unsigned gc_fn_count;
extern const char gc_game_id[], gc_game_name[];
extern const u32 gc_entry, gc_stack_top, gc_musyx_lo, gc_musyx_hi;
extern const int gc_dsp_ax;
extern const int gc_dsp_zelda;

typedef struct GcRelSection {
    u32 module, index, address, size, executable;
} GcRelSection;

extern const GcRelSection gc_rel_sections[];
extern const unsigned gc_rel_section_count;
u32 gc_rel_addr(u32 address);
u32 gc_rel_entry(u32 address);

#endif
