// The stopped screen (host_stopped.cpp starts it): this program run as
//   port.exe <the stopped run's own arguments> --stopped-screen KIND --stopped-tech TEXT --stopped-log FILE
//            --stopped-parent PID --stopped-window HWND
// It opens where the stopped run's window was (full screen if that was), with that window's title, and says in one sentence
// what happened, with the technical reason under it for agents, and four actions: Copy agent prompt, Open the log, Try
// again, Close. Mouse, keyboard (arrows and Tab move, Enter or Space acts, Esc closes, F9 copies) and an XInput controller
// (the D-pad or left stick moves, A acts, B closes). It draws with GDI only: nothing of a console or the renderer runs.
// It exits 0 on Close and kStoppedAgain once Try again has started the game again. PORT_STOPPED_TEST=1 (a test run): it
// takes no focus and reads no controller, so only posted messages drive it.
// Nearest existing: port/shell/shell.c - the empty Phangrade window, which needs the renderer and the whole base.
#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <string>
#include <windows.h>
#include <shellapi.h>
#include <xinput.h>
#include "host.h"
#include "host_internal.hpp"

namespace {

enum { kCopy, kLog, kAgain, kClose, kButtons };
const wchar_t *const k_label[kButtons] = {L"Copy agent prompt", L"Open the log", L"Try again", L"Close"};
constexpr UINT_PTR kPadTimer = 1, kNoteTimer = 2;

HWND g_hwnd;
int g_focus = kClose, g_hot = -1, g_result;
const wchar_t *g_note; // "Copied" or "Couldn't copy" on the copy button for a moment
bool g_test;
using GetState = DWORD(WINAPI *)(DWORD, XINPUT_STATE *);
GetState g_pad;
WORD g_pad_held;

struct Layout {
    int unit;
    RECT says, tech, button[kButtons];
    HFONT big, small, label;
};

int scaled(int px) { return MulDiv(px, static_cast<int>(GetDpiForWindow(g_hwnd)), 96); }

HFONT font(int px, int weight)
{
    return CreateFontW(-px, 0, 0, 0, weight, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                       CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
}

int text_height(HDC dc, HFONT f, const wchar_t *s, int width)
{
    RECT r{0, 0, width, 0};
    HGDIOBJ old = SelectObject(dc, f);
    DrawTextW(dc, s, -1, &r, DT_CALCRECT | DT_WORDBREAK | DT_CENTER | DT_NOPREFIX);
    SelectObject(dc, old);
    return r.bottom;
}

// Sizes from the client area: the sentence, the reason and the buttons as one column, centred. The caller frees the fonts.
Layout layout(HDC dc, int cw, int ch)
{
    Layout l{};
    l.unit = std::max(scaled(16), std::min(cw * 10 / 16, ch) / 26);
    int u = l.unit, margin = u * 3 / 2, width = std::min(cw - 2 * margin, u * 28);
    l.big = font(u * 5 / 4, FW_SEMIBOLD);
    l.small = font(std::max(scaled(12), u * 3 / 5), FW_NORMAL);
    l.label = font(std::max(scaled(13), u * 3 / 4), FW_SEMIBOLD);
    int says_h = text_height(dc, l.big, host::stopped_says(), width);
    int tech_line = text_height(dc, l.small, L"Ag", width);
    int tech_h = std::min(text_height(dc, l.small, host::stopped_tech(), width), tech_line * 4);
    int bw[kButtons], bh = u * 9 / 5, gap = u / 2, row = 0;
    HGDIOBJ old = SelectObject(dc, l.label);
    for (int i = 0; i < kButtons; i++) {
        SIZE s{};
        GetTextExtentPoint32W(dc, k_label[i], static_cast<int>(wcslen(k_label[i])), &s);
        bw[i] = s.cx + u * 3 / 2;
        row += bw[i] + (i ? gap : 0);
    }
    SelectObject(dc, old);
    bool two_rows = row > width;
    int buttons_h = two_rows ? 2 * bh + gap : bh;
    int top = std::max(margin, (ch - (says_h + u * 3 / 5 + tech_h + u * 6 / 5 + buttons_h)) / 2), left = (cw - width) / 2;
    l.says = {left, top, left + width, top + says_h};
    top += says_h + u * 3 / 5;
    l.tech = {left, top, left + width, top + tech_h};
    top += tech_h + u * 6 / 5;
    if (two_rows) { // two by two, each half the column
        int half = (std::min(width, u * 20) - gap) / 2, x0 = (cw - (2 * half + gap)) / 2;
        for (int i = 0; i < kButtons; i++) {
            int x = x0 + (i % 2) * (half + gap), y = top + (i / 2) * (bh + gap);
            l.button[i] = {x, y, x + half, y + bh};
        }
    } else {
        int x = (cw - row) / 2;
        for (int i = 0; i < kButtons; i++, x += gap) l.button[i] = {x, top, x + bw[i], top + bh}, x += bw[i];
    }
    return l;
}

void free_fonts(Layout &l)
{
    DeleteObject(l.big);
    DeleteObject(l.small);
    DeleteObject(l.label);
}

void paint(HDC out, int cw, int ch)
{
    HDC dc = CreateCompatibleDC(out);
    HBITMAP bmp = CreateCompatibleBitmap(out, cw, ch);
    HGDIOBJ old_bmp = SelectObject(dc, bmp);
    RECT all{0, 0, cw, ch};
    HBRUSH bg = CreateSolidBrush(RGB(0x16, 0x18, 0x1d));
    FillRect(dc, &all, bg);
    DeleteObject(bg);
    Layout l = layout(dc, cw, ch);
    SetBkMode(dc, TRANSPARENT);
    HGDIOBJ old_font = SelectObject(dc, l.big);
    SetTextColor(dc, RGB(0xf2, 0xf3, 0xf5));
    DrawTextW(dc, host::stopped_says(), -1, &l.says, DT_WORDBREAK | DT_CENTER | DT_NOPREFIX);
    SelectObject(dc, l.small);
    SetTextColor(dc, RGB(0x9a, 0xa0, 0xaa));
    DrawTextW(dc, host::stopped_tech(), -1, &l.tech, DT_WORDBREAK | DT_CENTER | DT_NOPREFIX | DT_END_ELLIPSIS);
    SelectObject(dc, l.label);
    for (int i = 0; i < kButtons; i++) {
        bool focus = i == g_focus, hot = i == g_hot;
        COLORREF fill = focus ? RGB(0x3b, 0x6f, 0xd8) : hot ? RGB(0x38, 0x3e, 0x4b) : RGB(0x2a, 0x2f, 0x3a);
        HBRUSH b = CreateSolidBrush(fill);
        HPEN p = CreatePen(PS_SOLID, std::max(1, scaled(focus ? 2 : 1)), focus ? RGB(0xb8, 0xcc, 0xf5) : RGB(0x44, 0x4b, 0x58));
        HGDIOBJ ob = SelectObject(dc, b), op = SelectObject(dc, p);
        RECT &r = l.button[i];
        RoundRect(dc, r.left, r.top, r.right, r.bottom, l.unit / 3, l.unit / 3);
        SelectObject(dc, ob);
        SelectObject(dc, op);
        DeleteObject(b);
        DeleteObject(p);
        SetTextColor(dc, focus ? RGB(0xff, 0xff, 0xff) : RGB(0xd8, 0xdc, 0xe4));
        DrawTextW(dc, i == kCopy && g_note ? g_note : k_label[i], -1, &r, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
    }
    SelectObject(dc, old_font);
    free_fonts(l);
    BitBlt(out, 0, 0, cw, ch, dc, 0, 0, SRCCOPY);
    SelectObject(dc, old_bmp);
    DeleteObject(bmp);
    DeleteDC(dc);
}

int hit(int x, int y)
{
    RECT c;
    GetClientRect(g_hwnd, &c);
    HDC dc = GetDC(g_hwnd);
    Layout l = layout(dc, c.right, c.bottom);
    ReleaseDC(g_hwnd, dc);
    free_fonts(l);
    for (int i = 0; i < kButtons; i++)
        if (PtInRect(&l.button[i], POINT{x, y})) return i;
    return -1;
}

void act(int i)
{
    g_focus = i;
    if (i == kCopy) {
        g_note = host::stopped_copy(g_hwnd) ? L"Copied" : L"Couldn't copy";
        SetTimer(g_hwnd, kNoteTimer, 2000, nullptr);
    } else if (i == kLog) {
        host::stopped_open_log(g_hwnd);
    } else if (i == kAgain) {
        if (host::stopped_try_again()) {
            g_result = host::kStoppedAgain;
            DestroyWindow(g_hwnd);
            return;
        }
    } else {
        DestroyWindow(g_hwnd);
        return;
    }
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

void move(int by)
{
    g_focus = (g_focus + by + kButtons) % kButtons;
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

// The controller: a press is a button down now and up at the last poll; the stick counts as the D-pad past half way.
void pad_poll()
{
    XINPUT_STATE s{};
    if (!g_pad || GetForegroundWindow() != g_hwnd || g_pad(0, &s) != ERROR_SUCCESS) {
        g_pad_held = 0;
        return;
    }
    WORD b = s.Gamepad.wButtons;
    if (s.Gamepad.sThumbLX > 16384) b |= XINPUT_GAMEPAD_DPAD_RIGHT;
    if (s.Gamepad.sThumbLX < -16384) b |= XINPUT_GAMEPAD_DPAD_LEFT;
    if (s.Gamepad.sThumbLY > 16384) b |= XINPUT_GAMEPAD_DPAD_UP;
    if (s.Gamepad.sThumbLY < -16384) b |= XINPUT_GAMEPAD_DPAD_DOWN;
    WORD down = b & ~g_pad_held;
    g_pad_held = b;
    if (down & (XINPUT_GAMEPAD_DPAD_LEFT | XINPUT_GAMEPAD_DPAD_UP)) move(-1);
    if (down & (XINPUT_GAMEPAD_DPAD_RIGHT | XINPUT_GAMEPAD_DPAD_DOWN)) move(1);
    if (down & XINPUT_GAMEPAD_A) act(g_focus);
    else if (down & XINPUT_GAMEPAD_B) act(kClose);
}

LRESULT CALLBACK proc(HWND w, UINT msg, WPARAM wp, LPARAM lp)
{
    switch (msg) {
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(w, &ps);
        RECT c;
        GetClientRect(w, &c);
        if (c.right > 0 && c.bottom > 0) paint(dc, c.right, c.bottom);
        EndPaint(w, &ps);
        return 0;
    }
    case WM_ERASEBKGND: return 1;
    case WM_SIZE: InvalidateRect(w, nullptr, FALSE); return 0;
    case WM_DPICHANGED: {
        const RECT *r = reinterpret_cast<const RECT *>(lp);
        SetWindowPos(w, nullptr, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE);
        return 0;
    }
    case WM_MOUSEMOVE: {
        int h = hit(static_cast<short>(LOWORD(lp)), static_cast<short>(HIWORD(lp)));
        if (h != g_hot) g_hot = h, InvalidateRect(w, nullptr, FALSE);
        TRACKMOUSEEVENT t{sizeof t, TME_LEAVE, w, 0};
        TrackMouseEvent(&t);
        return 0;
    }
    case WM_MOUSELEAVE: g_hot = -1, InvalidateRect(w, nullptr, FALSE); return 0;
    case WM_LBUTTONUP: {
        int h = hit(static_cast<short>(LOWORD(lp)), static_cast<short>(HIWORD(lp)));
        if (h >= 0) act(h);
        return 0;
    }
    case WM_KEYDOWN:
        if (wp == VK_LEFT || wp == VK_UP || (wp == VK_TAB && GetKeyState(VK_SHIFT) < 0)) move(-1);
        else if (wp == VK_RIGHT || wp == VK_DOWN || wp == VK_TAB) move(1);
        else if (wp == VK_RETURN || wp == VK_SPACE) act(g_focus);
        else if (wp == VK_ESCAPE) act(kClose);
        else if (wp == VK_F9) act(kCopy);
        return 0;
    case WM_TIMER:
        if (wp == kPadTimer) pad_poll();
        else if (wp == kNoteTimer) KillTimer(w, kNoteTimer), g_note = nullptr, InvalidateRect(w, nullptr, FALSE);
        return 0;
    case WM_CLOSE: act(kClose); return 0;
    case WM_DESTROY: PostQuitMessage(0); return 0;
    default: return DefWindowProcW(w, msg, wp, lp);
    }
}

// Where the stopped run's window was: its outer rectangle, and whether it filled its monitor (full screen).
bool parent_place(HWND parent, RECT *r, bool *full)
{
    if (!parent || !IsWindow(parent) || !GetWindowRect(parent, r) || r->right - r->left < 200) return false;
    MONITORINFO mi{};
    mi.cbSize = sizeof mi;
    GetMonitorInfoW(MonitorFromRect(r, MONITOR_DEFAULTTONEAREST), &mi);
    *full = EqualRect(r, &mi.rcMonitor) != 0;
    return true;
}

} // namespace

namespace host {

int stopped_screen_main()
{
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    int n = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &n);
    std::wstring kind, tech, log;
    unsigned long parent = 0;
    HWND parent_hwnd = nullptr;
    for (int i = 1; argv && i + 1 < n; i++) {
        std::wstring a = argv[i], v = argv[i + 1];
        if (a == L"--stopped-screen") kind = v;
        else if (a == L"--stopped-tech") tech = v;
        else if (a == L"--stopped-log") log = v;
        else if (a == L"--stopped-parent") parent = std::wcstoul(v.c_str(), nullptr, 10);
        else if (a == L"--stopped-window") parent_hwnd = reinterpret_cast<HWND>(static_cast<uintptr_t>(_wcstoui64(v.c_str(), nullptr, 10)));
    }
    LocalFree(argv);
    stopped_args(kind, tech, log, parent);
    wchar_t title[256] = L"Phangrade";
    if (parent_hwnd && IsWindow(parent_hwnd) && !GetWindowTextW(parent_hwnd, title, 256)) wcscpy_s(title, L"Phangrade");
    stopped_set_title(title);
    g_focus = stopped_retry_first() ? kAgain : kClose;
    wchar_t test[8] = L"";
    g_test = GetEnvironmentVariableW(L"PORT_STOPPED_TEST", test, 8) && test[0] == L'1';
    HINSTANCE inst = GetModuleHandleW(nullptr);
    wchar_t exe[MAX_PATH];
    GetModuleFileNameW(nullptr, exe, MAX_PATH);
    HICON big = nullptr, small = nullptr;
    ExtractIconExW(exe, 0, &big, &small, 1);
    WNDCLASSEXW wc{sizeof wc};
    wc.lpfnWndProc = proc;
    wc.hInstance = inst;
    wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
    wc.hIcon = big ? big : LoadIconW(nullptr, MAKEINTRESOURCEW(32512));
    wc.hIconSm = small;
    wc.lpszClassName = L"PhangradeStopped";
    RegisterClassExW(&wc);
    RECT r{};
    bool full = false;
    if (!parent_place(parent_hwnd, &r, &full)) { // no window to stand in for: a centred one, 1280x800 or what fits
        MONITORINFO mi{};
        mi.cbSize = sizeof mi;
        GetMonitorInfoW(MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY), &mi);
        RECT &a = mi.rcWork;
        int w = std::min(1280L, (a.right - a.left) * 4 / 5), h = std::min(800L, (a.bottom - a.top) * 4 / 5);
        r = {a.left + (a.right - a.left - w) / 2, a.top + (a.bottom - a.top - h) / 2, 0, 0};
        r.right = r.left + w, r.bottom = r.top + h;
    }
    DWORD style = full ? WS_POPUP : WS_OVERLAPPEDWINDOW, ex = g_test ? WS_EX_NOACTIVATE : 0;
    g_hwnd = CreateWindowExW(ex, wc.lpszClassName, title, style, r.left, r.top, r.right - r.left, r.bottom - r.top, nullptr,
                             nullptr, inst, nullptr);
    if (!g_hwnd) return 1;
    ShowWindow(g_hwnd, g_test ? SW_SHOWNOACTIVATE : SW_SHOW);
    UpdateWindow(g_hwnd);
    if (!g_test) {
        SetForegroundWindow(g_hwnd);
        if (HMODULE x = LoadLibraryW(L"xinput1_4.dll"))
            g_pad = reinterpret_cast<GetState>(reinterpret_cast<void *>(GetProcAddress(x, "XInputGetState")));
        SetTimer(g_hwnd, kPadTimer, 33, nullptr);
    }
    MSG m;
    while (GetMessageW(&m, nullptr, 0, 0) > 0) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return g_result;
}

} // namespace host
