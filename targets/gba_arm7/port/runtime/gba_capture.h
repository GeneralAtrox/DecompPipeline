#ifndef GBA_CAPTURE_H
#define GBA_CAPTURE_H

#include "gba.h"

/* GBAP v1: eight-byte magic/version, then 160 records. Each record starts with
 * flags (VRAM=1, PRAM=2, OAM=4), LCD registers 0..0x55, and four little-endian
 * signed affine origins. Changed banks follow in flag order. Line 0 has all banks. */
#define GBA_PACK_MAGIC "GBAP\1\0\0\0"
enum {
    GBA_PACK_HEADER = 8, GBA_PACK_LINE = 1 + GBA_LCD_IO + 16,
    GBA_PACK_MAX = GBA_PACK_HEADER + GBA_H * (GBA_PACK_LINE + GBA_VRAM + GBA_PRAM + GBA_OAM)
};
void gba_capture_begin(Gba *g);
void gba_capture_end(Gba *g);

#endif
