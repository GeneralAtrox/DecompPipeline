/* Device and platform callbacks for standalone GX replay.
 * Nearest existing: gc_main.c - starts the game, hardware scheduler and window alongside GX. */
#include <windows.h>
#include <shlobj.h>
#include <stdarg.h>
#include <stdlib.h>
#include "gc_gx_fcap.h"
#include "scene_host.h"
#include "gx_blit_vs.h"
#include "gx_blit_ps.h"
#ifdef GC_REPLAY_TESTS
#include "gx_uv_ps.h"
#endif

GfxState g_gfx;
int g_work_on;
u64 g_work_now[WC_N];
static u8 s_mem[GC_MEM1_SIZE];
u8 *gc_mem1 = s_mem;
const char gc_game_id[] = "";
const PortConsole port_console = {"gamecube", "GameCube", "GameCube", "GX replay", 640u, 480u, 60u,
                                  PORT_CONSOLE_FCAP, 0u, NULL};

u8 *gc_ram(u32 a, u32 n)
{
    u32 o = a >= 0xC0000000u ? a - 0xC0000000u : a >= 0x80000000u ? a - 0x80000000u : a;
    return o < GC_MEM1_SIZE && n <= GC_MEM1_SIZE - o ? s_mem + o : NULL;
}

void port_log(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    vfprintf(stderr, fmt, args);
    va_end(args);
}

const char *port_log_path(void) { return ""; }
void gfx_lock(void) {}
void gfx_unlock(void) {}
void gfx_resolve(void) {}
int gfx_window_pending(void) { return 0; }
int gfx_open_window(void) { return 0; }
void present_show(void) {}
void gc_tick_end(void) {}
void gc_trace_dump(void) {}
u32 gc_reg(u32 off, int size) { (void)off; (void)size; return 0; }
void gc_reg_set(u32 off, u32 v, int size) { (void)off; (void)v; (void)size; }
void gc_irq_raise_later(u32 cause) { (void)cause; }
void gc_irq_level(u32 cause, int on) { (void)cause; (void)on; }
int console_capture_bmp(const char *path) { (void)path; return 0; }

void gc_stop(const char *kind, const char *detail, u32 value)
{
    port_log("%s: %s (%u)\n", kind, detail, value);
    exit(1);
}

int scene_make_dir(const char *dir)
{
    char full[1024];
    DWORD n = GetFullPathNameA(dir, sizeof full, full, NULL), attr;
    int rc;
    if (!n || n >= sizeof full) return 0;
    rc = SHCreateDirectoryExA(NULL, full, NULL);
    attr = GetFileAttributesA(full);
    return rc == ERROR_SUCCESS || (attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY));
}

unsigned long port_full_path_name(const char *path, unsigned long cap, char *buf, char **file)
{
    return GetFullPathNameA(path, cap, buf, file);
}

int gfx_shaders(const char *hlsl, const char *name, ID3D11VertexShader **vs, ID3D11PixelShader **ps)
{
    const void *pixel = gx_blit_ps;
    size_t size = sizeof gx_blit_ps;
    (void)hlsl;
    (void)name;
#ifdef GC_REPLAY_TESTS
    if (gx_replay_plant == 4) pixel = gx_uv_ps, size = sizeof gx_uv_ps;
#endif
    return SUCCEEDED(ID3D11Device_CreateVertexShader(g_gfx.dev, gx_blit_vs, sizeof gx_blit_vs, NULL, vs)) &&
           SUCCEEDED(ID3D11Device_CreatePixelShader(g_gfx.dev, pixel, size, NULL, ps));
}

int gx_replay_device(int warp)
{
    static const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    D3D11_TEXTURE2D_DESC d = {0};
    g_gfx.headless = 1;
    g_gfx.warp = warp;
    if (FAILED(D3D11CreateDevice(NULL, warp ? D3D_DRIVER_TYPE_WARP : D3D_DRIVER_TYPE_HARDWARE, NULL, 0, levels, _countof(levels),
                                 D3D11_SDK_VERSION, &g_gfx.dev, NULL, &g_gfx.ctx))) return 0;
    d.Width = g_gfx.out_w = g_gfx.draw_w = g_gfx.frame_w = 640;
    d.Height = g_gfx.out_h = g_gfx.draw_h = g_gfx.frame_h = 480;
    d.MipLevels = d.ArraySize = d.SampleDesc.Count = 1;
    d.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    d.BindFlags = D3D11_BIND_RENDER_TARGET;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &g_gfx.frame)) ||
        FAILED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)g_gfx.frame, NULL, &g_gfx.frame_rtv))) return 0;
    g_gfx.draw = g_gfx.frame;
    g_gfx.draw_rtv = g_gfx.frame_rtv;
    g_gfx.wide_k = g_gfx.tall_k = 1.0f;
    return 1;
}

int gc_gpu_replay(int argc, char **argv);
int main(int argc, char **argv) { return gc_gpu_replay(argc, argv); }
