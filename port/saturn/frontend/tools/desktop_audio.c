/* Standalone Windows mixer adapter. The embedded player uses the port's normal AudioOut. */
#include <windows.h>
#include <mmsystem.h>
#include <stdlib.h>
#include <string.h>
#include "audio_out.h"
typedef struct Packet {
    struct Packet *next;
    WAVEHDR header;
    char samples[1];
} Packet;
struct AudioOut {
    HWAVEOUT device;
    Packet *first, *last;
    u32 queued;
};
AudioOut *audio_out_open(u32 rate)
{
    AudioOut *a = calloc(1, sizeof *a);
    WAVEFORMATEX fmt = {WAVE_FORMAT_PCM, 2, rate, rate * 4, 4, 16, 0};
    if (!a)
        return NULL;
    if (waveOutOpen(&a->device, WAVE_MAPPER, &fmt, 0, 0, CALLBACK_NULL) != MMSYSERR_NOERROR) {
        free(a);
        return NULL;
    }
    waveOutPause(a->device);
    return a;
}
u32 audio_out_queued(AudioOut *a)
{
    while (a->first && (a->first->header.dwFlags & WHDR_DONE)) {
        Packet *p = a->first;
        waveOutUnprepareHeader(a->device, &p->header, sizeof p->header);
        a->queued -= p->header.dwBufferLength;
        a->first = p->next;
        free(p);
    }
    if (!a->first)
        a->last = NULL;
    return a->queued;
}
void audio_out_put(AudioOut *a, const void *data, u32 bytes)
{
    audio_out_queued(a);
    Packet *p = calloc(1, sizeof *p + bytes);
    if (!p)
        return;
    memcpy(p->samples, data, bytes);
    p->header.lpData = p->samples;
    p->header.dwBufferLength = bytes;
    if (waveOutPrepareHeader(a->device, &p->header, sizeof p->header) != MMSYSERR_NOERROR) {
        free(p);
        return;
    }
    if (waveOutWrite(a->device, &p->header, sizeof p->header) != MMSYSERR_NOERROR) {
        waveOutUnprepareHeader(a->device, &p->header, sizeof p->header);
        free(p);
        return;
    }
    if (a->last)
        a->last->next = p;
    else
        a->first = p;
    a->last = p;
    a->queued += bytes;
}
void audio_out_clear(AudioOut *a)
{
    waveOutReset(a->device);
    audio_out_queued(a);
}
void audio_out_start(AudioOut *a)
{
    waveOutRestart(a->device);
}
void audio_out_pause(AudioOut *a)
{
    waveOutPause(a->device);
}
void audio_out_flush(AudioOut *a)
{
    (void)a;
} /* waveOut consumes the final submitted packet in full. */
void audio_out_close(AudioOut *a)
{
    audio_out_clear(a);
    waveOutClose(a->device);
    free(a);
}
