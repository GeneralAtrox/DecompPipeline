/* xemu (Xenon) triage models (environment variable XEMU_MODEL, a comma list; x360_xemu.py --model): each puts an
 * older oracle's rule in place of the current one, so a disagreement it removes has that oracle's age as its cause,
 * not xemu. Harnesses keep the bytes of the oracle that stamped them; Too Human's 2026-10-23 ones predate both.
 *  - "ghnan": NaN results as Ghidra made them before TcNaN (2026-10-24): every NaN a load-single or an arithmetic
 *    step with a NaN operand makes is the canonical 0x7ff8000000000000, and an invalid operation with no NaN operand
 *    gives 0xfff8000000000000 (xe_fpu.c asks xe_model_ghnan);
 *  - "callread": a call record's stack doubleword as TcOracle.callRecord read it before 2026-11-01 (911afaad): its
 *    bytes up to the first one no store or load of the run touched, then 0 (Ghidra's read stops at uninitialized
 *    memory). Tracked over the top XE_WIN bytes of the stack; outside them every byte counts as touched. */
#include <string.h>
#include "xe.h"

#define XE_WIN 0x20000u
#define XE_WIN_LO (0x70100000u - XE_WIN)

int xe_model_ghnan, xe_model_callread;
static u8 g_touched[XE_WIN / 8];

void xe_model_parse(const char *list)
{
    xe_model_ghnan = strstr(list, "ghnan") != NULL;
    xe_model_callread = strstr(list, "callread") != NULL;
}

void xe_touch_reset(void)
{
    if (xe_model_callread) memset(g_touched, 0, sizeof g_touched);
}

void xe_touch(u32 a, int size)
{
    if (!xe_model_callread) return;
    for (u32 i = 0; i < (u32)size; i++) {
        u32 o = a + i - XE_WIN_LO;
        if (o < XE_WIN) g_touched[o >> 3] |= (u8)(1u << (o & 7));
    }
}

static int touched(u32 a)
{
    u32 o = a - XE_WIN_LO;
    return o >= XE_WIN || (g_touched[o >> 3] >> (o & 7) & 1);
}

/* the doubleword v read at a, as the call record of the model reads it */
u64 xe_callread(u32 a, u64 v)
{
    if (!xe_model_callread) return v;
    for (u32 k = 0; k < 8; k++)
        if (!touched(a + k)) return k ? v & ~(~0ull >> (8 * k)) : 0;
    return v;
}
