/* A game's clips (game.json "media", base/media/media.h PgMediaClip): the table tools/media_table.py generates into the
 * build's port_media.c, looked up by the file name the game asks for. A clip changes only what its fields say; a field
 * left out is the default that plays the file exactly as before the table. --media-table off plays every file as
 * before the table: the old route, kept selectable as the answer key; the choice goes in the recording. */
#include <math.h>
#include <string.h>
#include "media.h"

/* name against a pattern whose '*' matches any run of characters (50HZ_/60HZ_ pairs); letters in any case, as the
 * disc's file system compares them */
static int match(const char *pat, const char *name)
{
    for (; *pat; pat++, name++) {
        if (*pat == '*') {
            for (const char *at = name;; at++) {
                if (match(pat + 1, at)) return 1;
                if (!*at) return 0;
            }
        }
        char a = *pat, b = *name;
        if (a >= 'a' && a <= 'z') a = (char)(a - 32);
        if (b >= 'a' && b <= 'z') b = (char)(b - 32);
        if (!b || a != b) return 0;
    }
    return !*name;
}

static int g_table = -1; /* --media-table: 1 on (the default), 0 off */

const PgMediaClip *pg_media_find(const char *file)
{
    if (!file || !pg_media_clip_count) return NULL; /* a game without clips reads no option */
    if (g_table < 0) {
        const char *want = host_arg("--media-table");
        g_table = port_play_option("media-table", !want || strcmp(want, "off") != 0) != 0;
        port_log("media: clip table %s (%u clip(s))\n", g_table ? "on" : "off (as before the table)", pg_media_clip_count);
    }
    if (!g_table) return NULL;
    if (*file == '/' || *file == '\\') file++; /* the game's path from the disc's root */
    for (u32 i = 0; i < pg_media_clip_count; i++)
        if (match(pg_media_clips[i].file, file)) return &pg_media_clips[i];
    return NULL;
}

s32 pg_media_clip_gain(const PgMediaClip *c)
{
    if (!c || !c->volume_cb) return 32768;
    return (s32)(32768.0 * pow(10.0, c->volume_cb / 200.0) + 0.5);
}

u32 pg_media_skip_wanted(const PgMediaClip *c, u32 pictures, u32 *held)
{
    HostPad pad;
    u32 now, fresh;
    if (!c || c->skip_after < 0 || !c->skip_buttons) return 0;
    memset(&pad, 0, sizeof pad);
    port_pad_player(0, &pad); /* the frame's pad read, the recording's in a replay */
    now = pad.buttons & c->skip_buttons;
    fresh = now & ~*held; /* a button held from before the clip does not skip it */
    *held = now;
    return fresh && pictures >= (u32)c->skip_after;
}
