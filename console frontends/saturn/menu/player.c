/* CD-DA transport. The port owns the mounted disc; the menu streams only audio INDEX 01 ranges. */
#include <string.h>
#include <stdlib.h>
#include "menu_state.h"
#include "host.h"
#include "audio_out.h"
#include "sat_disc.h"
#include "startup.h"

CdPanel cd;
static AudioOut *out;
static u32 point_a, point_b, rng;
static u64 last_us, silent_fraction;
static int index_in_order;
typedef struct {
    int track, order;
    u32 fad;
    unsigned level[2];
} Location;
/* The next sector to read can already be in the following track while the listener is
   hearing the previous one. Keep a position for each sector sent to the audio device. */
enum { LEAD = 32 };
static Location feed, buffered[LEAD];
static unsigned front, count;
/* PAL samples the CD channels every 20.028 ms. Keep fractional sample time
   across 588-frame sectors and queue the reading with the audio it belongs to. */
static unsigned next_meter_sample;
u64 cd_message_until, cd_symbol_started;
static int audio_track(int n)
{
    const SatTrack *t = sat_disc_track((u32)n);
    return t && t->ctrl == 1 && t->fad >= 150;
}
static u32 begin(int n) { return sat_disc_track((u32)n)->fad; }
static u32 end(int n)
{
    const SatTrack *t = sat_disc_track((u32)n + 1);
    if (!t) return sat_disc_leadout();
    /* A following data track's INDEX 00 is already data, even before its INDEX 01. */
    return (t->ctrl & 0x40) && t->index0 ? t->index0 : t->fad;
}
static void jump(u32 fad)
{
    cd_dsp_reset();
    if (out) audio_out_clear(out);
    cd.level[0]=cd.level[1]=0;
    cd.fad = fad;
    feed = (Location){cd.track, index_in_order, fad, {0,0}};
    front = count = 0;
    next_meter_sample = 0;
    last_us = host_ticks(1000000);
    silent_fraction = 0;
}
static void stop(void)
{
    cd.state = STOPPED;
    cd.track = cd.ab = 0;
    index_in_order = -1;
    jump(0);
    if (out) audio_out_pause(out);
}
static int next_from(int track, int *order, int direction, int automatic)
{
    int n = (int)sat_disc_ntracks();
    if (n <= 0) return 0;
    int limit = cd.count ? cd.count : n;
    int i = cd.count ? *order : track - 1;
    if (automatic && cd.repeat == 1 && track) return track;
    if (i < 0) i = direction > 0 ? -1 : 0;
    for (int tries = 0; tries < limit; ++tries) {
        i += direction;
        if (i >= limit || i < 0) {
            if (automatic && cd.repeat != 2) return 0;
            i = (i + limit) % limit;
        }
        int t = cd.count ? cd.order[i] : i + 1;
        if (audio_track(t) && end(t) > begin(t)) {
            *order = i;
            return t;
        }
    }
    return 0;
}
static int next_track(int direction, int automatic)
{
    return next_from(cd.track, &index_in_order, direction, automatic);
}
static void select_track(int track)
{
    if (!track) {
        stop();
        return;
    }
    cd.track = track;
    cd.ab = 0;
    jump(begin(track));
}
static void reset_program(void)
{
    cd.count = cd.shuffle = 0;
    index_in_order = -1;
}
void cd_open(void)
{
    cd_dsp_reset();
    cd = (CdPanel){0};
    cd.choice = 1;
    index_in_order = -1;
    cd_message_until = 0;
    cd_symbol_started = 0;
    rng = (u32)host_ticks(1000000) | 1u;
    out = sat_intro_sound ? audio_out_open(44100) : NULL;
}
void cd_close(void)
{
    if (out) audio_out_close(out);
    out = NULL;
}
static u32 play_limit(int track)
{
    if (cd.ab == 2 && track == cd.track) return point_b;
    u32 last = end(track), first = begin(track);
    return cd.scan && last - first > 750 ? first + 750 : last;
}
static void advance(Location *p)
{
    if (cd.ab == 2 && p->track == cd.track)
        p->fad = point_a;
    else {
        p->track = next_from(p->track, &p->order, 1, 1);
        if (p->track) p->fad = begin(p->track);
    }
}
static void heard(Location p)
{
    if (p.track != cd.track) {
        port_log("Saturn CD: track %d to %d at sector %u (%s)\n",cd.track,p.track,cd.fad,cd.scan?"intro scan":"track end");
        cd.ab = 0;
    }
    cd.track = p.track;
    cd.fad = p.fad;
    cd.level[0]=p.level[0];
    cd.level[1]=p.level[1];
    index_in_order = p.order;
}
void cd_tick(void)
{
    if (cd.state != PLAYING) return;
    if (out) {
        u32 lead = (audio_out_queued(out) + SAT_SECTOR - 1) / SAT_SECTOR;
        while (count > lead) {
            front = (front + 1) % LEAD;
            --count;
        }
        while (count < LEAD && feed.track) {
            s16 sector[SAT_SECTOR / 2];
            if (!sat_disc_read(feed.fad, (u8 *)sector)) {
                stop();
                return;
            }
            cd_dsp(sector, SAT_SECTOR / 4);
            enum { UNITS_PER_SAMPLE = 2500, PAL_INTERVAL = 2208087,
                   SECTOR_TIME = (SAT_SECTOR / 4) * UNITS_PER_SAMPLE };
            if (next_meter_sample < SECTOR_TIME) {
                unsigned at = 2 * (next_meter_sample / UNITS_PER_SAMPLE);
                feed.level[0] = (unsigned)abs(sector[at]);
                feed.level[1] = (unsigned)abs(sector[at+1]);
                next_meter_sample += PAL_INTERVAL;
            }
            next_meter_sample -= SECTOR_TIME;
            audio_out_put(out, sector, sizeof sector);
            buffered[(front + count) % LEAD] = feed;
            ++count;
            if (++feed.fad >= play_limit(feed.track)) {
                advance(&feed);
                if (!feed.track) audio_out_flush(out);
            }
        }
        if (count)
            heard(buffered[front]);
        else
            stop();
    } else {
        u64 now = host_ticks(1000000);
        silent_fraction += (now - last_us) * 75;
        last_us = now;
        u64 step = silent_fraction / 1000000;
        silent_fraction %= 1000000;
        while (feed.track) {
            u32 available = play_limit(feed.track) - feed.fad;
            if (step < available) {
                feed.fad += (u32)step;
                break;
            }
            step -= available;
            advance(&feed);
        }
        if (feed.track)
            heard(feed);
        else
            stop();
    }
}
void cd_seek(int direction)
{
    if (!audio_track(cd.track)) return;
    cd.ab = 0;
    u32 first = begin(cd.track), last = play_limit(cd.track) - 1;
    int target = (int)cd.fad + direction * 75;
    jump(target<(int)first ? first : target>(int) last ? last : (u32)target);
}
static void shuffle(void)
{
    int was = cd.shuffle;
    stop();
    reset_program();
    if (was) return;
    for (int n = 1; n <= (int)sat_disc_ntracks() && cd.count < 99; ++n) {
        if (!audio_track(n)) continue;
        rng = rng * 1664525u + 1013904223u;
        int j = (int)(rng % (u32)(cd.count + 1));
        cd.order[cd.count++] = cd.order[j];
        cd.order[j] = n;
    }
    cd.shuffle = cd.count != 0;
}
void cd_action(int cell)
{
    switch (cell) {
    case 3:
    case 5:
        if (cell == 3 && cd.track && cd.state != CUED && cd.fad > begin(cd.track) + 75) {
            jump(begin(cd.track));
        } else {
            /* Stop leaves the first audio track selected in the drive. Skip moves from it. */
            if (!cd.track) select_track(next_track(1, 0));
            select_track(next_track(cell == 3 ? -1 : 1, 0));
        }
        cd_message_until = host_ticks(1000000) + 1500000;
        if (cd.track && cd.state == STOPPED) cd.state = CUED;
        break;
    case 4:
        cd_symbol_started = host_ticks(1000000);
        cd_message_until = 0;
        if (cd.state == PLAYING) {
            if (out) audio_out_pause(out);
            cd.state = PAUSED;
        } else {
            if (!cd.track) select_track(next_track(1, 0));
            if (cd.track) {
                cd.state = PLAYING;
                last_us = host_ticks(1000000);
                cd_tick();
                if (out && cd.state == PLAYING) audio_out_start(out);
            }
        }
        break;
    case 6:
        cd.repeat = (cd.repeat + 1) % 3;
        if (cd.track) jump(cd.fad);
        break;
    case 7:
        stop();
        break;
    case 16:
        stop();
        if (cd.shuffle) reset_program();
        cd.choice = 1;
        break;
    case 18:
        cd.scan = !cd.scan;
        cd.ab = 0;
        if (cd.track) jump(cd.scan ? begin(cd.track) : cd.fad);
        break;
    case 19:
        cd.remaining = (cd.remaining + 1) % 4;
        break;
    case 20:
        shuffle();
        break;
    case 21:
        cd.reset_yes = 0;
        break;
    case 22:
        if (cd.state != PLAYING) break;
        cd.scan = 0;
        if (!cd.ab) {
            point_a = cd.fad;
            cd.ab = 1;
        } else if (cd.ab == 1 && cd.fad > point_a) {
            point_b = cd.fad;
            cd.ab = 2;
            jump(point_a);
        } else {
            cd.ab = 0;
            jump(cd.fad);
        }
        break;
    }
}
void cd_dialog(int view, int direction, int confirm, int back)
{
    if (view == PROGRAM) {
        int n = (int)sat_disc_ntracks();
        if (n && direction) {
            cd.choice += direction;
            if (cd.choice < 1) cd.choice = 1;
            if (cd.choice > n) cd.choice = n;
        }
        if (confirm && audio_track(cd.choice) && cd.count < 99) {
            if (cd.state != STOPPED) stop();
            cd.order[cd.count++] = cd.choice;
        }
        if (back && cd.count) {
            if (cd.state != STOPPED) stop();
            --cd.count;
        }
    } else if (view == RESET) {
        if (direction) cd.reset_yes = direction < 0;
        if (confirm && cd.reset_yes) {
            stop();
            reset_program();
            cd.repeat = cd.scan = cd.remaining = cd.surround = cd.pitch = cd.vocals = 0;
        }
    } else if (view == PITCH) {
        if (back) cd.pitch = cd.vocals = 0;
        if (direction && cd.pitch + direction >= -12 && cd.pitch + direction <= 12) cd.pitch += direction;
        if (confirm) cd.vocals = !cd.vocals;
        if (cd.vocals || cd.pitch) cd.surround = 0;
    } else if (view == SURROUND) {
        if (back)
            cd.surround = 0;
        else if (cd.surround + direction >= 0 && cd.surround + direction <= 20)
            cd.surround += direction;
        if (cd.surround) cd.pitch = cd.vocals = 0;
    }
}
unsigned cd_seconds(void)
{
    int total = cd.remaining & 1, remaining = cd.remaining & 2;
    if (cd.state == CUED && cd.track) return (end(cd.track) - begin(cd.track)) / 75;
    if ((total && cd.track) || (!cd.track && cd.count)) {
        u32 played = 0, length = 0;
        int n = cd.count ? cd.count : (int)sat_disc_ntracks();
        for (int i = 0; i < n; ++i) {
            int track = cd.count ? cd.order[i] : i + 1;
            if (!audio_track(track)) continue;
            u32 size = end(track) - begin(track);
            if (i < index_in_order) played += size;
            length += size;
        }
        if (cd.track) played += cd.fad - begin(cd.track);
        return (!cd.track || remaining ? length - played : played) / 75;
    }
    if (!cd.track) return sat_disc_leadout() >= 150 ? (sat_disc_leadout() - 150) / 75 : 0;
    return (remaining ? end(cd.track) - cd.fad : cd.fad - begin(cd.track)) / 75;
}
