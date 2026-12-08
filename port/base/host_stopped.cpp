// The game window as a container (the user, 2026-12-03: "Phangrade itself should not crash, it should act as a container
// and the game crashes inside it"). When the game's code ends in a way the player did not ask for (its entry function
// returned, a stub or a check stopped it, the start-up could not read the disc or open the device, or it crashed), an
// interactive windowed run does not just vanish: after the log, the dump and the recording are written exactly as before,
// this run starts this same program in its stopped-screen mode (host_stopped_screen.cpp) over its own window, hides its
// window once that one is up, and waits for the player to close it. Only then does it end, with the exit code it would
// have ended with anyway, so a launcher waiting on it sees the same code, later.
//
// Why a second process and not a screen drawn in this one: after a crash or a guest fault nothing in this process can be
// trusted (the heap, the renderer, SDL's state, the game thread's locks), and a port_exit may come from any thread while
// the window's thread is busy or stuck. A fresh process is the only thing sure to be sane. So this side uses no heap: the
// command line is built in a static buffer, and the window is hidden through DefWindowProc, not SDL's own procedure.
//
// A non-interactive run (--headless, --no-window, --no-dialog, a fixed clock, a replay still replaying, a check, setup or
// verify) never gets here: host_main.cpp's crash_install decides once, before the kit starts.
// Nearest existing: host_crash.cpp's message box - a box over a closed window, never more than a line, and no way back in.
#include <cstdio>
#include <cstring>
#include <windows.h>
#include "host.h"
#include "host_internal.hpp"

extern "C" int session_replaying(void); // session.c (session.h is C only)

namespace {

bool g_interactive;
volatile LONG g_once;
wchar_t g_cmd[32768];
wchar_t g_exe[MAX_PATH];

struct Find {
    DWORD pid;
    HWND best;
    long long area;
};

// This run's window: its largest visible top-level window (the SDL window; tooltips and helper windows are smaller).
BOOL CALLBACK find_one(HWND w, LPARAM lp)
{
    Find *f = reinterpret_cast<Find *>(lp);
    DWORD pid = 0;
    RECT r;
    GetWindowThreadProcessId(w, &pid);
    if (pid != f->pid || !IsWindowVisible(w) || !GetWindowRect(w, &r)) return TRUE;
    long long area = static_cast<long long>(r.right - r.left) * (r.bottom - r.top);
    if (area > f->area && r.right - r.left >= 200) f->best = w, f->area = area;
    return TRUE;
}

// Appends text to g_cmd: as it is, or quoted as one argument (then its quotes and control characters become safe ones).
void put(const wchar_t *s, bool quoted)
{
    size_t at = wcslen(g_cmd), room = sizeof g_cmd / sizeof g_cmd[0] - 2;
    if (quoted && at < room) g_cmd[at++] = L'"';
    for (; s && *s && at < room - 1; s++) g_cmd[at++] = !quoted ? *s : *s == L'"' ? L'\'' : (*s < 32 ? L' ' : *s);
    if (quoted && at < room) g_cmd[at++] = L'"';
    g_cmd[at] = 0;
}

void put_narrow(const char *s)
{
    wchar_t w[1024];
    if (!MultiByteToWideChar(CP_UTF8, 0, s ? s : "", -1, w, 1024)) w[0] = 0;
    w[1023] = 0;
    put(w, true);
}

// The kind of end the screen words, or nullptr for an end the player asked for (or a check's own).
const char *classify(const char *why, int code, int kind)
{
    if (kind == HOST_STOPPED_CRASH) return "crash";
    if (kind == HOST_STOPPED_ENTRY) return port_vblank_count() == 0 ? "notready" : "ended";
    if (code == 0) return nullptr;
    const char *w = why ? why : "";
    if (std::strstr(w, "must-work stub")) return "unbuilt";
    switch (code) {
    case 2: return "watchdog";
    case 3: return "halted";
    case 4: return std::strstr(w, "display") ? "device" : std::strstr(w, "memory") ? "memory" : "disc";
    case 5: return "othergame";
    case 6: return "netdesync";
    case 7: return "netfailed";
    default: return std::strstr(w, "memory") ? "memory" : "failed";
    }
}

} // namespace

namespace host {

void stopped_install(bool interactive)
{
    g_interactive = interactive;
}

// The stopped screen for this run: started, this run's window hidden under it, and waited for. False if it could not
// start (then the caller does what it did before). Safe in a crash handler: no heap, no SDL, no C++ library.
bool stopped_show(const char *kind, const char *tech, int code)
{
    if (!g_interactive) return false;
    if (InterlockedExchange(&g_once, 1))
        for (;;) Sleep(INFINITE); // another thread shows it already; that one decides how this run ends
    Find f{GetCurrentProcessId(), nullptr, 0};
    EnumWindows(find_one, reinterpret_cast<LPARAM>(&f));
    wchar_t num[64];
    g_cmd[0] = 0;
    put(GetCommandLineW(), false);
    put(L" --stopped-screen ", false);
    put_narrow(kind);
    put(L" --stopped-tech ", false);
    put_narrow(tech);
    put(L" --stopped-log ", false);
    put_narrow(port_log_path());
    swprintf_s(num, 64, L" --stopped-parent %lu --stopped-window %llu", GetCurrentProcessId(),
               static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(f.best)));
    put(num, false);
    GetModuleFileNameW(nullptr, g_exe, MAX_PATH);
    STARTUPINFOW si{};
    si.cb = sizeof si;
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(g_exe, g_cmd, nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi)) {
        port_log("STOPPED: the stopped screen could not start (error %lu)\n", GetLastError());
        port_log_flush();
        return false;
    }
    port_log("STOPPED: the window stays open on the stopped screen (%s, process %lu); this run ends with exit code %d "
             "when the player closes it\n", kind, pi.dwProcessId, code);
    port_log_flush();
    AllowSetForegroundWindow(pi.dwProcessId);
    WaitForInputIdle(pi.hProcess, 10000); // its window is up: this one goes from under it
    if (f.best) {
        if (GetWindowThreadProcessId(f.best, nullptr) == GetCurrentThreadId()) {
            SetWindowLongPtrW(f.best, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(DefWindowProcW)); // not SDL's any more
            ShowWindow(f.best, SW_HIDE);
        } else {
            ShowWindowAsync(f.best, SW_HIDE); // the window's own thread, if it still pumps
        }
    }
    // Messages sent to this thread's windows are taken (a hidden window that never answers holds up other programs);
    // posted ones are dropped: nothing of the game runs again.
    for (;;) {
        DWORD r = MsgWaitForMultipleObjects(1, &pi.hProcess, FALSE, INFINITE, QS_ALLINPUT);
        if (r != WAIT_OBJECT_0 + 1) break;
        MSG m;
        while (PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE)) {
        }
    }
    DWORD out = 0;
    GetExitCodeProcess(pi.hProcess, &out);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    port_log("STOPPED: the player chose %s\n", out == kStoppedAgain ? "Try again (a new run was started; it waits for this "
                                                                      "one to end)"
                                                : out == 0 ? "Close" : "nothing (the stopped screen ended by itself)");
    port_log_flush();
    return true;
}

} // namespace host

// host.h: a console kit's port_exit (and the guest fault handler) reports its end here, after its log and before it ends.
extern "C" void host_stopped(const char *why, int code, int kind)
{
    if (!g_interactive) return;
    if (kind != HOST_STOPPED_CRASH && session_replaying()) return; // a replay ends as it always did
    const char *k = classify(why, code, kind);
    if (!k) return;
    char tech[700];
    std::snprintf(tech, sizeof tech, "%s (exit code %d, after %u vertical blanks)", why ? why : "?", code,
                  port_vblank_count());
    host::stopped_show(k, tech, code);
}
