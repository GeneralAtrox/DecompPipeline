// The stopped screen's words and its four actions (host_stopped_screen.cpp draws them): what each kind of end says to the
// player, Copy agent prompt (the reason and the log's tail, as F9's prompt leads), Open the log, and Try again (this
// program again on the stopped run's own command line, which waits for that run to end, as File > Restart does).
// Nearest existing: host_online.cpp's start_again - it restarts the run it is in; this process is not that run.
#include <cstdio>
#include <cstring>
#include <string>
#include <windows.h>
#include <shellapi.h>
#include "host.h"
#include "host_internal.hpp"

namespace {

struct Words {
    const char *kind;
    const wchar_t *says;
    bool retry; // Try again may help (the focus starts on it), or not (it starts on Close)
};

const Words k_words[] = {
    {"notready", L"This game isn't ready to play yet: part of its start-up code hasn't been built.", false},
    {"ended", L"The game stopped by itself, before you chose to quit.", true},
    {"unbuilt", L"The game reached a part that hasn't been built yet, so it stopped.", true},
    {"halted", L"The game ran into a problem it couldn't get past, so it stopped.", true},
    {"crash", L"The game crashed. A crash report was saved for the developers.", true},
    {"disc", L"The game's disc image is missing or can't be read.", false},
    {"othergame", L"The disc image is for a different game or region.", false},
    {"device", L"The graphics card stopped responding, so the game had to stop.", true},
    {"memory", L"The game ran out of memory, so it stopped.", true},
    {"watchdog", L"The game stopped responding, so it was stopped.", true},
    {"netdesync", L"The online match went out of step between the two players, so it stopped.", true},
    {"netfailed", L"Online play couldn't start.", true},
    {"failed", L"The game stopped because of an error.", true},
};

std::wstring g_kind, g_tech, g_log, g_title;
unsigned long g_parent;

const Words &words()
{
    for (const Words &w : k_words)
        if (g_kind == std::wstring(w.kind, w.kind + std::strlen(w.kind))) return w;
    return k_words[sizeof k_words / sizeof k_words[0] - 1];
}

bool is_ours(const std::wstring &a)
{
    return a == L"--stopped-screen" || a == L"--stopped-tech" || a == L"--stopped-log" || a == L"--stopped-parent" ||
           a == L"--stopped-window";
}

// The log's last lines (at most 80, from its last 48 KB), read while the stopped run still holds it open.
std::wstring log_tail()
{
    HANDLE f = CreateFileW(g_log.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                           OPEN_EXISTING, 0, nullptr);
    if (f == INVALID_HANDLE_VALUE) return L"(the log could not be read)\r\n";
    LARGE_INTEGER size{};
    GetFileSizeEx(f, &size);
    LONGLONG from = size.QuadPart > 49152 ? size.QuadPart - 49152 : 0;
    LARGE_INTEGER at{};
    at.QuadPart = from;
    SetFilePointerEx(f, at, nullptr, FILE_BEGIN);
    std::string bytes(static_cast<size_t>(size.QuadPart - from), '\0');
    DWORD got = 0;
    ReadFile(f, bytes.data(), static_cast<DWORD>(bytes.size()), &got, nullptr);
    CloseHandle(f);
    bytes.resize(got);
    size_t cut = bytes.size(), lines = 0;
    while (cut > 0 && lines <= 80)
        if (bytes[--cut] == '\n') lines++;
    if (lines > 80) bytes.erase(0, cut + 1);
    std::wstring out;
    for (char c : bytes) {
        if (c == '\n' && (out.empty() || out.back() != L'\r')) out += L'\r';
        out += static_cast<unsigned char>(c) < 0x80 ? static_cast<wchar_t>(c) : L'?';
    }
    return out;
}

} // namespace

namespace host {

void stopped_args(const std::wstring &kind, const std::wstring &tech, const std::wstring &log, unsigned long parent)
{
    g_kind = kind, g_tech = tech, g_log = log, g_parent = parent;
}

void stopped_set_title(const std::wstring &title)
{
    g_title = title;
}

const wchar_t *stopped_says() { return words().says; }
const wchar_t *stopped_tech() { return g_tech.c_str(); }
bool stopped_retry_first() { return words().retry; }

bool stopped_copy(void *hwnd)
{
    std::wstring t = L"The game \"" + (g_title.empty() ? std::wstring(L"Phangrade") : g_title) +
                     L"\" stopped inside its Phangrade window, and the player was shown: \"" + words().says +
                     L"\" Read the reason and the log below, find the cause, and say what to fix.\r\n\r\nTechnical reason: " +
                     g_tech + L"\r\nLog: " + g_log + L"\r\n\r\nThe log's last lines:\r\n" + log_tail();
    HGLOBAL mem = GlobalAlloc(GMEM_MOVEABLE, (t.size() + 1) * sizeof(wchar_t));
    if (!mem) return false;
    std::memcpy(GlobalLock(mem), t.c_str(), (t.size() + 1) * sizeof(wchar_t));
    GlobalUnlock(mem);
    bool ok = false;
    if (OpenClipboard(static_cast<HWND>(hwnd))) {
        ok = EmptyClipboard() && SetClipboardData(CF_UNICODETEXT, mem) != nullptr;
        CloseClipboard();
    }
    if (!ok) GlobalFree(mem);
    return ok;
}

bool stopped_open_log(void *hwnd)
{
    if (g_log.empty()) return false;
    return reinterpret_cast<INT_PTR>(ShellExecuteW(static_cast<HWND>(hwnd), L"open", g_log.c_str(), nullptr, nullptr,
                                                   SW_SHOWNORMAL)) > 32;
}

// The game again: this command line less the screen's own options (with their values) and a scripted --menu-pick.
bool stopped_try_again()
{
    int n = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &n), exe[MAX_PATH];
    GetModuleFileNameW(nullptr, exe, MAX_PATH);
    std::wstring cmd = arg_text(exe);
    for (int i = 1; argv && i < n; i++) {
        std::wstring a = argv[i];
        if (is_ours(a) || a == L"--menu-pick") {
            i++;
            continue;
        }
        cmd += L" " + arg_text(a);
    }
    LocalFree(argv);
    SetEnvironmentVariableW(L"PORT_RESUME_WAIT", std::to_wstring(g_parent).c_str()); // the new run waits for the old
    STARTUPINFOW si{};
    si.cb = sizeof si;
    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(exe, cmd.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi);
    SetEnvironmentVariableW(L"PORT_RESUME_WAIT", nullptr);
    if (!ok) return false;
    AllowSetForegroundWindow(pi.dwProcessId);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return true;
}

} // namespace host
