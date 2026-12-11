/* Offscreen device and readback for the Xbox 360 runtime renderer.
 * Nearest existing: targets/xbox_x86/port/tools/xbp_gpu_replay_host.c - hosts the original Xbox renderer. */
#define COBJMACROS
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
/* The shader table is the replay's own and writable: an XBR2 pack's converted shaders go in rows 2.. (xb_replay_shader). The runtime reads it
 * through xb.h's const declaration; this file defines it under another name for that declaration only */
#define xb_shader_table xb_shader_table_const_view
#include "xb.h"
#undef xb_shader_table
#include "console.h"
#include "frame_capture.h"
#include "present.h"
#include "scene_host.h"
#include "work_count.h"

GfxState g_gfx;
u8 *tc_base;
const unsigned xb_replay_no_guest_rows = 0;
int g_work_on;
u64 g_work_now[WC_N];
u32 xb_tex_gamma[XB_TEX_SLOTS], xb_tex_bias[XB_TEX_SLOTS];
u32 xb_slot_fetch[XB_TEX_SLOTS][4], xb_slot_fetch_w05[XB_TEX_SLOTS][3];

/* An XBR1 stream supplies clip positions and pixel c0 to the two fixture programs (rows 0 and 1). Rows 2.. are an XBR2 pack's shaders at
 * addresses XB_REPLAY_SHADER_BASE + n, ascending as xb_shader_find's search needs; a row the pack leaves has no text */
enum { REPLAY_ROWS = 2 + XB_REPLAY_SHADERS };
XbShader xb_shader_table[REPLAY_ROWS] = {
    {.addr = 1, .n_inputs = 1, .hlsl = "float4 main(float4 p : ATTR0) : SV_Position { return p; }"},
    {.addr = 2, .is_ps = 1, .hlsl = "cbuffer C : register(b1) { float4 c; }; float4 main() : SV_Target { return c; }"},
};
const unsigned xb_shader_count = REPLAY_ROWS;

void xb_replay_shader(unsigned n, int is_ps, unsigned n_inputs, const char *hlsl)
{
    if (n >= XB_REPLAY_SHADERS) xb_stop("shader", "more pack shaders than the replay's table holds", n);
    XbShader *row = &xb_shader_table[2 + n];
    row->is_ps = (u32)is_ps;
    row->n_inputs = n_inputs;
    row->hlsl = hlsl;
    row->why = NULL;
}

static void shader_rows_init(void)
{
    for (unsigned n = 0; n < XB_REPLAY_SHADERS; n++)
        if (!xb_shader_table[2 + n].addr) xb_shader_table[2 + n].addr = XB_REPLAY_SHADER_BASE + n, xb_shader_table[2 + n].why = "not in the pack";
}
const unsigned char xb_shader_dxbc[] = {0};

const PortConsole port_console = {
    .id = "xbox360", .name = "Xbox 360", .flags = PORT_CONSOLE_FCAP,
};

void port_log(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    vfprintf(stderr, fmt, args);
    va_end(args);
}

__declspec(noreturn) void xb_stop(const char *kind, const char *detail, u32 value)
{
    fprintf(stderr, "xb_gpu_replay: %s: %s (%08x)\n", kind, detail, value);
    exit(1);
}

void *xb_host_object(u64 key, unsigned size)
{
    static void *textures[XB_REPLAY_OBJECTS];
    if (!key || key > _countof(textures))
        xb_stop("host object", "unknown replay texture", (u32)key);
    if (!textures[key - 1]) textures[key - 1] = calloc(1, size);
    if (!textures[key - 1]) xb_stop("host object", "allocation failed", (u32)key);
    return textures[key - 1];
}

void xb_replay_device(unsigned w, unsigned h)
{
    shader_rows_init();
    const D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_11_1;
    const D3D11_TEXTURE2D_DESC desc = {.Width = w, .Height = h, .MipLevels = 1, .ArraySize = 1,
        .Format = DXGI_FORMAT_R8G8B8A8_UNORM, .SampleDesc = {1, 0}, .BindFlags = D3D11_BIND_RENDER_TARGET};
    HRESULT hr = D3D11CreateDevice(NULL, D3D_DRIVER_TYPE_WARP, NULL, 0, &level, 1, D3D11_SDK_VERSION,
                                   &g_gfx.dev, NULL, &g_gfx.ctx);
    if (FAILED(hr)) xb_stop("D3D11", "create WARP device", (u32)hr);
    hr = ID3D11Device_CreateTexture2D(g_gfx.dev, &desc, NULL, &g_gfx.frame);
    if (FAILED(hr)) xb_stop("D3D11", "create offscreen frame", (u32)hr);
    hr = ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)g_gfx.frame, NULL, &g_gfx.frame_rtv);
    if (FAILED(hr)) xb_stop("D3D11", "create offscreen frame view", (u32)hr);
    g_gfx.headless = g_gfx.warp = 1;
    g_gfx.out_w = g_gfx.frame_w = w;
    g_gfx.out_h = g_gfx.frame_h = h;
}

static int remove_output(const char *path)
{
    return port_delete_file(path) || GetLastError() == ERROR_FILE_NOT_FOUND;
}

static int full_dir(const char *name, char path[MAX_PATH])
{
    unsigned long n = port_full_path_name(name, MAX_PATH, path, NULL);
    if (!n || n >= MAX_PATH) return 0;
    while (n > 3 && (path[n - 1] == '/' || path[n - 1] == '\\')) path[--n] = '\0';
    return 1;
}

int xb_replay_output(const char *pack, const char *out, char dir[MAX_PATH])
{
    char input[MAX_PATH], path[600];
    if (!full_dir(pack, input) || !full_dir(out, dir) || !_stricmp(input, dir) || !scene_make_dir(dir)) return 0;
    snprintf(path, sizeof path, "%s/summary.json", dir);
    return remove_output(path);
}

int xb_replay_finish(const char *dir, u32 frame, unsigned passes, unsigned max_passes)
{
    char path[600], line[1024];
    unsigned records = fcap_next(), written = 0;
    for (unsigned i = passes; i < max_passes; i++) {
        snprintf(path, sizeof path, "%s/pass_%03u.png", dir, i);
        if (!remove_output(path)) return 0;
    }
    fcap_frame_end(frame);
    snprintf(path, sizeof path, "%s/frame.jsonl", dir);
    FILE *f = port_fopen(path, "rb");
    if (f) {
        while (fgets(line, sizeof line, f)) written += strchr(line, '\n') != NULL;
        if (ferror(f)) written = 0;
        fclose(f);
    }
    snprintf(path, sizeof path, "%s/summary.json", dir);
    if (written == records && port_file_attributes(path) != INVALID_FILE_ATTRIBUTES) return 1;
    remove_output(path);
    return 0;
}

/* The standalone renderer already has its device and cannot open a window or enter the guest. */
int gfx_init_window_later(void) { return g_gfx.dev != NULL; }
int gfx_window_pending(void) { return 0; }
int gfx_open_window(void) { return 0; }
int gfx_resize(unsigned w, unsigned h) { (void)w; (void)h; return 0; }
void present_show(void) {}
void gfx_pump(void) {}
u32 port_vblank_count(void) { return 0; }
unsigned xb_frame_number(void) { return xb_gpu_frame_count(); }
unsigned xb_mark_frame(void) { return ~0u; }
unsigned xb_flow_file_count(void) { return 0; }
void xb_flow_frame(void) {}
int xb_mem_readable(u32 address, u32 bytes) { (void)address; (void)bytes; return 0; }
/* A resolve's record asks its destination's guest format: the replay's keys (an XBR2 cube surface's id) have no guest header */
int xb_d3d_texture_format(u32 guest)
{
    if (guest && guest <= XB_REPLAY_OBJECTS) return -1;
    xb_stop("texture", "no guest texture header in replay", guest);
}
int console_capture_bmp(const char *path) { (void)path; return 0; }
