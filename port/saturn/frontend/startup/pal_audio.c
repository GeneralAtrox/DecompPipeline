#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "pal.h"

/* Native translation of the PAL startup effect program. The six biquads share the
   SCSP's signed 24-bit signal range and round each product before accumulating. */
typedef struct {
    int x1, x2, y1, y2;
} Biquad;

static int product(int signal, int gain) { return (int)(((long long)signal * gain) >> 12); }
static int clip24(int x) { return min(8388607, max(-8388608, x)); }
static int filter(Biquad *f, int x, const s16 *k)
{
    int y = clip24(2 * (product(f->x2, k[2]) + product(f->x1, k[1]) + product(x, k[0]) + product(f->y1, k[3]) +
                        product(f->y2, k[4])));
    f->x2 = f->x1;
    f->x1 = x;
    f->y2 = f->y1;
    f->y1 = y;
    return y;
}
/* SRAM uses an 11-bit mantissa and a shared sign/exponent bit. Round the
   internal value to the precision it retains across a write/read pair. */
static int delay_value(int value)
{
    int magnitude = value < 0 ? ~value : value;
    int clear = 0;
    while (magnitude >= 4096) {
        magnitude >>= 1;
        ++clear;
    }
    return (value >> clear) * (1 << clear);
}
void pal_boot_mix(s16 *out, int frames, const PalBootAudio *audio)
{
    const s16 *sample = audio->sample, *coeff = audio->coeff;
    const u16 *taps = audio->taps;
    int *ring = calloc(32768, sizeof *ring);
    if (!ring) {
        memset(out, 0, (size_t)frames * 4);
        return;
    }
    Biquad filters[6] = {0};
    int prev_a = 0, prev_b = 0;
    for (int i = 0; i < frames; ++i) {
        unsigned phase = (unsigned)i * 1346;
        unsigned pos = phase >> 11;
        int frac = (phase >> 5) & 63;
        int mono = 0;
        if (pos + 1 < PAL_BOOT_SAMPLES)
            mono = ((sample[pos] * (64 - frac) + sample[pos + 1] * frac) >> 6) * 127 >> 7;
        int input = product(product(mono * 256, coeff[0]), coeff[5]);
        int dry = filter(filters, input, coeff + 6);
        dry = filter(filters + 1, product(dry, coeff[5]), coeff + 11);
        /* Ring addresses advance in the opposite direction to the sample clock. */
        unsigned base = (unsigned)-i;
#define TAP(n, delta) ring[(base + taps[n] + (delta)) & 32767]
        int early_l = product(TAP(1, 0), coeff[20]);
        int early_r = product(TAP(2, 0), coeff[20]);
        TAP(0, 0) = TAP(3, 0) = delay_value(clip24(product(dry, coeff[0])));
        int cross = TAP(6, 0);
        int a =
            clip24(product(prev_a, coeff[29]) + product(TAP(7, 0), coeff[27]) + product(TAP(7, 1), coeff[28]));
        int b = clip24(product(prev_b, coeff[33]) + product(TAP(10, 0), coeff[31]) +
                       product(TAP(10, 1), coeff[32]));
        TAP(4, 0) = delay_value(clip24(a + product(cross, coeff[26])));
        TAP(5, 0) = delay_value(clip24(b + product(cross, coeff[30])));
        prev_a = a;
        prev_b = b;
        int wet_l = product(clip24(product(TAP(8, 0), coeff[22]) + product(TAP(11, 0), coeff[23])), coeff[34]);
        int wet_r = product(clip24(product(TAP(9, 0), coeff[24]) + product(TAP(12, 0), coeff[25])), coeff[34]);
#undef TAP
        wet_l = filter(filters + 2, product(wet_l, coeff[37]), coeff + 39);
        wet_l = filter(filters + 3, product(wet_l, coeff[37]), coeff + 44);
        wet_r = filter(filters + 4, product(wet_r, coeff[38]), coeff + 50);
        wet_r = filter(filters + 5, product(wet_r, coeff[38]), coeff + 55);
        int center = product(dry, coeff[36]) >> 8;
        early_l = product(early_l, coeff[37]) >> 8;
        early_r = product(early_r, coeff[38]) >> 8;
        int l = center + early_l + (early_r * 3 >> 5) + (product(wet_l, coeff[49]) >> 8);
        int r = center + (early_l >> 3) + early_r + (product(wet_r, coeff[60]) >> 8);
        out[2 * i] = (s16)min(32767, max(-32768, l));
        out[2 * i + 1] = (s16)min(32767, max(-32768, r));
    }
    free(ring);
}
