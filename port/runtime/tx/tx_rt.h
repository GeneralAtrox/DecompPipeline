/* Translator C in the port (tools/tx_port.py): what its generated glue uses of tx_rt.c. Plain C types only: the
 * glue includes this beside the judged runtime's tc_rt.h (a function's own file) or the port's game.h (tc_call's
 * glue), which each define u32 and the rest. */
#ifndef TX_RT_H
#define TX_RT_H

#include <stdint.h>

/* A slot unit's translator C (overlay.h) adds this to the addresses it takes off its own position; tc_call sets it
 * to the unit's delta (loaded base - the base it was analysed at) for the length of a call into the unit. */
extern uint32_t tx_ovl_delta;

/* tc_rt.h's TcArgs, the same layout: r[0..3] = r4..r7, fr[0..7] = fr4..fr11, s[0..7] = the stack words at the
 * call's r15, rlo[0..3] = r0..r3 */
typedef struct {
    uint32_t r[4];
    float fr[8];
    uint32_t s[8];
    uint32_t rlo[4];
} PortTcArgs;
uint32_t port_tx_branch_target(uint32_t target, PortTcArgs *args); /* a direct branch or argument-setting thunk */
const PortTcArgs *port_hook_args(void); /* in a before hook: the arguments of the call */

typedef struct {
    uint32_t r0;
    float fr0;
} PortTcRet;

typedef void (*PortTcGlue)(const PortTcArgs *a, PortTcRet *o);
float port_tx_fr_arg(int reg);
void port_tx_scratch_result(PortTcRet *o);
/* A call to one of the boot ROM's system-call entries (runtime/bios_dc.c): 1 when answered (o set), else 0. */
int port_bios_call(uint32_t target, const PortTcArgs *a, PortTcRet *o);
void port_tx_interrupt_call(uint32_t target); /* no arguments, preserves the interrupted call's state */
void port_gdfs_server_scope(int delta); /* generated guest GDFS server entry (+1) and return (-1) */

typedef struct {
    uint32_t addr;
    PortTcGlue fn;
} PortTcRow;

typedef struct {
    const PortTcRow *rows;
    const int *n;
} PortTcChunk;

/* A translated function's frame on the guest stack: args bytes above the returned sp for its stack arguments, frame
 * bytes below it for what its body pushes. port_tx_leave(sp, args) gives them back. Called
 * from tc_call's glue, the frame's first 8 words are the call's stack words (TcArgs.s), named or not. */
uint32_t port_tx_enter(uint32_t frame, uint32_t args);
void port_tx_leave(uint32_t sp, uint32_t args);
uint32_t *port_tx_floor(void); /* the innermost frame's floor (tx_jmp.c puts it back at a longjmp) */
uint32_t *port_tx_top(void);   /* the running stack's top (tx_rt.c caller_stack): a guest thread's own (guest_ctx.c) */
void port_tx_wr32(uint32_t addr, uint32_t value);
float port_tx_u2f(uint32_t bits);
uint32_t port_tx_f2u(float value);
/* What the last tc_call returned (r0 and fr0): a judged body the translator wrote as returning nothing, whose every
 * exit is a call's tail, returns it (tools/tx_port.py tail_return). */
uint32_t port_tx_last_r0(void);
float port_tx_last_fr0(void);
/* A float callee's result for the judged C: tc_call returns its bits as r0 (the C reads `fr0 = u2f(r0)`), and fr0 of
 * the FPU state (sh4_fr) holds it, as tc_rt.h's tc_call leaves it. The glue calls this. */
void port_tx_set_fr0(float value);
/* Marks the running translated body as one that keeps the whole FPU as state (1) or not (0); returns the mark it
 * replaces, which the glue restores when the body returns. */
int port_tx_fpu_whole(int whole);
/* r0..r3 as translator C had them at its last tc_call (the registry prototype carries no such registers), for the
 * translated callee's body; reading them clears them, so a call from readable C finds 0. */
void port_tx_take_rlo(uint32_t *lo);
/* The caller's stack argument at stack+off (32 and up: past the 8 words a TcArgs block carries). */
uint32_t port_tx_stack_word(const PortTcArgs *a, uint32_t off);

/* sh4_rt.c's fr0..fr15 and r4..r14 (as bits): tx_rt.c writes a call's arguments there, tc_rt.h's inline sh4_fr and sh4_r
 * read them; port_tx_spin_on: a spin word is named (tx_rt.c's rd32 then looks it up). */
extern uint32_t port_sh4_fr[16];
extern uint32_t port_sh4_gs[7];
extern uint32_t port_sh4_ro[4];
extern uint32_t port_sh4_lo[4];
extern volatile int port_tx_spin_on;
extern uint32_t port_tx_spin_bits, port_tx_spin_mask; /* tx_spin.c: rd32's out-of-line pattern (SPG_STATUS, spin words) */
uint32_t port_tx_rd32_slow(uint32_t addr);
uint32_t port_tx_spin_read(uint32_t addr, uint32_t value); /* tx_spin.c: rd32's value through the spin words */
extern uint32_t port_tx_call_seq; /* tx_rt.c's guest calls so far; tx_spin.c: a call made after one ended, a poll */
void port_tx_poll_call(uint32_t target, const PortTcArgs *a, uint32_t r0, uint32_t seq);

#endif
