/* CD effects at 44.1 kHz. Normal stereo passes directly from disc to the mixer. */
#include <math.h>
#include <string.h>
#include "menu_state.h"

enum { HISTORY = 16384, ECHO = 8192, GRAIN = 2048 };
static float history[HISTORY][2], tail[ECHO][2];
static double vocal_memory[2][4];
static unsigned pos, phase;
static int active_pitch, active_surround, active_vocals, phase_step;

void cd_dsp_reset(void)
{
    if (active_pitch || active_surround) {
        memset(history, 0, sizeof history);
        if (active_surround) memset(tail, 0, sizeof tail);
    }
    memset(vocal_memory, 0, sizeof vocal_memory);
    pos = phase = 0;
    active_pitch = active_surround = active_vocals = 0;
}
static s16 sample(double n) { return (s16)(n > 32767 ? 32767 : n < -32768 ? -32768 : n); }

/* The centre-cancellation matrix retains low and high frequencies. This two-channel filter
   fits a left/right impulse recorded through the PAL firmware's Mute Vocals setting. */
static double vocal(double x, int channel)
{
    double *s = vocal_memory[channel];
    double y = -.57953394 * x + s[0];
    s[0] = .83352842 * x + 2.45076068 * y + s[1];
    s[1] = .29125622 * x - 2.04996523 * y + s[2];
    s[2] = -.83289033 * x + .67217072 * y + s[3];
    s[3] = .28715326 * x - .07538188 * y;
    return y;
}
/* Two crossfaded read heads change pitch without moving the disc clock. Their source
   positions are 1,024 samples apart, as measured between copies of a reference impulse. */
static float head(unsigned delay, int ch)
{
    unsigned i = (pos - (delay >> 16) - 1) & (HISTORY - 1);
    float f = (delay & 65535) / 65536.f;
    return history[i][ch] + f * (history[(i - 1) & (HISTORY - 1)][ch] - history[i][ch]);
}
static void pitch(float pair[2])
{
    unsigned opposite = phase ^ (GRAIN << 15);
    float t = (float)phase / (GRAIN << 15);
    float weight = t > 1 ? 2 - t : t;
    for (int ch = 0; ch < 2; ++ch) {
        history[pos & (HISTORY - 1)][ch] = pair[ch];
        pair[ch] = head(phase, ch) * weight + head(opposite, ch) * (1 - weight);
    }
    phase = (phase + (unsigned)phase_step) & ((GRAIN << 16) - 1);
}
/* Dominant reflections measured in the PAL impulse response. The right reflections
   arrive 256 samples earlier, with a further reflection after 8,192 samples. */
static void surround(float pair[2])
{
    static const float gain[] = {.60f, .50f, .40f, .30f, .20f, .15f, .09f};
    float level = (cd.surround - 1) / 19.f;
    for (int ch = 0; ch < 2; ++ch) {
        history[pos & (HISTORY - 1)][ch] = pair[ch];
        float wet = 0;
        for (unsigned t = 0; t < sizeof gain / sizeof gain[0]; ++t) {
            unsigned at = pos - (t + 1) * 2194u + (unsigned)ch * 256u;
            wet += gain[t] *
                   (.410f * history[at & (HISTORY - 1)][ch] + .485f * history[(at - 1) & (HISTORY - 1)][ch] +
                    .089f * history[(at - 2) & (HISTORY - 1)][ch] + .016f * history[(at - 3) & (HISTORY - 1)][ch]);
        }
        float *echo = &tail[pos & (ECHO - 1)][ch];
        *echo = level * (wet + .80f * *echo);
        pair[ch] += *echo;
    }
}
void cd_dsp(s16 *pcm, int frames)
{
    if (active_pitch != cd.pitch || active_surround != cd.surround || active_vocals != cd.vocals) {
        cd_dsp_reset();
        active_pitch = cd.pitch;
        active_surround = cd.surround;
        active_vocals = cd.vocals;
        phase_step = (int)lround((1. - pow(2., cd.pitch / 12.)) * 65536.);
    }
    if (!active_pitch && !active_vocals && !active_surround && !prefs.mono) return;
    for (int i = 0; i < frames; ++i, pcm += 2, ++pos) {
        float p[2] = {(float)pcm[0], (float)pcm[1]};
        if (active_vocals) {
            float l = p[0], r = p[1];
            p[0] = (float)(2 * l - r + vocal(l, 0));
            p[1] = (float)(l + vocal(r, 1));
        }
        if (active_pitch)
            pitch(p);
        else if (active_surround)
            surround(p);
        if (prefs.mono) p[0] = p[1] = (p[0] + p[1]) * .5f;
        pcm[0] = sample(p[0]);
        pcm[1] = sample(p[1]);
    }
}
