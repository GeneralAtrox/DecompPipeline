#include "backup_menu.h"
/* Optional standalone host. Window, sound, input and text use Windows' own libraries. */
#include <windows.h>
#include <windowsx.h>
#include <commdlg.h>
#include <shellapi.h>
#include <shlobj.h>
#include <xinput.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include "host.h"
#include "native_game.h"
#include "present_cpu.h"
#include "menu_state.h"
#include "startup.h"
#include "sat_disc.h"
#include "scene.h"
#include "pal.h"
enum { MENU_HD_LOGO = 0x1400, MENU_HD_PLAYER = 0x1410 };
static HWND window;
static RECT screen;
static PgNativeMouse mouse;
static int in_menu, request_open;
static WCHAR dropped[MAX_PATH], ini[MAX_PATH];
static void viewport(void)
{
    RECT r;
    GetClientRect(window, &r);
    int w = r.right, h = r.bottom;
    if (w * 3 > h * 4)
        w = h * 4 / 3;
    else
        h = w * 3 / 4;
    screen.left = (r.right - w) / 2;
    screen.right = screen.left + w;
    screen.top = (r.bottom - h) / 2;
    screen.bottom = screen.top + h;
}
static void pointer(int x, int y)
{
    int w = screen.right - screen.left, h = screen.bottom - screen.top;
    mouse.captured =
        (u8)(w && h && x >= screen.left && x < screen.right && y >= screen.top && y < screen.bottom);
    if (mouse.captured) {
        mouse.x = (x - screen.left) * 640.f / w;
        mouse.y = (y - screen.top) * 480.f / h;
    }
}
static void toggle_resolution(HWND win, int item)
{
    int logo = item == MENU_HD_LOGO;
    int *enabled = logo ? &sat_intro_hd : &sat_menu_hd;
    *enabled = !*enabled;
    port_setting_set_int(logo ? "HighResolutionLogo" : "HighResolutionMenu", *enabled);
    CheckMenuItem(GetSystemMenu(win,FALSE), item, MF_BYCOMMAND | (*enabled ? MF_CHECKED : MF_UNCHECKED));
}
static LRESULT CALLBACK events(HWND win, UINT msg, WPARAM wp, LPARAM lp)
{
    switch (msg) {
    case WM_SIZE:
        if (window) {
            viewport();
            InvalidateRect(win, NULL, TRUE);
        }
        return 0;
    case WM_CLOSE:
        DestroyWindow(win);
        return 0;
    case WM_DESTROY:
        sat_frontend_quit();
        window = NULL;
        return 0;
    case WM_KILLFOCUS:
        mouse = (PgNativeMouse){0};
        return 0;
    case WM_MOUSEMOVE:
        pointer(GET_X_LPARAM(lp), GET_Y_LPARAM(lp));
        return 0;
    case WM_LBUTTONDOWN:
    case WM_RBUTTONDOWN:
        pointer(GET_X_LPARAM(lp), GET_Y_LPARAM(lp));
        if (mouse.captured) {
            u32 b = msg == WM_LBUTTONDOWN ? 1 : 2;
            mouse.buttons |= b;
            mouse.pressed |= b;
            SetCapture(win);
        }
        return 0;
    case WM_LBUTTONUP:
    case WM_RBUTTONUP:
        mouse.buttons &= ~(msg == WM_LBUTTONUP ? 1u : 2u);
        if (!mouse.buttons)
            ReleaseCapture();
        return 0;
    case WM_MOUSEWHEEL:
        mouse.wheel += GET_WHEEL_DELTA_WPARAM(wp) / WHEEL_DELTA;
        return 0;
    case WM_SYSCOMMAND:
        if ((wp & 0xfff0) == MENU_HD_LOGO || (wp & 0xfff0) == MENU_HD_PLAYER) {
            toggle_resolution(win, (int)(wp & 0xfff0));
            return 0;
        }
        break;
    case WM_KEYDOWN:
        if (wp == VK_F2 || wp == VK_F3) {
            if (!(lp & (1L << 30))) toggle_resolution(win, wp == VK_F2 ? MENU_HD_LOGO : MENU_HD_PLAYER);
            return 0;
        }
        if (wp == 'O' && (GetKeyState(VK_CONTROL) & 0x8000) && !(lp & (1L << 30)))
            request_open = 1;
        break;
    case WM_DROPFILES:
        DragQueryFileW((HDROP)wp, 0, dropped, MAX_PATH);
        DragFinish((HDROP)wp);
        request_open = 1;
        return 0;
    }
    return DefWindowProcW(win, msg, wp, lp);
}
static int mount(const WCHAR *name)
{
    char path[MAX_PATH * 4];
    if (!WideCharToMultiByte(CP_UTF8, 0, name, -1, path, sizeof path, NULL, NULL))
        return 0;
    return sat_disc_open(path) == 0;
}
static int choose_disc(void)
{
    WCHAR path[MAX_PATH] = L"";
    int playing = cd.state == PLAYING;
    if (playing)
        cd_action(4);
    if (*dropped) {
        lstrcpynW(path, dropped, MAX_PATH);
        dropped[0] = 0;
    } else {
        OPENFILENAMEW dlg = {0};
        dlg.lStructSize = sizeof dlg;
        dlg.hwndOwner = window;
        dlg.lpstrFile = path;
        dlg.nMaxFile = MAX_PATH;
        dlg.lpstrFilter = L"CD cue sheets (*.cue)\0*.cue\0\0";
        dlg.Flags = OFN_FILEMUSTEXIST | OFN_NOCHANGEDIR;
        if (!GetOpenFileNameW(&dlg)) {
            if (playing)
                cd_action(4);
            return 0;
        }
    }
    cd_close();
    int ok = mount(path);
    cd_open();
    if (!ok)
        MessageBoxW(window, L"The cue sheet or one of its raw track files could not be opened.",
                    L"Saturn CD Player", MB_ICONERROR);
    return ok;
}
void gfx_pump(void)
{
    MSG m;
    while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    if (request_open && in_menu && window) {
        request_open = 0;
        choose_disc();
    }
}
void cpu_present(const u32 *p, unsigned w, unsigned h)
{
    if (!window)
        return;
    HDC dc = GetDC(window);
    BITMAPINFO info = {0};
    info.bmiHeader.biSize = sizeof info.bmiHeader;
    info.bmiHeader.biWidth = (LONG)w;
    info.bmiHeader.biHeight = -(LONG)h;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    if (w == SCENE_W * INTRO_HD_SCALE && h == SCENE_H * INTRO_HD_SCALE) {
        SetStretchBltMode(dc, HALFTONE);
        SetBrushOrgEx(dc, 0, 0, NULL);
    }
    StretchDIBits(dc, screen.left, screen.top, screen.right - screen.left, screen.bottom - screen.top, 0, 0,
                  (int)w, (int)h, p, &info, DIB_RGB_COLORS, SRCCOPY);
    ReleaseDC(window, dc);
}
u64 host_ticks(u32 hz)
{
    static LARGE_INTEGER freq, start;
    LARGE_INTEGER now;
    if (!freq.QuadPart) {
        QueryPerformanceFrequency(&freq);
        QueryPerformanceCounter(&start);
    }
    QueryPerformanceCounter(&now);
    u64 delta = (u64)(now.QuadPart - start.QuadPart);
    return (delta / (u64)freq.QuadPart) * hz + delta % (u64)freq.QuadPart * hz / (u64)freq.QuadPart;
}
void pace_sleep_us(u64 us)
{
    Sleep((DWORD)((us + 999) / 1000));
}
void port_log(const char *fmt, ...)
{
    char line[300];
    va_list args;
    va_start(args, fmt);
    vsnprintf(line, sizeof line, fmt, args);
    va_end(args);
    OutputDebugStringA(line);
}
void host_frontend_pad(HostPad *p)
{
    *p = (HostPad){0};
    if (!window || GetForegroundWindow() != window)
        return;
    static const int keys[] = {VK_UP,     VK_DOWN, VK_LEFT, VK_RIGHT, VK_RETURN,
                               VK_ESCAPE, VK_BACK, 'Z',     VK_SPACE, 'X', 'Y', 'L', 'R'};
    static const u32 bits[] = {HOST_PAD_UP, HOST_PAD_DOWN, HOST_PAD_LEFT, HOST_PAD_RIGHT, HOST_PAD_A,
                               HOST_PAD_B,  HOST_PAD_B,    HOST_PAD_Z,    HOST_PAD_START, HOST_PAD_X, HOST_PAD_Y, HOST_PAD_LB, HOST_PAD_RB};
    for (unsigned i = 0; i < sizeof keys / sizeof keys[0]; ++i)
        if (GetAsyncKeyState(keys[i]) & 0x8000)
            p->buttons |= bits[i];
    static u64 retry;
    if (host_ticks(1000) < retry)
        return;
    XINPUT_STATE st;
    if (XInputGetState(0, &st) != ERROR_SUCCESS) {
        retry = host_ticks(1000) + 1000;
        return;
    }
    WORD b = st.Gamepad.wButtons;
    static const WORD mask[] = {1,
                                2,
                                4,
                                8,
                                XINPUT_GAMEPAD_A,
                                XINPUT_GAMEPAD_B,
                                XINPUT_GAMEPAD_X,
                                XINPUT_GAMEPAD_Y,
                                XINPUT_GAMEPAD_START,
                                XINPUT_GAMEPAD_LEFT_SHOULDER,
                                XINPUT_GAMEPAD_RIGHT_SHOULDER};
    static const u32 pad[] = {HOST_PAD_UP,    HOST_PAD_DOWN, HOST_PAD_LEFT, HOST_PAD_RIGHT,
                              HOST_PAD_A,     HOST_PAD_B,    HOST_PAD_C,    HOST_PAD_Z,
                              HOST_PAD_START, HOST_PAD_LB,   HOST_PAD_RB};
    for (unsigned i = 0; i < sizeof mask / sizeof mask[0]; ++i)
        if (b & mask[i])
            p->buttons |= pad[i];
    if (st.Gamepad.bLeftTrigger > XINPUT_GAMEPAD_TRIGGER_THRESHOLD) p->buttons |= HOST_PAD_X;
    if (st.Gamepad.bRightTrigger > XINPUT_GAMEPAD_TRIGGER_THRESHOLD) p->buttons |= HOST_PAD_Y;
    p->x = (s8)(st.Gamepad.sThumbLX / 258);
    p->y = (s8)(-st.Gamepad.sThumbLY / 258);
}
int input_kbm_game_mouse(PgNativeMouse *out)
{
    *out = mouse;
    mouse.pressed = 0;
    mouse.wheel = 0;
    return in_menu;
}
int input_kbm_menu_is_open(void)
{
    return 0;
}
void pg_native_mouse_mode(int mode)
{
    in_menu = mode == PG_MOUSE_POINTER;
}
static void wide(const char *s, WCHAR *out, int cap)
{
    MultiByteToWideChar(CP_UTF8, 0, s, -1, out, cap);
}
int port_setting_get_str(const char *key, char *out, int cap)
{
    WCHAR k[64], v[80];
    wide(key, k, 64);
    GetPrivateProfileStringW(L"Settings", k, L"", v, 80, ini);
    return WideCharToMultiByte(CP_UTF8, 0, v, -1, out, cap, NULL, NULL) > 1;
}
void port_setting_set_str(const char *key, const char *v)
{
    WCHAR k[64], val[80];
    wide(key, k, 64);
    wide(v, val, 80);
    WritePrivateProfileStringW(L"Settings", k, val, ini);
}
int port_setting_get_int(const char *k, int def)
{
    char s[40];
    return port_setting_get_str(k, s, sizeof s) ? atoi(s) : def;
}
void port_setting_set_int(const char *k, int value)
{
    char s[32];
    snprintf(s, sizeof s, "%d", value);
    port_setting_set_str(k, s);
}
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE prev, PWSTR cmd, int show)
{
    (void)prev;
    (void)cmd;
    int argc;
    WCHAR **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    int intro = 1, logo_override = -1, menu_override = -1;
    WCHAR *disc = NULL;
    for (int i = 1; argv && i < argc; ++i) {
        if (!lstrcmpiW(argv[i], L"--skip-intro"))
            intro = 0;
        else if (!lstrcmpiW(argv[i], L"--hd-menu"))
            menu_override = 1;
        else if (!lstrcmpiW(argv[i], L"--original-menu"))
            menu_override = 0;
        else if (!lstrcmpiW(argv[i], L"--hd-logo"))
            logo_override = 1;
        else if (!lstrcmpiW(argv[i], L"--original-logo"))
            logo_override = 0;
        else if (!lstrcmpiW(argv[i], L"--disc") && i + 1 < argc)
            disc = argv[++i];
        else
            disc = argv[i];
    }
    if (!pal_available()) {
        MessageBoxW(NULL, L"Place the prepared SaturnPAL.dat beside the player, or use a build with embedded PAL assets.",
                    L"Saturn CD Player", MB_ICONERROR);
        LocalFree(argv);
        return 1;
    }
    if (SUCCEEDED(SHGetFolderPathW(NULL, CSIDL_LOCAL_APPDATA, NULL, SHGFP_TYPE_CURRENT, ini)) &&
        wcslen(ini) + 32 < MAX_PATH) {
        lstrcatW(ini, L"\\Saturn CD Player");
        CreateDirectoryW(ini, NULL);
        char dir[MAX_PATH*2];
        if (WideCharToMultiByte(CP_ACP,0,ini,-1,dir,sizeof dir,NULL,NULL)) sat_bup_save_dir(dir);
        lstrcatW(ini, L"\\settings.ini");
    }
    sat_intro_hd = logo_override >= 0 ? logo_override : !!port_setting_get_int("HighResolutionLogo",0);
    sat_menu_hd = menu_override >= 0 ? menu_override : !!port_setting_get_int("HighResolutionMenu",0);
    WNDCLASSW wc = {0};
    wc.lpfnWndProc = events;
    wc.hInstance = instance;
    wc.lpszClassName = L"SaturnCDPlayer";
    wc.hCursor = LoadCursorW(NULL, IDC_ARROW);
    wc.hbrBackground = (HBRUSH)GetStockObject(BLACK_BRUSH);
    RegisterClassW(&wc);
    window = CreateWindowW(wc.lpszClassName, L"Saturn CD Player", WS_OVERLAPPEDWINDOW, CW_USEDEFAULT,
                           CW_USEDEFAULT, 840, 665, NULL, NULL, instance, NULL);
    if (!window) {
        LocalFree(argv);
        return 1;
    }
    HMENU system_menu=GetSystemMenu(window,FALSE);
    AppendMenuW(system_menu, MF_SEPARATOR, 0, NULL);
    AppendMenuW(system_menu, MF_STRING | (sat_intro_hd ? MF_CHECKED : MF_UNCHECKED),
                MENU_HD_LOGO, L"High-resolution startup logo\tF2");
    AppendMenuW(system_menu, MF_STRING | (sat_menu_hd ? MF_CHECKED : MF_UNCHECKED),
                MENU_HD_PLAYER, L"High-resolution CD player\tF3");
    viewport();
    DragAcceptFiles(window, TRUE);
    ShowWindow(window, show);
    if (disc && !mount(disc))
        MessageBoxW(window, L"Could not open this CD cue sheet.", wc.lpszClassName, MB_ICONERROR);
    LocalFree(argv);
    sat_intro_sound = 1;
    if (intro)
        sat_frontend_intro(1);
    if (!sat_quitting)
        sat_frontend_menu(choose_disc);
    sat_disc_open(NULL);
    return 0;
}
