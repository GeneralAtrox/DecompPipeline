/* The startup and UI use a separate voice so a panel sound cannot interrupt CD audio. */
#include "audio_out.h"
#include "menu_state.h"
#include "pal.h"
#include "scene.h"
#include "startup.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
/* Only the worker submits packets. A click can replace the unplayed tail at
   the next packet boundary even when drawing the HD menu takes a long frame. */
enum
{
    PACKET_FRAMES = 512,
#ifdef SATURN_STANDALONE
    /* waveOut can return completed buffers in 50 ms batches. Keep enough
       queued for that interval plus a scheduler tick on the refill thread. */
    QUEUE_BYTES = 6 * PACKET_FRAMES * 4,
#else
    QUEUE_BYTES = 3 * PACKET_FRAMES * 4,
#endif
    FADE_FRAMES = 192
};
typedef struct
{
    int frames, position, button;
    const s16 *pcm;
} Cue;
static AudioOut *voice;
static HANDLE wake, worker;
static PVOID volatile pending;
static volatile LONG stopping;

static void crossfade(const Cue *old, Cue *next, s16 *mixed)
{
    /* The PAL button samples include a short silent lead-in. On retrigger
       use the attack immediately so fast clicks remain audible. */
    if (next->button)
        while (next->position + 1 < next->frames && !next->pcm[2 * next->position] &&
               !next->pcm[2 * next->position + 1])
            ++next->position;
    int n = scene_min(FADE_FRAMES, next->frames - next->position);
    for (int i = 0; i < n; ++i)
    {
        int remaining = n - i;
        for (int ch = 0; ch < 2; ++ch)
        {
            int prev = old->position + i < old->frames ? old->pcm[2 * (old->position + i) + ch] : 0;
            int sample = next->pcm[2 * (next->position + i) + ch];
            mixed[2 * i + ch] = (s16)((prev * remaining + sample * i) / n);
        }
    }
}

static DWORD WINAPI play_cues(void *unused)
{
    (void)unused;
    Cue *current = NULL;
    int started = 0;
    while (!InterlockedCompareExchange(&stopping, 0, 0))
    {
        if (audio_out_queued(voice) >= QUEUE_BYTES)
        {
            WaitForSingleObject(wake, 5);
            continue;
        }
        s16 mixed[2 * FADE_FRAMES];
        int blended = 0;
        Cue *next = InterlockedExchangePointer(&pending, NULL);
        if (next)
        {
            if (current)
            {
                crossfade(current, next, mixed);
                blended = scene_min(FADE_FRAMES, next->frames - next->position);
            }
            free(current);
            current = next;
        }
        if (!current)
        {
            WaitForSingleObject(wake, INFINITE);
            continue;
        }
        int n = scene_min(PACKET_FRAMES, current->frames - current->position);
        if (blended)
            audio_out_put(voice, mixed, (u32)blended * 4);
        if (n > blended)
            audio_out_put(voice, current->pcm + 2 * (current->position + blended), (u32)(n - blended) * 4);
        current->position += n;
        if (current->position == current->frames)
        {
            free(current);
            current = NULL;
            audio_out_flush(voice);
        }
        if (!started && (!current || audio_out_queued(voice) >= QUEUE_BYTES))
        {
            audio_out_start(voice);
            started = 1;
        }
    }
    free(current);
    return 0;
}

static void close_voice(void)
{
    if (worker)
    {
        InterlockedExchange(&stopping, 1);
        SetEvent(wake);
        WaitForSingleObject(worker, INFINITE);
        CloseHandle(worker);
        worker = NULL;
    }
    free(InterlockedExchangePointer(&pending, NULL));
    if (wake)
        CloseHandle(wake);
    if (voice)
        audio_out_close(voice);
    wake = NULL;
    voice = NULL;
}

void scene_sound(int cue)
{
    if (cue < 0)
    {
        close_voice();
        return;
    }
    if (!sat_intro_sound || (cue != SOUND_BOOT && prefs.silent))
        return;
    if (!worker)
    {
        voice = audio_out_open(44100);
        if (!voice)
            return;
        wake = CreateEventW(NULL, FALSE, FALSE, NULL);
        InterlockedExchange(&stopping, 0);
        if (wake)
            worker = CreateThread(NULL, 0, play_cues, NULL, 0, NULL);
        if (!worker)
        {
            close_voice();
            return;
        }
    }
    static const float lengths[] = {.10f, .23f, 1.19f, .91f, 9.6f};
    int sequence = cue == SOUND_HIDE          ? 0
                   : cue == SOUND_SHOW        ? 1
                   : cue == SOUND_GLOBE_OPEN  ? 2
                   : cue == SOUND_GLOBE_CLOSE ? 3
                   : cue == SOUND_MOVE        ? 4
                   : cue == SOUND_CONFIRM     ? 5
                                              : -1;
    int frames = (int)(44100 * lengths[cue <= SOUND_BOOT ? cue : SOUND_CONFIRM]);
    const PalBootAudio *sample = cue == SOUND_BOOT ? pal_boot_audio() : NULL;
    int panel_frames = sequence >= 0 ? (int)pal_panel_frames(sequence) : 0;
    if (panel_frames)
        frames = panel_frames;
    const int onset = 78557;
    if (cue == SOUND_BOOT && !sample)
        return;
    Cue *clip = malloc(sizeof *clip + (panel_frames ? 0 : (size_t)frames * 4));
    if (!clip)
        return;
    clip->frames = frames;
    clip->position = 0;
    clip->button = cue == SOUND_MOVE || cue == SOUND_CONFIRM;
    s16 *pcm = (s16 *)(clip + 1);
    clip->pcm = pcm;
    if (panel_frames)
    {
        clip->pcm = pal_panel_pcm(sequence);
    }
    else if (sample)
    {
        memset(pcm, 0, (size_t)onset * 2 * sizeof *pcm);
        pal_boot_mix(pcm + 2 * onset, frames - onset, sample);
    }
    else
    {
        float phase = 0;
        for (int i = 0; i < frames; ++i)
        {
            float t = i / 44100.f, u = (float)i / frames;
            float freq = cue == SOUND_MOVE      ? 830
                         : cue == SOUND_CONFIRM ? 610 + 620 * u
                         : cue == SOUND_HIDE    ? 680 - 565 * u
                                                : 135 + 495 * u;
            phase += 6.2831853f * freq / 44100;
            float env = fminf(1, t * 70) * fminf(1, (1 - u) * 14) * expf(-2 * u);
            float s = sinf(phase) + .28f * sinf(2.01f * phase);
            if (cue == SOUND_HIDE || cue == SOUND_SHOW)
                s *= .66f + .34f * sinf(phase * .063f);
            pcm[2 * i] = pcm[2 * i + 1] = (s16)(s * env * 6500);
        }
    }
    free(InterlockedExchangePointer(&pending, clip));
    SetEvent(wake);
}
