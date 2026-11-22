// --present-thread's lock around the device context (host.h), split from host_window.cpp at its 400-line cap.
// Nearest existing: host_window.cpp - the window and its events; this lock is shared by both threads and needs none of
// the window's state.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include "base.h"
#include "host.h"

// The game's thread is the window's: while it waits it answers messages sent to the window, since a present on the other
// thread can wait for those. It says it is waiting, so the other thread, which draws frame after frame, cannot keep it out.
static CRITICAL_SECTION g_gfx_cs;
static volatile LONG g_gfx_mt, g_gfx_wanted, g_gfx_waits, g_gfx_takes; static LONGLONG g_gfx_wait_us; /* the game's thread's waits and takes (gfx_lock_report) */
static __declspec(thread) int g_gfx_present_thread, g_gfx_depth; /* depth: this thread's takes still held (a nested one waits for nothing) */

extern "C" void gfx_lock_on(void)
{
    InitializeCriticalSection(&g_gfx_cs);
    g_gfx_mt = 1;
}

extern "C" void gfx_lock(void)
{
    if (!g_gfx_mt) return;
    if (g_gfx_present_thread || g_gfx_depth++) { /* that thread, or a take inside one this thread holds */
        EnterCriticalSection(&g_gfx_cs);
        return;
    }
    InterlockedIncrement(&g_gfx_takes);
    InterlockedIncrement(&g_gfx_wanted);
    if (!TryEnterCriticalSection(&g_gfx_cs)) {
        LARGE_INTEGER a, b, f;
        QueryPerformanceCounter(&a);
        do {
            MSG m;
            PeekMessageW(&m, NULL, 0, 0, PM_NOREMOVE | PM_QS_SENDMESSAGE);
            SwitchToThread();
        } while (!TryEnterCriticalSection(&g_gfx_cs));
        QueryPerformanceCounter(&b);
        QueryPerformanceFrequency(&f);
        g_gfx_waits++, g_gfx_wait_us += (b.QuadPart - a.QuadPart) * 1000000 / f.QuadPart;
        if ((b.QuadPart - a.QuadPart) * 10 >= f.QuadPart)
            port_log("gfx: the game's thread waited %lld ms for the device context\n", (b.QuadPart - a.QuadPart) * 1000 / f.QuadPart);
    }
    InterlockedDecrement(&g_gfx_wanted);
}

extern "C" void gfx_unlock(void)
{
    if (!g_gfx_mt) return;
    if (!g_gfx_present_thread && g_gfx_depth > 0) g_gfx_depth--;
    LeaveCriticalSection(&g_gfx_cs);
}

extern "C" void gfx_lock_present_thread(void) { g_gfx_present_thread = 1; }
extern "C" int gfx_on_present_thread(void) { return g_gfx_present_thread; }
extern "C" int gfx_lock_wanted(void) { return g_gfx_wanted != 0; }
extern "C" void gfx_lock_waits(unsigned *n, unsigned long long *us) { *n = (unsigned)g_gfx_waits, *us = (unsigned long long)g_gfx_wait_us; }

// present.c's 5 s lines: the game's thread's waits for the lock (as before), and its takes of it (a nested take not counted).
extern "C" void gfx_lock_report(double secs)
{
    static unsigned waits0, takes0;
    static unsigned long long us0;
    unsigned n = (unsigned)g_gfx_waits, t = (unsigned)g_gfx_takes;
    unsigned long long us = (unsigned long long)g_gfx_wait_us;
    if (n != waits0)
        port_log("gfx: the game's thread waited %u time(s) for the device context in those %.1f s, %.1f ms in all\n", n - waits0,
                 secs, (double)(us - us0) / 1000.0);
    if (t != takes0) port_log("gfx: the game's thread took the device context %u time(s) in those %.1f s\n", t - takes0, secs);
    waits0 = n, us0 = us, takes0 = t;
}

// A console's picture on the game's thread (gfx_batch(1) .. gfx_batch(0)): its device work, from composing it to posting it,
// under one take of the lock, not one a step, since each take could meet the thread that shows frames. A window pump asked
// for inside (a post's) runs at the end, with the lock let go: a menu held open, which runs the game from inside the
// pump, must never hold it. Only the game's thread calls these.
static int g_batch, g_batch_pump;
extern "C" void gfx_batch(int on)
{
    if (on) {
        gfx_lock();
        g_batch++;
        return;
    }
    int pump = --g_batch == 0 && g_batch_pump;
    if (pump) g_batch_pump = 0;
    gfx_unlock();
    if (pump) gfx_pump();
}
extern "C" int gfx_batch_pump_later(void) { return g_batch ? (g_batch_pump = 1) : 0; }
