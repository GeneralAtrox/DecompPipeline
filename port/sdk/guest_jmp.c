/* Platform layer: the guest's setjmp and longjmp (SHC's runtime pair, and any copy of the same shape), the kit's
 * answer for the library naming's shape rows (targets/dreamcast_sh4/tools/libshape.py names them guest_setjmp and
 * guest_longjmp, a second copy guest_setjmp_b and guest_longjmp_b, wherever the code saves r8..r15 and PR into a
 * block, or loads them back and returns).
 *
 * The jump itself is runtime/tx/tx_jmp.c's: every translated call to a setjmp is a host setjmp in its caller's frame
 * (tc_rt.h tc_setjmp_site), and guest_longjmp goes back there with the value, which the caller takes as setjmp's
 * result (0 included, as SHC's longjmp leaves it). guest_setjmp returns 0, as the original does on its first return;
 * it does not fill the guest's jump buffer (the port keeps what a longjmp needs), so guest code that reads the
 * buffer's words itself would see what was there before. No game known to the kit does.
 *
 * Needs from the game's headers: none. Plain C types only, so a game whose registry has these names gets this module
 * without a hand step (port/tools/sdk_auto.py).
 * Needs game.json: translator_c. (the jump is the translator C runtime's: runtime/tx/tx_jmp.c) */
#include "game.h"
#include "platform.h"

u32 guest_setjmp(u32 env)
{
    (void)env;
    return 0;
}

u32 guest_longjmp(u32 env, u32 value)
{
    return port_guest_longjmp(env, value);
}

/* A second copy of the same shape (libshape.py names it _b, Dynamite Cop's other runtime's): the same answer. */
u32 guest_setjmp_b(u32 env) { return guest_setjmp(env); }

u32 guest_longjmp_b(u32 env, u32 value) { return guest_longjmp(env, value); }

u32 guest_fiber_jump(u32 env, u32 value) { return port_guest_fiber_jump(env, value); }
