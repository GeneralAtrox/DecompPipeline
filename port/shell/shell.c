/* The empty game window (tools/AutoOnboard/onboard_window.py, the Onboard step's last stage): the port base in the
 * game-owned renderer mode (base/native_game.h, port/native) with no game in it. A game's Start Game.bat starts it until
 * the game's own build exists (step 3, Boot to main menu, makes that). It proves the window, the title bar menu, the
 * settings, the game log in the data folder and the launcher's path before any of the game is translated. Nothing of a
 * console runs: no disc is read and nothing is emulated. The picture is black; the title says "(no game yet)" and a
 * notice over the picture says what comes next.
 *   --shell-game NAME      the game's name (the window title)
 *   --shell-console NAME   the console's name (the Copy agent prompt)
 * Every other argument the bat passes (--disc, the proven flags) is skipped, as console_native.c skips any unknown one.
 * Built once per kit version with port/tools/build_native.py --x86 and copied into each game's port/build/shell. */
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "native_game.h"
#pragma warning(push)
#pragma warning(disable : 4201)
#include <d3d11.h>
#pragma warning(pop)
#include "game_log.h"
#include "port_config.h"

char pg_shell_game[160] = "Phangrade (no game yet)";
char pg_shell_console[48] = "Phangrade";

void host_notice(const char *utf8); /* host_notice.cpp: one line over the game's window for a few seconds */

#define SHELL_NOTICE "No game is made yet. This window comes from Onboard; step 3 in the Game Monitor builds the game."
#define SHELL_NOTICE_FIRST 60u   /* ticks: once the window is up */
#define SHELL_NOTICE_EVERY 1800u /* ticks: again every 30 s while the window is in front */

static ID3D11DeviceContext *g_ctx;

static void tick(void)
{
    HostPad pads[HOST_PADS];
    u32 t;
    pg_native_tick_begin();
    host_pads_read(pads);
    t = pg_native_ticks();
    if (t == SHELL_NOTICE_FIRST || (t > SHELL_NOTICE_FIRST && (t - SHELL_NOTICE_FIRST) % SHELL_NOTICE_EVERY == 0u))
        host_notice(SHELL_NOTICE);
    pg_native_tick_end();
}

static int shell_main(void)
{
    static const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    static const float black[4] = {0.0f, 0.0f, 0.0f, 1.0f};
    ID3D11Device *dev = NULL;
    u64 t0, done = 0;
    HRESULT hr = D3D11CreateDevice(NULL, pg_native_warp() ? D3D_DRIVER_TYPE_WARP : D3D_DRIVER_TYPE_HARDWARE, NULL, 0, levels,
                                   2, D3D11_SDK_VERSION, &dev, NULL, &g_ctx);
    if (FAILED(hr)) {
        port_log("shell: no Direct3D 11 device (%08lx)\n", (unsigned long)hr);
        return 1;
    }
    if (!pg_native_attach(dev)) return 1;
    game_log_line("shell: %s, the empty Phangrade window: no game is made yet (step 3 builds it)", pg_shell_game);
    port_log("shell: %s on %s: black picture, no console, no disc read\n", pg_shell_game, pg_shell_console);
    t0 = pg_native_now_us();
    for (;;) {
        PgNativeFrame f;
        u64 due = (pg_native_now_us() - t0) * port_console.tick_hz / 1000000u;
        for (int n = 0; done < due && n < 6; n++, done++) tick();
        done = due; /* further behind than 6 ticks: the time is dropped */
        if (!pg_native_frame(&f)) return 1;
        ID3D11DeviceContext_ClearRenderTargetView(g_ctx, f.rtv, black);
        pg_native_present();
    }
}

static int shell_option(const char *arg, const char *value)
{
    if (value && !strcmp(arg, "--shell-game"))
        return _snprintf_s(pg_shell_game, sizeof pg_shell_game, _TRUNCATE, "%s (no game yet)", value), 2;
    if (value && !strcmp(arg, "--shell-console"))
        return _snprintf_s(pg_shell_console, sizeof pg_shell_console, _TRUNCATE, "%s", value), 2;
    return 0;
}

static void shell_end(const char *why, int code)
{
    port_log("shell: end (%s, %d) after %u ticks\n", why, code, pg_native_ticks());
}

const PgNativeGame pg_native_game = {shell_option, shell_main, shell_end, NULL, 0u, NULL, NULL};
