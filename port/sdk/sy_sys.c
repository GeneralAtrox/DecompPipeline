/* Platform layer: Shinobi's system services on the host. Hardware set-up is a no-op. The system configuration is
 * the console game.json "console" describes (country, language, broadcast; stereo until the game sets mono, and the
 * game's choice stays saved in the port's settings as the console's flash keeps it) with a VGA cable. The RTC is the host's local time, and the timer is the host's performance counter at the SH-4 TMU2
 * rate the game expects (Pphi/64 = 781250 Hz).
 *
 * Needs from the game's headers: none. Needs game.json: console. The module brings its own cable value and date
 * record and does not include game.h, so a game's registry may declare these functions with its own types (Shinobi's
 * SYS_RTC_DATE) or plain ones (the library matcher's void *): the calls are the same either way. The function names are
 * the registry's (the Sy_* ones are registry names for library functions with no SDK name); port/tools/sdk_auto.py
 * adds the module to a game whose registry names one of them and whose game.json has "console". */
#include "platform.h"
#include "port_config.h"

#if !defined(PORT_CONSOLE_COUNTRY) || !defined(PORT_CONSOLE_LANGUAGE) || !defined(PORT_CONSOLE_BROADCAST)
#error "sdk/sy_sys.c needs game.json \"console\": {\"country\", \"language\", \"broadcast\"}"
#endif

#define CFG_OK 0
#define TIMER_HZ 781250u
#define CBL_VGA 0 /* the cable type syCblCheck reads from PDTRA bits 8-9: 0 on a VGA box (Shinobi's SYE_CBL_VGA) */

/* The date record syRtcGetDate fills (Shinobi's SYS_RTC_DATE: a 16-bit year, then one byte per field). */
typedef struct {
    u16 year;
    u8 month, day, hour, minute, second, dayOfWeek, ageOfMoon;
} SyRtcDate;

#define SOUND_MODE_KEY "game.sound_mode" /* the console keeps this in its flash; here, the port's settings */

static s32 g_sound_mode, g_sound_mode_read; /* 0 stereo, 1 mono */
static u64 g_timer_base;

/* The port is a VGA box: 640x480 progressive at 60 Hz, so the game reads no broadcast standard from the cable. */
s32 syCblCheck(void) { return CBL_VGA; }

void syHwInit(void) {}

#ifndef PORT_GUEST_INIT_syHwInit2
void syHwInit2(void) {}
#endif

void syHwFinish(void) {}

s32 Sy_CfgInit(void *work)
{
    (void)work;
    return CFG_OK;
}

s32 Sy_CfgExit(void) { return CFG_OK; }

static s32 sound_mode(void)
{
    if (!g_sound_mode_read) {
        g_sound_mode = port_setting_get_int(SOUND_MODE_KEY, 0);
        g_sound_mode_read = 1;
    }
    return g_sound_mode;
}

s32 Sy_CfgSetSoundMode(s32 mode)
{
    if (mode != sound_mode()) port_setting_set_int(SOUND_MODE_KEY, mode);
    g_sound_mode = mode;
    return CFG_OK;
}

s32 Sy_CfgGetSoundMode(s32 *mode)
{
    *mode = sound_mode();
    return CFG_OK;
}

s32 Sy_CfgGetCountry(s32 *country)
{
    *country = PORT_CONSOLE_COUNTRY;
    return CFG_OK;
}

s32 Sy_CfgGetLanguage(s32 *language)
{
    *language = PORT_CONSOLE_LANGUAGE;
    return CFG_OK;
}

s32 Sy_CfgGetBroadcast(s32 *broadcast)
{
    *broadcast = PORT_CONSOLE_BROADCAST;
    return CFG_OK;
}

s32 syRtcInit(void) { return 0; }

void syRtcFinish(void) {}

void Sy_RtcUpdate(void) {}

s32 syRtcGetDate(void *out)
{
    SyRtcDate *date = (SyRtcDate *)out;
    HostTime t;
    host_local_time(&t);
    date->year = t.year;
    date->month = (u8)t.month;
    date->day = (u8)t.day;
    date->hour = (u8)t.hour;
    date->minute = (u8)t.minute;
    date->second = (u8)t.second;
    date->dayOfWeek = (u8)t.day_of_week;
    date->ageOfMoon = 0;
    return 0;
}

void Sy_TimerStart(void) { g_timer_base = host_ticks(TIMER_HZ); }

s32 Sy_TimerGetCount(void) { return session_timer((s32)(u32)(host_ticks(TIMER_HZ) - g_timer_base)); }

/* The operand-cache invalidate and write-back over a range (ocbi / ocbwb loops in the library): the host's caches
 * are coherent, so neither has anything to do. */
void syCacheOCI(void *addr, u32 size)
{
    (void)addr;
    (void)size;
}

void syCacheOCWB(void *addr, u32 size)
{
    (void)addr;
    (void)size;
}
