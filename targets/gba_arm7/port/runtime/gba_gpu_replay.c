#include "gba_capture.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint8_t vram[GBA_VRAM], pram[GBA_PRAM], oam[GBA_OAM];
static uint32_t pixels[GBA_H][GBA_W];

static int render(FILE *in, unsigned plant)
{
    uint8_t row[GBA_PACK_LINE], magic[GBA_PACK_HEADER];
    GbaLine line = {vram, pram, oam, row + 1, {{0}}};
    if (fread(magic, 1, sizeof magic, in) != sizeof magic || memcmp(magic, GBA_PACK_MAGIC, sizeof magic))
        return 0;
    for (unsigned y = 0; y < GBA_H; ++y) {
        if (fread(row, 1, sizeof row, in) != sizeof row || row[0] > 7 || (!y && row[0] != 7))
            return 0;
        if (((row[0] & 1) && fread(vram, 1, sizeof vram, in) != sizeof vram) ||
            ((row[0] & 2) && fread(pram, 1, sizeof pram, in) != sizeof pram) ||
            ((row[0] & 4) && fread(oam, 1, sizeof oam, in) != sizeof oam))
            return 0;
        for (unsigned b = 0; b < 2; ++b)
            for (unsigned axis = 0; axis < 2; ++axis)
                line.origin[b][axis] = gba_sign28(gba_le32(row + 1 + GBA_LCD_IO + b * 8 + axis * 4));
        gba_ppu_line(&line, y, pixels[y], plant);
    }
    return fgetc(in) == EOF && !ferror(in);
}

int gba_gpu_replay(int argc, char **argv)
{
    FILE *in, *out;
    unsigned plant = 0;
    int ok;
#ifdef GBA_REPLAY_TESTS
    if (argc == 5 && !strcmp(argv[3], "--plant")) {
        if (!strcmp(argv[4], "window")) plant = 1;
        else if (!strcmp(argv[4], "effects")) plant = 2;
        else return 2;
        argc = 3;
    }
#endif
    if (argc != 3) {
        fputs("usage: gba_gpu_replay gba_scanlines.bin output.rgba\n", stderr);
        return 2;
    }
    if (fopen_s(&in, argv[1], "rb")) {
        fputs("cannot open GBA scanline pack\n", stderr);
        return 1;
    }
    ok = render(in, plant);
    fclose(in);
    if (!ok) {
        fputs("invalid or truncated GBA scanline pack\n", stderr);
        return 1;
    }
    if (fopen_s(&out, argv[2], "wb")) {
        fputs("cannot open replay output\n", stderr);
        return 1;
    }
    ok = fwrite(pixels, 1, sizeof pixels, out) == sizeof pixels;
    if (fclose(out)) ok = 0;
    return ok ? 0 : 1;
}
