/* Native startup: flying facets assemble around a lit planet and two inclined rings. */
#include <stdlib.h>
#include <string.h>
#include "host.h"
#include "present_cpu.h"
#include "scene.h"
#include "pal.h"
#include "startup.h"
int sat_intro_enabled, sat_menu_enabled, sat_intro_sound;
int sat_standalone, sat_quitting, sat_intro_hd, sat_menu_hd;
void sat_frontend_quit(void) { sat_quitting = 1; }
/* Interpolate the original 2D artwork along the lower-contrast diagonal.
   RGB channels fit in two packed lanes with five spare bits for the weights. */
static u32 weighted(u32 a, int wa, u32 b, int wb, u32 c, int wc, int shift)
{
    unsigned rb = (a & 0xff00ff) * wa + (b & 0xff00ff) * wb + (c & 0xff00ff) * wc;
    unsigned g = (a & 0xff00) * wa + (b & 0xff00) * wb + (c & 0xff00) * wc;
    return ((rb >> shift) & 0xff00ff) | ((g >> shift) & 0xff00);
}
static int difference(u32 a, u32 b)
{
    return abs((int)(a >> 16) - (int)(b >> 16)) + abs((int)(a >> 8 & 255) - (int)(b >> 8 & 255)) +
           abs((int)(a & 255) - (int)(b & 255));
}
static u32 interpolate(u32 a, u32 b, u32 c, u32 d, int diagonal, int x, int y)
{
    if (diagonal > 0)
        return x >= y ? weighted(a, 8 - x, b, x - y, d, y, 3) : weighted(a, 8 - y, c, y - x, d, x, 3);
    if (diagonal < 0)
        return x + y <= 8 ? weighted(a, 8 - x - y, b, x, c, y, 3)
                          : weighted(d, x + y - 8, b, 8 - y, c, 8 - x, 3);
    u32 top = weighted(a, 8 - x, b, x, 0, 0, 3), bottom = weighted(c, 8 - x, d, x, 0, 0, 3);
    return weighted(top, 8 - y, bottom, y, 0, 0, 3);
}
static void enlarge_art(u32 *out, int opacity)
{
    const u32 *src = scene_pixels();
    const int stride = SCENE_W * INTRO_HD_SCALE, height = SCENE_H * INTRO_HD_SCALE;
    for (int y = -1; y < SCENE_H; ++y) {
        const u32 *upper = src + (y < 0 ? 0 : y) * SCENE_W;
        const u32 *lower = src + (y + 1 < SCENE_H ? y + 1 : y) * SCENE_W;
        for (int x = 4; x < 325; ++x) {
            int left = x < 5 ? 5 : x, right = x == 324 ? 324 : x + 1;
            u32 a = upper[left], b = upper[right], c = lower[left], d = lower[right];
            int ad = difference(a, d), bc = difference(b, c);
            int diagonal = ad * 2 < bc ? 1 : bc * 2 < ad ? -1 : 0;
            for (int j = 0; j < 4; ++j) {
                int row = y * 4 + 2 + j;
                if ((unsigned)row >= (unsigned)height)
                    continue;
                u32 *dst = out + row * stride;
                if (x == 4)
                    memset(dst, 0, 20 * sizeof *dst);
                if (x == 324)
                    memset(dst + 325 * 4, 0, 20 * sizeof *dst);
                for (int k = 0; k < 4; ++k) {
                    int col = x * 4 + 2 + k;
                    if (col < 20 || col >= 325 * 4)
                        continue;
                    u32 pixel = interpolate(a, b, c, d, diagonal, 2 * k + 1, 2 * j + 1);
                    dst[col] =
                        opacity == 32 ? pixel : weighted(pixel, opacity, dst[col], 32 - opacity, 0, 0, 5);
                }
            }
        }
    }
}
/* Repeat the same 112-line material as the PAL plate and apply its brightness ramp. */
static void draw_hd_metal(u32 *out, const u32 *tile, int lift)
{
    const int width = 320 * INTRO_HD_SCALE, tile_height = 112 * INTRO_HD_SCALE;
    const int stride = SCENE_W * INTRO_HD_SCALE, margin = 5 * INTRO_HD_SCALE;
    for (int y = 0; y < SCENE_H * INTRO_HD_SCALE; ++y) {
        u32 *row = out + y * stride;
        if (y >= tile_height) {
            memcpy(row, row - tile_height * stride, stride * sizeof *row);
            continue;
        }
        memset(row, 0, margin * sizeof *row);
        memset(row + margin + width, 0, margin * sizeof *row);
        for (int x = 0; x < width; ++x) {
            u32 c = tile[y * width + x];
            unsigned r = ((c >> 16) & 255) + lift, g = ((c >> 8) & 255) + lift, b = (c & 255) + lift;
            row[margin + x] = (r > 255 ? 255 : r) << 16 | (g > 255 ? 255 : g) << 8 | (b > 255 ? 255 : b);
        }
    }
}
static void composite_hd_art(u32 *out, const u32 *art, int frame, int fade)
{
    const unsigned width=SCENE_W*INTRO_HD_SCALE;
    for (unsigned y=0; y<SCENE_H*INTRO_HD_SCALE; ++y) {
        /* The planet and copyright enter three fields after the lettering. */
        if ((frame<312 || frame>=479) && (y<132*INTRO_HD_SCALE || y>=220*INTRO_HD_SCALE)) continue;
        for (unsigned x=5*INTRO_HD_SCALE; x<325*INTRO_HD_SCALE; ++x) {
            unsigned i=y*width+x, pixel=art[i], alpha=pixel>>24;
            if (!alpha) continue;
            if (!fade && alpha==255) { out[i]=pixel & 0xffffff; continue; }
            u32 background=out[i], rgb=0;
            for (int shift=0; shift<=16; shift+=8) {
                unsigned c=((pixel>>shift)&255)+fade;
                if (c>255) c=255;
                rgb |= ((c*alpha+((background>>shift)&255)*(255-alpha)+127)/255)<<shift;
            }
            out[i]=rgb;
        }
    }
}
void scene_startup_frame(int frame, u32 *hd)
{
    if (frame >= 309) {
        int fade = frame == 309   ? 249
                   : frame <= 322 ? 249 - (frame - 310) * 5
                   : frame <= 333 ? 189 - (frame - 322) * 6
                   : frame <= 342 ? 123 - (frame - 333) * 7
                   : frame <= 348 ? 60 - (frame - 342) * 8
                                  : 0;
        int metal = frame < 350 ? fade : frame < 366 ? (350 - frame) * 4 : -64;
        scene_clear(0);
        for (int y = 0; y < SCENE_H; y += 112)
            pal_sprite(PAL_METAL, 5, y, 0, metal);
        const u32 *art = hd ? pal_hd_art() : NULL;
        if (art) {
            if (frame==309) pal_flash(frame);
            const u32 *plate = pal_hd_metal();
            if (plate && frame > 309)
                draw_hd_metal(hd, plate, metal + 64);
            else
                enlarge_art(hd, 32);
            composite_hd_art(hd,art,frame,fade);
            return;
        }
        pal_sprite(PAL_WORDMARK, 69, 134, 0, fade);
        if (frame >= 312 && frame < 479) {
            pal_sprite(PAL_PLANET, 91, 32, 0, fade);
            pal_sprite(PAL_COPYRIGHT, 57, 228, 0, fade);
        }
        if (frame == 309)
            pal_flash(frame);
    } else if (frame >= 286) {
        pal_flash(frame);
    } else {
        if (!pal_intro(frame, hd) || frame < 282)
            return;
        if (hd) {
            scene_clear(0);
            pal_sprite(PAL_SILVER, 85, 30, 0, 0);
            enlarge_art(hd, (frame - 280) / 2 * 6);
        } else {
            pal_flash(frame);
        }
        return;
    }
    if (hd)
        enlarge_art(hd, 32);
}
void sat_frontend_intro(int sound)
{
    if (!pal_available() || !scene_open())
        return;
    sat_intro_sound = sound;
    if (sound)
        scene_sound(SOUND_BOOT);
    u32 *hd = NULL;
    int previous = -1, previous_scale = 0;
    u64 start = host_ticks(1000000);
    while (!sat_quitting) {
        u64 now = host_ticks(1000000);
        float t = (float)(now - start) / 1000000.f;
        if (t >= 9.6f)
            break;
        gfx_pump();
        HostPad pad = {0};
        host_frontend_pad(&pad);
        if (pad.buttons & (HOST_PAD_START | HOST_PAD_A | HOST_PAD_B))
            break;
        if (sat_intro_hd && !hd) {
            hd = malloc(SCENE_W * SCENE_H * INTRO_HD_SCALE * INTRO_HD_SCALE * sizeof *hd);
            if (!hd)
                sat_intro_hd = 0;
        }
        int scale = sat_intro_hd ? INTRO_HD_SCALE : 1;
        int frame = (int)((now - start) / 20028);
        int key = frame >= 366 && frame < 479 ? 366 : frame;
        if (previous != key || previous_scale != scale) {
            scene_startup_frame(frame, sat_intro_hd ? hd : NULL);
            previous = key;
            previous_scale = scale;
        }
        cpu_present(sat_intro_hd ? hd : scene_pixels(), SCENE_W * scale, SCENE_H * scale);
        u64 end = host_ticks(1000000);
        if (end - now < 16667)
            pace_sleep_us(16667 - (end - now));
    }
    pal_close_hd_art();
    free(hd);
    scene_sound(-1);
    scene_close();
}
