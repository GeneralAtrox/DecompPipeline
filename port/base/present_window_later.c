/* The device first, the window later, on the thread that shows the frames.
 *
 * A window belongs to the thread that made it, and only that thread takes its messages. gfx_init makes the window and
 * the device together on the thread that first needs the device. An Xbox 360 game makes its device on its main thread
 * and may then show every frame from a render thread of its own: Full Auto's main thread clears and makes its targets
 * (82190678), starts the render thread (82190130), then spins on the render thread's job counter (82190328) and never
 * waits in the kernel again. With the window on the main thread nothing took its messages any more, and the render
 * thread's first title change in gfx_pump (SetWindowText, a SendMessage to the window's thread) waited forever: one
 * frame shown, then a frozen window while sound went on (Start Game.bat, 2026-12-09). Headless runs never made a window,
 * so the fixed-clock checks passed.
 *
 * gfx_init_window_later makes the device and the frame target now, at the output the window will most likely have (the
 * primary display's mode, which a full screen window has and a fit window comes close to), and gfx_open_window makes
 * the window and its swap chain on the thread that calls it: the console calls it when it shows its first frame. A
 * headless run is gfx_init's, unchanged. The window shows ~1 frame's start-up later than with gfx_init (no start-up
 * picture before the device's first frame), the price of a window whose messages are taken. */
#include <string.h>
#include "present.h"
#include "console.h"
#include "host.h"

static int g_later; /* the device is made, the window not yet */

int gfx_window_pending(void) { return g_later; }

/* the factory the device's adapter came from: a swap chain must be made from it */
static IDXGIFactory2 *device_factory(void)
{
    IDXGIDevice *xd = NULL;
    IDXGIAdapter *adapter = NULL;
    IDXGIFactory2 *factory = NULL;
    if (SUCCEEDED(ID3D11Device_QueryInterface(g_gfx.dev, &IID_IDXGIDevice, (void **)&xd)) &&
        SUCCEEDED(IDXGIDevice_GetAdapter(xd, &adapter)))
        IDXGIAdapter_GetParent(adapter, &IID_IDXGIFactory2, (void **)&factory);
    if (adapter) IDXGIAdapter_Release(adapter);
    if (xd) IDXGIDevice_Release(xd);
    return factory;
}

int gfx_init_window_later(void)
{
    IDXGIFactory2 *factory = NULL;
    DEVMODEW dm;
    int ok;
    if (g_gfx.headless) return gfx_init();
    memset(&dm, 0, sizeof dm);
    dm.dmSize = sizeof dm;
    if (EnumDisplaySettingsW(NULL, ENUM_CURRENT_SETTINGS, &dm) && dm.dmPelsWidth >= 64 && dm.dmPelsHeight >= 48)
        g_gfx.out_w = dm.dmPelsWidth, g_gfx.out_h = dm.dmPelsHeight;
    else
        g_gfx.out_w = port_console.native_w, g_gfx.out_h = port_console.native_h;
    if (FAILED(CreateDXGIFactory2(0, &IID_IDXGIFactory2, (void **)&factory))) {
        port_log("gfx: CreateDXGIFactory2 failed\n");
        return 0;
    }
    ok = gfx_make_device(factory) && gfx_resize(g_gfx.out_w, g_gfx.out_h);
    IDXGIFactory2_Release(factory);
    g_later = ok;
    if (ok)
        port_log("gfx: device made for a %ux%u output (the display); the window opens on the thread that shows the first frame\n",
                 g_gfx.out_w, g_gfx.out_h);
    return ok;
}

int gfx_open_window(void)
{
    IDXGIFactory2 *factory;
    int ok;
    if (!g_later) return 1;
    g_later = 0;
    if (!host_window_open(port_console.game, &g_gfx.out_w, &g_gfx.out_h, &g_gfx.fullscreen)) return 0;
    gfx_window_made();
    factory = device_factory();
    if (!factory) {
        port_log("gfx: the device gives no DXGI factory for a swap chain\n");
        return 0;
    }
    ok = gfx_make_swap_chain(factory) && gfx_resize(g_gfx.out_w, g_gfx.out_h);
    IDXGIFactory2_Release(factory);
    if (ok) gfx_startup_present();
    if (ok)
        port_log("gfx: window opened on host thread %lu: output %ux%u, frame %ux%u%s\n", GetCurrentThreadId(), g_gfx.out_w,
                 g_gfx.out_h, g_gfx.frame_w, g_gfx.frame_h, g_gfx.tearing ? ", tearing allowed" : "");
    return ok;
}
