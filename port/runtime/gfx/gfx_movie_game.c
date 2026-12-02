/* A movie the game decodes itself (a format the Core media library has no decoder for yet; game.json "media" names
 * it with "decoder": "game"): the switch that takes its picture from the emulated renderer (port_movie_open,
 * port_movie_native) and the picture's colour conversion on the graphics card.
 * The decoded YUV422 bytes (per pair of texels U, Y0, V, Y1) go up as they are, one RGBA8 unsigned-integer texel a
 * pair, and a pixel shader (gfx_movie.hlsl ps_movie_yuv422) turns them into the RGBA picture gfx_movie.c lays over the
 * frame. The shader does pvr_twiddle.c yuv()'s sums in whole numbers, so the picture is the one pvr_yuv422_rgba makes,
 * bit for bit, at any window size (it is converted at the movie's own size, then laid as the CPU's picture was).
 * --movie-convert gpu (the default) | cpu (pvr_yuv422_rgba on the game's thread: the answer key) | plant (a proof's
 * planted fault: the picture's last column is not converted). It changes no game state, so it is not in recordings.
 * Nearest existing: gfx_movie.c - it holds the planes' picture and the CPU route and is at the 400-line cap. */
#include <string.h>
#include "gfx.h"
#include "pvr_int.h" /* pvr_full_vs */
#include "gfx_movie_yuv_ps.h" /* fxc: g_gfx_movie_yuv_ps */
#include "media/media.h"
#include "media/video.h"
#include "base.h"
#include "console.h"
#include "session.h"
#include "platform.h"

static ID3D11Texture2D *g_pairs, *g_out;
static ID3D11ShaderResourceView *g_pairs_srv, *g_out_srv;
static ID3D11RenderTargetView *g_out_rtv;
static ID3D11PixelShader *g_ps;
static u32 g_w, g_h;
static int g_pending, g_bad;
static int g_mode = -1;        /* --movie-convert: 0 cpu, 1 gpu, 2 plant */
static int g_native_want = -1; /* --movie-native: 0 off, 1 on (play runs; the default), 2 always */

int gfx_movie_yuv_mode(void)
{
    if (g_mode < 0) {
        const char *v = host_arg("--movie-convert");
        g_mode = !v ? 1 : !strcmp(v, "cpu") ? 0 : !strcmp(v, "plant") ? 2 : 1;
        port_log("movie: colour conversion %s\n", g_mode == 0 ? "on the game's thread (--movie-convert cpu)" :
                 g_mode == 2 ? "on the graphics card, PLANTED FAULT (--movie-convert plant)" : "on the graphics card");
    }
    return g_bad ? 0 : g_mode;
}

void gfx_movie_yuv_release(void)
{
    if (g_pairs_srv) ID3D11ShaderResourceView_Release(g_pairs_srv);
    if (g_out_srv) ID3D11ShaderResourceView_Release(g_out_srv);
    if (g_out_rtv) ID3D11RenderTargetView_Release(g_out_rtv);
    if (g_pairs) ID3D11Texture2D_Release(g_pairs);
    if (g_out) ID3D11Texture2D_Release(g_out);
    if (g_ps) ID3D11PixelShader_Release(g_ps);
    g_pairs_srv = g_out_srv = NULL;
    g_out_rtv = NULL;
    g_pairs = g_out = NULL;
    g_ps = NULL;
    g_w = g_h = 0;
    g_pending = 0;
}

static int make(u32 w, u32 h)
{
    ID3D11Device *dev = g_gfx.dev;
    D3D11_TEXTURE2D_DESC t;
    gfx_movie_yuv_release();
    memset(&t, 0, sizeof t);
    t.Width = w / 2u;
    t.Height = h;
    t.MipLevels = t.ArraySize = 1;
    t.Format = DXGI_FORMAT_R8G8B8A8_UINT; /* U, Y0, V, Y1: read whole, never filtered */
    t.SampleDesc.Count = 1;
    t.Usage = D3D11_USAGE_DEFAULT;
    t.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture2D(dev, &t, NULL, &g_pairs)) ||
        FAILED(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)g_pairs, NULL, &g_pairs_srv)))
        return 0;
    t.Width = w;
    t.Format = DXGI_FORMAT_R8G8B8A8_UNORM; /* the CPU route's picture format (gfx_movie.c make_rgba) */
    t.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
    if (FAILED(ID3D11Device_CreateTexture2D(dev, &t, NULL, &g_out)) ||
        FAILED(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)g_out, NULL, &g_out_srv)) ||
        FAILED(ID3D11Device_CreateRenderTargetView(dev, (ID3D11Resource *)g_out, NULL, &g_out_rtv)) ||
        FAILED(ID3D11Device_CreatePixelShader(dev, g_gfx_movie_yuv_ps, sizeof g_gfx_movie_yuv_ps, NULL, &g_ps)))
        return 0;
    g_w = w;
    g_h = h;
    return 1;
}

/* Holding gfx_lock: the picture's bytes into the pairs texture (copied now; the game may reuse its buffer). 0: not
 * taken (an odd width, or no textures: the caller converts on the CPU, now and from here on). */
int gfx_movie_yuv_upload(const u8 *pixels, u32 w, u32 h, u32 stride)
{
    if (!gfx_movie_yuv_mode() || (w & 1u)) return 0;
    if ((w != g_w || h != g_h) && !make(w, h)) {
        port_log("movie: no textures for the graphics card's colour conversion; converting on the game's thread\n");
        gfx_movie_yuv_release();
        g_bad = 1;
        return 0;
    }
    ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)g_pairs, 0, NULL, pixels, stride, 0);
    g_pending = 1;
    return 1;
}

/* Holding gfx_lock, before gfx_movie_lay sets its own state (it sets every piece this does): the RGBA picture, the
 * pairs last uploaded converted into it first. */
ID3D11ShaderResourceView *gfx_movie_yuv_picture(ID3D11VertexShader *vs)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    ID3D11ShaderResourceView *none = NULL;
    D3D11_VIEWPORT vp;
    if (!g_pending || !g_out_rtv) return g_out_srv;
    g_pending = 0;
    memset(&vp, 0, sizeof vp);
    vp.Width = (float)(g_mode == 2 ? g_w - 1u : g_w);
    vp.Height = (float)g_h;
    vp.MaxDepth = 1.0f;
    ID3D11DeviceContext_OMSetRenderTargets(cx, 1, &g_out_rtv, NULL);
    ID3D11DeviceContext_OMSetBlendState(cx, NULL, NULL, 0xffffffffu);
    ID3D11DeviceContext_OMSetDepthStencilState(cx, NULL, 0);
    ID3D11DeviceContext_RSSetState(cx, NULL);
    ID3D11DeviceContext_RSSetViewports(cx, 1, &vp);
    ID3D11DeviceContext_IASetInputLayout(cx, NULL);
    ID3D11DeviceContext_IASetPrimitiveTopology(cx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_VSSetShader(cx, vs, NULL, 0);
    ID3D11DeviceContext_PSSetShader(cx, g_ps, NULL, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 4, 1, &g_pairs_srv);
    ID3D11DeviceContext_Draw(cx, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 4, 1, &none);
    return g_out_srv;
}

/* --no-window on the command line: a play run that opens nothing (host_main.cpp), unlike --headless. */
static int no_window(void)
{
    int argc = 0;
    char *const *argv = host_args(&argc);
    for (int i = 1; i < argc; i++)
        if (!strcmp(argv[i], "--no-window")) return 1;
    return 0;
}

/* platform.h: whether this movie's picture is drawn natively; a game asks once as each movie starts. A play run
 * (real clock, not a replay, a window or --no-window) follows --movie-native (on unless off); a check run keeps the
 * emulated renderer unless --movie-native always. The choice goes in the recording (port_play_option), so a replay of
 * a play session draws as it was played. */
static const char *g_opening; /* port_movie_open's file while it asks */

int port_movie_native(void)
{
    int play_run, live;
    PortView v;
    if (g_native_want < 0) {
        const char *want = host_arg("--movie-native");
        g_native_want = !want ? 1 : !strcmp(want, "always") ? 2 : strcmp(want, "off") != 0;
    }
    console_view(&v);
    play_run = !host_fixed_clock() && !session_replaying() && (!v.headless || no_window());
    live = g_native_want == 2 || (g_native_want == 1 && play_run);
    live = port_play_option("movie-native", live) != 0;
    pg_video_game_begin(g_opening); /* a movie of the game's own player starts (video.h) */
    port_log("movie: picture by %s\n", live ? "the kit (native)" : "the emulated renderer");
    return live;
}

/* platform.h: port_movie_native for a movie the game names: its clip in game.json "media" (the Core media library's
 * table, base/media/media_clip.c) goes in the log, so a log says which movie each picture line belongs to. */
int port_movie_open(const char *file)
{
    const PgMediaClip *c = pg_media_find(file);
    if (c)
        port_log("media: clip %s (%s), decoded by %s\n", c->id, file ? file : "", c->decoder == PG_DECODER_GAME ?
                 "the game, its picture by the Core" : "the Core (but the game is decoding it: game.json \"decoder\")");
    else
        port_log("media: movie %s has no clip in game.json \"media\"\n", file ? file : "(unnamed)");
    g_opening = file;
    {
        int live = port_movie_native();
        g_opening = NULL;
        return live;
    }
}

/* platform.h: the game's own player has ended its movie, played out or skipped (base/media/video.h's event; a
 * port_movie_hide after it finds nothing open). Asked in every run, whoever draws the picture. */
void port_movie_end(int skipped) { pg_video_game_end(skipped ? PG_VIDEO_SKIPPED : PG_VIDEO_FINISHED); }

/* platform.h: a game's own movie skip check asks the Core's rule, any button (pg_video_skip_pressed) */
int port_movie_skip_pressed(void) { return pg_video_skip_pressed(pg_video_game_open()); }
