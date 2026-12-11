#include "gba.h"

#include <string.h>

static const unsigned trigger_reg[4] = {0x64, 0x6c, 0x74, 0x7c};
static const unsigned length_reg[4] = {0x62, 0x68, 0x72, 0x78};

static unsigned wave_bank(const Gba *g)
{
    return ((g->io[0x70] >> 6) & 1u) ^ 1u;
}

uint16_t gba_apu_read(const Gba *g, unsigned reg)
{
    if (reg >= 0x90 && reg < 0xa0) return gba_le16(g->wave[wave_bank(g)] + reg - 0x90);
    if (reg == 0x84) {
        unsigned v = g->io[0x84] & 0x80u;
        for (unsigned i = 0; i < 4; ++i) v |= g->psg[i].enabled << i;
        return (uint16_t)v;
    }
    if (reg >= 0xa0) return (uint16_t)(g->bus >> ((reg & 2) * 8));
    return gba_le16(g->io + reg);
}

static void fifo_write(GbaFifo *f, unsigned value, unsigned mask)
{
    for (unsigned shift = 0; shift < 16; shift += 8) {
        if ((mask & (0xffu << shift)) && f->size < sizeof f->data) {
            f->data[(f->read + f->size) % sizeof f->data] = (uint8_t)(value >> shift);
            ++f->size;
        }
    }
}

void gba_apu_write(Gba *g, unsigned reg, unsigned value, unsigned mask)
{
    unsigned v;
    if (reg >= 0xa0) {
        fifo_write(&g->fifo[(reg - 0xa0) / 4], value, mask);
        return;
    }
    if (reg >= 0x90 && reg < 0xa0) {
        uint8_t *p = g->wave[wave_bank(g)] + reg - 0x90;
        gba_put16(p, (gba_le16(p) & ~mask) | (value & mask));
        return;
    }
    v = (gba_le16(g->io + reg) & ~mask) | (value & mask);
    if (reg == 0x84) {
        v &= 0x80u;
        if (!v) {
            memset(g->psg, 0, sizeof g->psg);
            memset(g->io + 0x60, 0, 0x22);
            g->frame_phase = g->sequencer = 0;
        }
    } else if (reg == 0x82) {
        if (v & 0x0800) memset(&g->fifo[0], 0, sizeof g->fifo[0]);
        if (v & 0x8000) memset(&g->fifo[1], 0, sizeof g->fifo[1]);
        v &= 0x770fu;
    } else if (reg < 0x82 && !(g->io[0x84] & 0x80)) {
        return;
    }
    gba_put16(g->io + reg, v);
    for (unsigned ch = 0; ch < 4; ++ch) {
        unsigned envelope = g->io[length_reg[ch] + 1];
        GbaPsg *p = &g->psg[ch];
        unsigned dac = ch == 2 ? g->io[0x70] & 0x80u : envelope & 0xf8u;
        if (!dac) p->enabled = 0;
        if (reg == length_reg[ch] && (mask & 0xff))
            p->length = ch == 2 ? 256u - (v & 255u) : 64u - (v & 63u);
        if (reg == trigger_reg[ch] && (value & mask & 0x8000)) {
            p->enabled = dac != 0;
            if (!p->length) p->length = ch == 2 ? 256u : 64u;
            p->phase = 0;
            p->volume = envelope >> 4;
            p->envelope = envelope & 7u;
            if (ch == 3) g->noise = 0x7fff;
            g->io[reg + 1] &= 0x7f;
        }
    }
}

void gba_apu_timer(Gba *g, unsigned timer)
{
    unsigned mix = gba_le16(g->io + 0x82);
    if (!(g->io[0x84] & 0x80u)) return;
    for (unsigned n = 0; n < 2; ++n) {
        GbaFifo *f = &g->fifo[n];
        if (((mix >> (10 + n * 4)) & 1u) != timer) continue;
        if (f->size) {
            f->sample = (int8_t)f->data[f->read];
            f->read = (f->read + 1) % sizeof f->data;
            --f->size;
        }
        if (f->size <= 16) gba_dma_fifo(g, n);
    }
}

static void sequence(Gba *g)
{
    for (unsigned ch = 0; ch < 4; ++ch) {
        GbaPsg *p = &g->psg[ch];
        unsigned env = g->io[length_reg[ch] + 1], period = env & 7u;
        if (!p->enabled) continue;
        if (!(g->sequencer & 1) && (g->io[trigger_reg[ch] + 1] & 0x40) && p->length && !--p->length)
            p->enabled = 0;
        if (ch != 2 && g->sequencer == 7 && period && p->envelope && !--p->envelope) {
            p->envelope = period;
            if (env & 8) {
                if (p->volume < 15) ++p->volume;
            } else if (p->volume) {
                --p->volume;
            }
        }
    }
    g->sequencer = (g->sequencer + 1) & 7u;
}

static int tone(Gba *g, unsigned ch)
{
    static const unsigned duty_high[4] = {1, 2, 4, 6};
    GbaPsg *p = &g->psg[ch];
    unsigned c = gba_le16(g->io + trigger_reg[ch]), period, pos;
    if (!p->enabled) return 0;
    p->phase += GBA_CLOCK / GBA_AUDIO_RATE;
    if (ch < 2) {
        period = (2048u - (c & 2047u)) * 16;
        p->phase %= period * 8;
        pos = p->phase / period;
        return pos < duty_high[g->io[length_reg[ch]] >> 6] ? (int)p->volume : -(int)p->volume;
    }
    if (ch == 2) {
        unsigned w = g->io[0x70], volume = g->io[0x73] >> 5;
        unsigned samples = w & 0x20 ? 64u : 32u;
        unsigned bank, byte;
        int v;
        period = (2048u - (c & 2047u)) * 8;
        p->phase %= period * samples;
        pos = p->phase / period;
        bank = ((w >> 6) & 1u) ^ (pos / 32);
        byte = g->wave[bank][pos / 2 & 15u];
        v = (int)((byte >> (pos & 1 ? 0 : 4)) & 15u) * 2 - 15;
        if (volume & 4) return v * 3 / 4;
        return volume ? v / (1 << (volume - 1)) : 0;
    }
    period = ((c & 7) ? (c & 7) * 64u : 32u) << ((c >> 4) & 15u);
    while (p->phase >= period) {
        unsigned bit = (g->noise ^ (g->noise >> 1)) & 1u;
        p->phase -= period;
        g->noise = (g->noise >> 1) | (bit << 14);
        if (c & 8) g->noise = (g->noise & ~0x40u) | (bit << 6);
    }
    return g->noise & 1 ? -(int)p->volume : (int)p->volume;
}

static int16_t sample16(int v)
{
    if (v < -512) v = -512;
    if (v > 511) v = 511;
    return (int16_t)(v * 64);
}

static void mix_sample(Gba *g)
{
    unsigned routes = gba_le16(g->io + 0x80), direct = gba_le16(g->io + 0x82);
    static const int ratios[4] = {1, 2, 4, 0};
    int right = 0, left = 0;
    if (g->io[0x84] & 0x80) {
        for (unsigned ch = 0; ch < 4; ++ch) {
            int s = tone(g, ch);
            if (routes & (0x100u << ch)) right += s;
            if (routes & (0x1000u << ch)) left += s;
        }
        right = right * (int)((routes & 7u) + 1) * ratios[direct & 3] / 8;
        left = left * (int)(((routes >> 4) & 7u) + 1) * ratios[direct & 3] / 8;
        for (unsigned n = 0; n < 2; ++n) {
            int s = g->fifo[n].sample * (direct & (4u << n) ? 2 : 1);
            if (direct & (0x100u << (n * 4))) right += s;
            if (direct & (0x200u << (n * 4))) left += s;
        }
    }
    if (g->audio) g->audio(g->audio_user, sample16(left), sample16(right));
}

void gba_apu_step(Gba *g, unsigned cycles)
{
    while (cycles) {
        unsigned sample_period = GBA_CLOCK / GBA_AUDIO_RATE;
        unsigned n = sample_period - g->sound_phase;
        if (n > cycles) n = cycles;
        g->sound_phase += n;
        g->frame_phase += n;
        if (g->frame_phase >= GBA_CLOCK / 512) {
            g->frame_phase -= GBA_CLOCK / 512;
            sequence(g);
        }
        if (g->sound_phase == sample_period) {
            g->sound_phase = 0;
            mix_sample(g);
        }
        cycles -= n;
    }
}
