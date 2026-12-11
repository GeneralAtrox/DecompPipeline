/* The GD-ROM drive's CD audio (platform.h host_cd_*): the disc image's audio tracks, read a sector at a time as the
 * AICA mixes them (aica.c pulls cdda_read at 44,100 Hz, the CD's own rate). A play runs from the first track's start
 * to the last track's end (or over a span of sectors: the GD-ROM's frame-address play), then again repeat times (15:
 * for ever), then stops as a drive does, in pause, its sub-channel status "ended" (host_cd_status). */
#include <string.h>
#include "aica.h"

#define FRAMES_PER_SECTOR 588u
#define SECTOR_BYTES 2352u
#define REPEAT_FOREVER 15u

static struct {
    int playing, paused, ended;
    u32 lba, sectors; /* the span played */
    u32 frame;        /* the next frame, from the span's start */
    u32 repeats;      /* plays left after this one */
    u32 cached;       /* the sector in buf, from the span's start; ~0 none */
    s16 buf[2 * FRAMES_PER_SECTOR];
} g_cd = {0, 0, 0, 0, 0, 0, 0, 0xffffffffu, {0}};

static void start(u32 lba, u32 sectors, u32 repeat)
{
    g_cd.lba = lba;
    g_cd.sectors = sectors;
    g_cd.frame = 0;
    g_cd.repeats = repeat;
    g_cd.cached = 0xffffffffu;
    g_cd.playing = 1;
    g_cd.paused = g_cd.ended = 0;
    audio_start();
}

int host_cd_play(u32 first_track, u32 last_track, u32 repeat)
{
    u32 lba, sectors, last_lba, last_sectors;
    if (!host_disc_audio(first_track, &lba, &sectors) || !host_disc_audio(last_track, &last_lba, &last_sectors) ||
        last_lba < lba) {
        port_log("cdda: tracks %u-%u are not audio tracks of the image\n", first_track, last_track);
        g_cd.playing = 0;
        return 0;
    }
    start(lba, last_lba + last_sectors - lba, repeat);
    port_log("cdda: tracks %u-%u, %u sectors, repeat %u\n", first_track, last_track, g_cd.sectors, repeat);
    return 1;
}

int host_cd_play_sectors(u32 lba, u32 sectors, u32 repeat)
{
    s16 probe[2 * FRAMES_PER_SECTOR]; /* the span's first and last sectors are audio of the image */
    if (!sectors || !host_disc_read_audio(lba, 1, probe) || !host_disc_read_audio(lba + sectors - 1u, 1, probe)) {
        port_log("cdda: sectors %u..%u are not audio of the image\n", lba, lba + sectors);
        g_cd.playing = 0;
        return 0;
    }
    start(lba, sectors, repeat);
    port_log("cdda: sectors %u..%u, repeat %u\n", lba, lba + sectors, repeat);
    return 1;
}

void host_cd_stop(void) { g_cd.playing = g_cd.paused = g_cd.ended = 0; }

void host_cd_pause(int paused) { g_cd.paused = paused; }

int host_cd_playing(void) { return g_cd.playing && !g_cd.paused; }

u32 host_cd_status(void) { return g_cd.playing ? (g_cd.paused ? 0x12u : 0x11u) : g_cd.ended ? 0x13u : 0x15u; }

void cdda_read(s16 *stereo, u32 frames)
{
    for (; frames; frames--, stereo += 2) {
        stereo[0] = stereo[1] = 0;
        if (!g_cd.playing || g_cd.paused) continue;
        if (g_cd.frame >= g_cd.sectors * FRAMES_PER_SECTOR) {
            if (g_cd.repeats == 0) {
                g_cd.playing = 0;
                g_cd.ended = 1;
                continue;
            }
            if (g_cd.repeats != REPEAT_FOREVER) g_cd.repeats--;
            g_cd.frame = 0;
        }
        u32 sector = g_cd.frame / FRAMES_PER_SECTOR;
        if (sector != g_cd.cached) {
            if (!host_disc_read_audio(g_cd.lba + sector, 1, g_cd.buf)) memset(g_cd.buf, 0, sizeof g_cd.buf);
            g_cd.cached = sector;
        }
        u32 k = g_cd.frame++ % FRAMES_PER_SECTOR;
        stereo[0] = g_cd.buf[2 * k];
        stereo[1] = g_cd.buf[2 * k + 1];
    }
}
