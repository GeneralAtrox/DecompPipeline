#pragma once
#include "pal.h"

typedef struct {
    unsigned width, height;
    const u16 *pixels;
} PalSprite;
extern PalSprite pal_sprites[PAL_COUNT];
extern const u16 *pal_font;
extern const u8 *pal_editor_rom;
extern unsigned char pal_advance[95];
void pal_blend_hd(u32 *out, const u32 *src, int width, int height, int x, int y);
