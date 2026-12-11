/* Platform layer: the SHC compiler's register-ABI division and block-move helpers (the long-division and move
 * routines an SHC-built game calls for /, % and struct copies), written from their disassembly. Needs from the game's
 * headers: the registry names below, g_errno and SHC_ERRNO_DIV0. Needs kit modules: shc_move. (the block moves, which
 * need nothing from the game's headers, live there so a game the library matcher named gets them without a hand step) Each is bit-exact with the original machine code
 * over its contract, including the overlap order of the moves (checked against xemu running the original bytes).
 *
 * Division: the dividend is r1, the divisor r0 (the prototypes list the divisor first). A zero divisor stores
 * SHC_ERRNO_DIV0 in g_errno and returns 0. The quotient is truncated toward zero; INT_MIN / -1 is INT_MIN and
 * INT_MIN % -1 is 0 (the div1 chain wraps; the host's idiv would trap). */
#include "game.h"
#include "platform.h"

s32 Shc_DivLs(s32 divisor, s32 dividend)
{
    if (divisor == 0) {
        g_errno = SHC_ERRNO_DIV0;
        return 0;
    }
    if (divisor == -1) return (s32)(0u - (u32)dividend);
    return dividend / divisor;
}

u32 Shc_DivLu(u32 divisor, u32 dividend)
{
    if (divisor == 0u) {
        g_errno = SHC_ERRNO_DIV0;
        return 0u;
    }
    return dividend / divisor;
}

s32 Shc_ModLs(s32 divisor, s32 dividend)
{
    if (divisor == 0) {
        g_errno = SHC_ERRNO_DIV0;
        return 0;
    }
    if (divisor == -1) return 0;
    return dividend % divisor;
}

u32 Shc_ModLu(u32 divisor, u32 dividend)
{
    if (divisor == 0u) {
        g_errno = SHC_ERRNO_DIV0;
        return 0u;
    }
    return dividend % divisor;
}

/* SH-4 shld by a register: a count >= 0 shifts left by count & 31; a negative one shifts right (logical) by
 * 32 - (count & 31), or clears the word when count & 31 is 0. */
static u32 shld(u32 value, s32 count)
{
    if (count >= 0) return value << (count & 31);
    return (count & 31) == 0 ? 0u : value >> (32 - (count & 31));
}

/* Shc_BitfieldStore: a bit field write. spec (r1) = shift << 8 | width, shift counted from the word's most
 * significant bit (SHC allocates bit fields from the top); value (r0), word (r2). The field's bits of *word become
 * value's low width bits through an xor of the old and new field; returns value cut to width. Each step is the
 * original's shld, so out-of-range specs give its results too. */
u32 Shc_BitfieldStore(u32 value, u32 spec, u32 *word)
{
    u32 old = *word, width = spec & 0xffu, shift = (spec >> 8) & 0xffu;
    s32 up = (s32)(32u - width);
    u32 field = shld(value, up);
    u32 diff = shld(shld(old, (s32)shift) ^ field, -up);
    field = shld(field, -up);
    *word = shld(diff, up - (s32)shift) ^ old;
    return field;
}
