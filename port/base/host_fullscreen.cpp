// Alt+Enter and F11 (host_window.cpp's handle): the switch between full screen and a window, and the new output size it
// brings (gfx_resize), each timed: the log has "window: full screen on in X ms" and "window: output WxH resized in X ms".
// They run on the game's thread, the one that also makes the sound, so their time is time the sound device is not fed.
// Logged only with --window-toggle ("log": timed, no switches made). --window-toggle VB[,VB...] (a test aid): an Alt+Enter at each vertical blank, put in SDL's own event queue, so it goes
// the way a real one goes (gfx_pump, handle, under the device-context lock); a run that plays by itself can switch too.
// Nearest existing: --kbm-inject (input_kbm_inject.c) - the pad's keys only, read when the game reads its pad; the
// window's own keys (Alt+Enter, F11) never pass through it.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <SDL3/SDL.h>
#include <cstdlib>
#include <cstring>
#include "host.h"
#include "present.h"
#include "host_internal.hpp"

namespace {
unsigned g_at[64], g_n, g_next, g_log; // --window-toggle's blanks, the next one due, and whether to log

double ms_since(LARGE_INTEGER a)
{
    LARGE_INTEGER b, f;
    QueryPerformanceCounter(&b);
    QueryPerformanceFrequency(&f);
    return static_cast<double>(b.QuadPart - a.QuadPart) * 1000.0 / static_cast<double>(f.QuadPart);
}
} // namespace

namespace host {

int fullscreen_option(const char *arg, const char *value)
{
    if (!value || std::strcmp(arg, "--window-toggle")) return 0;
    g_n = g_next = 0, g_log = 1;
    for (const char *p = value; *p && g_n < 64;) {
        char *end;
        unsigned long v = std::strtoul(p, &end, 10);
        if (end == p) break;
        g_at[g_n++] = static_cast<unsigned>(v);
        p = *end == ',' ? end + 1 : end;
    }
    return 2;
}

// gfx_pump: --window-toggle's Alt+Enter that is due, into SDL's queue (handled at this pump's poll or the next)
void fullscreen_pump(unsigned window_id)
{
    if (g_next >= g_n || port_vblank_count() < g_at[g_next]) return;
    g_next++;
    SDL_Event e;
    std::memset(&e, 0, sizeof e);
    e.type = SDL_EVENT_KEY_DOWN;
    e.key.timestamp = SDL_GetTicksNS();
    e.key.windowID = static_cast<SDL_WindowID>(window_id);
    e.key.scancode = SDL_SCANCODE_RETURN;
    e.key.key = SDLK_RETURN;
    e.key.mod = SDL_KMOD_LALT;
    e.key.down = true;
    if (!SDL_PushEvent(&e)) port_log("host: --window-toggle: the Alt+Enter not queued: %s\n", SDL_GetError());
}

// Alt+Enter or F11: the switch, timed
void fullscreen_key(bool on)
{
    LARGE_INTEGER a;
    QueryPerformanceCounter(&a);
    window_set_fullscreen(on);
    if (g_log) port_log("window: full screen %s in %.1f ms at vertical blank %u\n", on ? "on" : "off", ms_since(a), port_vblank_count());
}

// a new pixel size: the output resized (gfx_resize), timed
void output_resize(unsigned w, unsigned h)
{
    LARGE_INTEGER a;
    QueryPerformanceCounter(&a);
    gfx_resize(w, h);
    if (g_log) port_log("window: output %ux%u resized in %.1f ms at vertical blank %u\n", w, h, ms_since(a), port_vblank_count());
}

} // namespace host
