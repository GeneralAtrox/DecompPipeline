/* The panel has its own clock offset. Never change the host clock. */
#include "menu_state.h"
#include "scene.h"
#include "startup.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

MenuPrefs prefs;
static MenuPrefs entry;
static struct tm clock_edit, clock_entry;
static int clock_dirty;
s64 sat_menu_epoch;
void settings_open(void)
{
    char offset[40] = "";
    prefs.language = port_setting_get_int("game.saturn.language", 0);
    if (prefs.language < 0 || prefs.language > 5) prefs.language = 0;
    prefs.labels_off = !!port_setting_get_int("game.saturn.hideLabels", 0);
    prefs.mono = !!port_setting_get_int("game.saturn.mono", 0);
    prefs.silent = !!port_setting_get_int("game.saturn.silentMenu", 0);
    port_setting_get_str("game.saturn.clockOffset", offset, sizeof offset);
    prefs.offset = _strtoi64(offset, NULL, 10);
    if (prefs.offset < -70000000000LL || prefs.offset > 70000000000LL) prefs.offset = 0;
}
void settings_close(void)
{
    __time64_t now = _time64(NULL) + prefs.offset;
    struct tm local;
    if (!_localtime64_s(&local, &now)) sat_menu_epoch = _mkgmtime64(&local);
    scene_sound(-1);
}
void settings_language(int language)
{
    if(language>=0 && language<6) {
        prefs.language=language;
        port_setting_set_int("game.saturn.language",language);
    }
}
void settings_enter(int view)
{
    entry = prefs;
    if (view == CLOCK) {
        __time64_t now = _time64(NULL) + prefs.offset;
        if (_localtime64_s(&clock_edit, &now)) {
            now = _time64(NULL);
            _localtime64_s(&clock_edit, &now);
        }
        clock_entry = clock_edit;
        clock_dirty = 0;
    }
}
static int wrap(int n, int lo, int hi) { return n < lo ? hi : n > hi ? lo : n; }
static int days(void)
{
    static const int month[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    int y = clock_edit.tm_year + 1900;
    return month[clock_edit.tm_mon] + (clock_edit.tm_mon == 1 && y % 4 == 0 && (y % 100 != 0 || y % 400 == 0));
}
int settings_clock_field(int view)
{
    const int field = view - CLOCK;
    return prefs.language == 5 && field < 3 ? 2 - field : field;
}
int settings_clock_value(int field)
{
    switch (field) {
    case 0:
        return clock_edit.tm_mday;
    case 1:
        return clock_edit.tm_mon + 1;
    case 2:
        return clock_edit.tm_year + 1900;
    case 3:
        return clock_edit.tm_hour;
    default:
        return clock_edit.tm_min;
    }
}
void settings_edit(int view, int change, int undo)
{
    if (view >= OTHER && view < OTHER + 3) {
        int *v[] = {&prefs.labels_off, &prefs.mono, &prefs.silent};
        int old[] = {entry.labels_off, entry.mono, entry.silent};
        int i = view - OTHER;
        *v[i] = undo ? old[i] : !*v[i];
        if (prefs.silent) scene_sound(-1);
    } else if (view >= CLOCK && view < CLOCK + 5) {
        int field = settings_clock_field(view);
        int *values[] = {&clock_edit.tm_mday, &clock_edit.tm_mon, &clock_edit.tm_year, &clock_edit.tm_hour,
                         &clock_edit.tm_min};
        int saved[] = {clock_entry.tm_mday, clock_entry.tm_mon, clock_entry.tm_year, clock_entry.tm_hour,
                       clock_entry.tm_min};
        int lo[] = {1, 0, 80, 0, 0}, hi[] = {days(), 11, 199, 23, 59};
        *values[field] = undo ? saved[field] : wrap(*values[field] + change, lo[field], hi[field]);
        if (clock_edit.tm_mday > days()) clock_edit.tm_mday = days();
        clock_dirty = 1;
    }
}
void settings_commit(int view)
{
    if (view == CLOCK + 5 && clock_dirty) {
        char value[40];
        clock_edit.tm_isdst = -1;
        clock_edit.tm_sec = 0;
        __time64_t wanted = _mktime64(&clock_edit);
        if (wanted == -1) return;
        prefs.offset = wanted - _time64(NULL);
        snprintf(value, sizeof value, "%lld", (long long)prefs.offset);
        port_setting_set_str("game.saturn.clockOffset", value);
    } else if (view == OTHER + 3) {
        port_setting_set_int("game.saturn.hideLabels", prefs.labels_off);
        port_setting_set_int("game.saturn.mono", prefs.mono);
        port_setting_set_int("game.saturn.silentMenu", prefs.silent);
    }
}
