// The on-screen notice (host_notice): one short line over the game's window for a few seconds, for what the player asked
// of the host and cannot otherwise see happen: a save state saved, loaded, refused or an empty slot (save_state_slots.c).
// Its own popup on its own thread, so any thread may call it and the window's own loop is not touched: a layered,
// topmost, click-through window that never takes the focus, placed at the top of the game window's picture. Shown only
// while the game's window is the foreground one (it answers the player's own key or menu choice); no window (headless,
// a check): nothing is made at all. The words also go to the log, by the caller.
// Nearest existing: host_copy_button.cpp's tooltip (a tracked tooltip on the window's thread) - this one needs no hook in
// the window's messages.
#include <windows.h>
#include <cwchar>
#include "host.h"

namespace {

constexpr UINT kShow = WM_APP + 0x31;
constexpr UINT_PTR kHideTimer = 1;
constexpr UINT kShownMs = 4000;
constexpr COLORREF kBg = RGB(22, 24, 28), kText = RGB(232, 234, 238), kAccent = RGB(96, 142, 255);

SRWLOCK g_lock = SRWLOCK_INIT;
wchar_t g_text[256];
HWND g_pop;   // the notice (its own thread's window)
HWND g_game;  // the game's window it was last placed over
INIT_ONCE g_once = INIT_ONCE_STATIC_INIT;

struct Find {
    DWORD pid;
    HWND sdl, any;
};

BOOL CALLBACK find_game(HWND w, LPARAM lp)
{
    auto *f = reinterpret_cast<Find *>(lp);
    DWORD pid = 0;
    GetWindowThreadProcessId(w, &pid);
    if (pid != f->pid || w == g_pop || !IsWindowVisible(w) || GetWindow(w, GW_OWNER)) return TRUE;
    if (GetWindowLongW(w, GWL_EXSTYLE) & WS_EX_TOOLWINDOW) return TRUE;
    wchar_t cls[32] = L"";
    GetClassNameW(w, cls, 32);
    if (!wcscmp(cls, L"SDL_app")) {
        f->sdl = w;
        return FALSE;
    }
    if (!f->any) f->any = w;
    return TRUE;
}

// This process's game window, visible; nullptr when there is none (headless)
HWND game_window()
{
    Find f{GetCurrentProcessId(), nullptr, nullptr};
    EnumWindows(find_game, reinterpret_cast<LPARAM>(&f));
    return f.sdl ? f.sdl : f.any;
}

bool game_in_front(HWND game)
{
    DWORD pid = 0;
    HWND fg = GetForegroundWindow();
    if (!fg) return false;
    GetWindowThreadProcessId(fg, &pid);
    return fg == game || pid == GetCurrentProcessId();
}

HFONT notice_font(unsigned dpi)
{
    return CreateFontW(-MulDiv(17, static_cast<int>(dpi), 96), 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
                       OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
}

void paint(HWND w)
{
    PAINTSTRUCT ps;
    HDC dc = BeginPaint(w, &ps);
    RECT r;
    GetClientRect(w, &r);
    unsigned dpi = g_game ? GetDpiForWindow(g_game) : 96;
    HBRUSH bg = CreateSolidBrush(kBg), line = CreateSolidBrush(kAccent);
    FillRect(dc, &r, bg);
    RECT bar = r;
    bar.right = bar.left + MulDiv(4, static_cast<int>(dpi), 96);
    FillRect(dc, &bar, line);
    DeleteObject(bg), DeleteObject(line);
    wchar_t text[256];
    AcquireSRWLockShared(&g_lock);
    wcscpy_s(text, g_text);
    ReleaseSRWLockShared(&g_lock);
    HFONT f = notice_font(dpi);
    HGDIOBJ old = SelectObject(dc, f);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, kText);
    r.left += MulDiv(18, static_cast<int>(dpi), 96), r.right -= MulDiv(14, static_cast<int>(dpi), 96);
    DrawTextW(dc, text, -1, &r, DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOPREFIX | DT_END_ELLIPSIS);
    SelectObject(dc, old);
    DeleteObject(f);
    EndPaint(w, &ps);
}

// On the notice's thread: placed over the game's picture, at its top, and shown for kShownMs
void show()
{
    HWND game = game_window();
    if (!game || IsIconic(game) || !game_in_front(game)) return;
    g_game = game;
    unsigned dpi = GetDpiForWindow(game);
    wchar_t text[256];
    AcquireSRWLockShared(&g_lock);
    wcscpy_s(text, g_text);
    ReleaseSRWLockShared(&g_lock);
    HDC dc = GetDC(g_pop);
    HFONT f = notice_font(dpi);
    HGDIOBJ old = SelectObject(dc, f);
    RECT t{0, 0, 0, 0};
    DrawTextW(dc, text, -1, &t, DT_SINGLELINE | DT_CALCRECT | DT_NOPREFIX);
    SelectObject(dc, old);
    DeleteObject(f);
    ReleaseDC(g_pop, dc);
    RECT c;
    POINT o{0, 0};
    GetClientRect(game, &c);
    ClientToScreen(game, &o);
    int cw = c.right - c.left, ch = c.bottom - c.top;
    int w = t.right - t.left + MulDiv(32, static_cast<int>(dpi), 96), h = t.bottom - t.top + MulDiv(16, static_cast<int>(dpi), 96);
    if (w > cw - 16) w = cw - 16;
    if (w < 40 || h > ch) return;
    int x = o.x + (cw - w) / 2, y = o.y + ch / 12;
    SetWindowPos(g_pop, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
    InvalidateRect(g_pop, nullptr, TRUE);
    SetTimer(g_pop, kHideTimer, kShownMs, nullptr);
}

LRESULT CALLBACK proc(HWND w, UINT msg, WPARAM wp, LPARAM lp)
{
    switch (msg) {
    case kShow: show(); return 0;
    case WM_TIMER:
        if (wp == kHideTimer) KillTimer(w, kHideTimer), ShowWindow(w, SW_HIDE);
        return 0;
    case WM_PAINT: paint(w); return 0;
    case WM_ERASEBKGND: return 1;
    case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
    case WM_NCHITTEST: return HTTRANSPARENT;
    default: return DefWindowProcW(w, msg, wp, lp);
    }
}

DWORD WINAPI notice_thread(LPVOID ready)
{
    WNDCLASSW wc{};
    wc.lpfnWndProc = proc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"PhangradeNotice";
    RegisterClassW(&wc);
    g_pop = CreateWindowExW(WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
                            wc.lpszClassName, L"", WS_POPUP, 0, 0, 1, 1, nullptr, nullptr, wc.hInstance, nullptr);
    if (g_pop) SetLayeredWindowAttributes(g_pop, 0, 236, LWA_ALPHA);
    SetEvent(static_cast<HANDLE>(ready));
    if (!g_pop) return 0;
    MSG m;
    while (GetMessageW(&m, nullptr, 0, 0) > 0) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return 0;
}

BOOL CALLBACK start(PINIT_ONCE, PVOID, PVOID *)
{
    HANDLE ready = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    HANDLE t = ready ? CreateThread(nullptr, 0, notice_thread, ready, 0, nullptr) : nullptr;
    if (t) WaitForSingleObject(ready, 2000), CloseHandle(t);
    if (ready) CloseHandle(ready);
    return TRUE;
}

} // namespace

extern "C" void host_notice(const char *utf8)
{
    if (!utf8 || !*utf8 || !game_window()) return; // headless: nothing is made
    wchar_t text[256];
    if (!MultiByteToWideChar(CP_UTF8, 0, utf8, -1, text, 256)) return;
    AcquireSRWLockExclusive(&g_lock);
    wcscpy_s(g_text, text);
    ReleaseSRWLockExclusive(&g_lock);
    InitOnceExecuteOnce(&g_once, start, nullptr, nullptr);
    if (g_pop) PostMessageW(g_pop, kShow, 0, 0);
}
