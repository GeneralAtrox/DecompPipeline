/* Platform layer: Shinobi's G2 bus FIFO checks (syG2FifoIsEmpty, syG2AicaFifoIsEmpty and the waits built on them).
 *
 * On the console a write to the G2 bus (AICA registers and sound RAM, the expansion port) passes a FIFO, and the
 * library tests the system bus FIFO status register (SB_FFST, 0xa05f688c) before it touches the bus again: bit 5 set
 * means the G2 FIFO still holds data, bit 0 the same for the AICA side. Each check stores 1 through its argument when
 * the FIFO is empty, 0 when it is not, and returns 0; each wait calls its check until the answer is 1 and counts one
 * wait in the library's work area. The port writes the AICA model and guest RAM at once: there is no FIFO, it is
 * always empty, so a check answers 1 and a wait returns at once (seen in Dynamite Cop, whose G2 FIFO wait polled
 * the check forever while the check had no body).
 *
 * Needs from the game's headers: none. The prototypes use plain C types only, so a game whose registry has these
 * names from the library matcher (targets/dreamcast_sh4/tools/libmatch.py) gets this module without a hand step
 * (port/tools/sdk_auto.py). */
#include "game.h"
#include "platform.h"

#define FIFO_EMPTY 1

s32 syG2FifoIsEmpty(s32 *empty)
{
    *empty = FIFO_EMPTY;
    return 0;
}

s32 syG2AicaFifoIsEmpty(s32 *empty)
{
    *empty = FIFO_EMPTY;
    return 0;
}

s32 syG2FifoWaitEmpty(void) { return 0; }

s32 syG2AicaFifoWaitEmpty(void) { return 0; }
