/* Platform layer: the SHC compiler's block-move helpers (struct copies and the library's word and byte moves), written
 * from their disassembly; any SHC-built game links the same ones. Each is bit-exact with the original machine code over
 * its contract, including the overlap order of the moves (checked against xemu running the original bytes).
 * Needs from the game's headers: none. The prototypes use plain C types only, so a game whose registry has these names
 * (the library matcher's names count: targets/dreamcast_sh4/tools/libmatch.py) gets this module without a hand step
 * (port/tools/sdk_auto.py); shc_long and shc_rt bring it with them. Dynamite Cop, 2026-12-08: its Shc_QuickMoveWords,
 * 30,139 struct copies by vblank 450, was a logging stub, the copies never happened, and a float left at -2.0 was read
 * as a pointer (fault at 0xc000000c).
 *
 * Moves: size bytes (r0) from src (r2) to dst (r1). The word moves need src and dst word aligned. */
#include "game.h"
#include "platform.h"

/* Shc_BlockCopy is the block move the compiler emits for a struct assignment: size bytes (r0) from src (r2) to dst
 * (r1); the original copies words, unrolled, and the sizes it gets are multiples of 4. */
void Shc_BlockCopy(u32 size, void *dst, const void *src) { memmove(dst, src, size); }

/* Shc_QuickMove: size <= 64 goes through a jump table into an unrolled word copy, highest word first, each word read
 * then written (size a multiple of 4: the table is indexed by size itself); a larger size copies size / 4 words
 * lowest first (the bytes past the last whole word are not copied). */
void Shc_QuickMove(u32 size, void *dst, const void *src)
{
    u32 *d = (u32 *)dst;
    const u32 *s = (const u32 *)src;
    if (size <= 64u) {
        for (u32 i = size / 4u; i-- > 0u;) d[i] = s[i];
    } else {
        for (u32 i = 0; i < size / 4u; i++) d[i] = s[i];
    }
}

/* Shc_QuickMoveWords / Shc_QuickMoveWordsR3: an unrolled word copy for size <= 64 (a multiple of 4), highest word
 * first, each word read before the word above it is written (the chain loads one word ahead). The chain keeps
 * alternate words in r0 and r3, so the compiler calls QuickMoveWords for an even word count and QuickMoveWordsR3 for
 * an odd one (the other entry would store a register's leftover value in the last word). */
static void move_words_down(u32 size, u32 *d, const u32 *s)
{
    u32 n = size / 4u;
    if (n == 0u) return;
    u32 next = s[n - 1u];
    for (u32 i = n; i-- > 0u;) {
        u32 cur = next;
        if (i > 0u) next = s[i - 1u];
        d[i] = cur;
    }
}

void Shc_QuickMoveWords(u32 size, void *dst, const void *src, u32 unusedR3)
{
    (void)unusedR3;
    move_words_down(size, (u32 *)dst, (const u32 *)src);
}

void Shc_QuickMoveWordsR3(u32 size, void *dst, const void *src, u32 unusedR3)
{
    (void)unusedR3;
    move_words_down(size, (u32 *)dst, (const u32 *)src);
}

/* Shc_SlowMove: a byte copy, lowest byte first (any alignment; size 0 copies nothing). */
void Shc_SlowMove(u32 size, void *dst, const void *src)
{
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    for (u32 i = 0; i < size; i++) d[i] = s[i];
}

/* Shc_SlowStrCpy: strcpy (r1 to r0). Word aligned on both sides it copies whole words while a word has no zero byte,
 * then bytes up to the terminator; otherwise bytes. Either way the bytes written are the string and its terminator. */
void Shc_SlowStrCpy(char *dst, const char *src)
{
    u32 i = 0;
    while ((dst[i] = src[i]) != 0) i++;
}

/* Sh4_CopyWords: an SDK block copy with no library name yet (dst r4, src r5, size r6; a game binds its address with a
 * game.json hardware row). With dst, src and size all multiples of 8 it moves 8 bytes at a time through the FPU's
 * pair moves (fschg), otherwise one word at a time; either way size / 4 words, lowest first. The bytes past the last
 * whole word are not copied; a size under 4 (the dt loop on the console would run 2^32 times) copies nothing. */
void Sh4_CopyWords(u32 *dst, const u32 *src, u32 size)
{
    for (u32 i = 0; i < size / 4u; i++) dst[i] = src[i];
}

/* Sh4_CopyAligned: an SDK block copy with no library name yet (dst r4, src r5, size r6; bound as Sh4_CopyWords is).
 * It moves size bytes, lowest first, in the widest unit that dst, src and size are all multiples of: 8 bytes through
 * the FPU's pair moves (fschg), else 4, 2 or 1 (each unit read whole before it is written). A size of 0 (the dt
 * loop on the console would run 2^32 times) copies nothing. */
void Sh4_CopyAligned(void *dst, const void *src, u32 size)
{
    u32 bits = (u32)(uintptr_t)dst | (u32)(uintptr_t)src | size;
    u32 unit = !(bits & 7u) ? 8u : !(bits & 3u) ? 4u : !(bits & 1u) ? 2u : 1u;
    u8 *vram = port_texture_window((u32)(uintptr_t)dst, size), *d = vram ? vram : dst, t[8];
    const u8 *s = src;
    for (u32 i = 0; i < size; i += unit) {
        for (u32 k = 0; k < unit; k++) t[k] = s[i + k];
        for (u32 k = 0; k < unit; k++) d[i + k] = t[k];
    }
    if (vram) port_texture_written((u32)(uintptr_t)dst, size);
}
