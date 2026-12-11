/* gpu_pack_v2 (XBR2) for xb_gpu_replay.exe: the Xbox 360 frame capture's own per-draw blobs (xb_gpu_fcap.h's XBDV draws and XBTG textures)
 * replayed through the port's renderer with their converted shaders, render-state words, textures and resolves.
 * Nearest existing: xb_gpu_replay.c's XBR1 - clip-space rectangles with two fixed shaders, no textures, render states or resolves.
 *
 * stream.bin, little endian: "XBR2", u32 frame, width, height and op count; u32 shader count, then per shader u32 is_ps, its inputs and
 * its text's bytes, then the converted HLSL (shader_convert.py) padded to 4; u32 surface count, then per surface (ids from 1) u32 kind
 * (0 colour target, 1 depth target, 2 texture, 3 cube), width, height and DXGI format. Ops, each a u32 kind, then:
 *   1 clear: flags, float rgba[4], float z, u32 stencil
 *   2 target: colour surface, depth surface (0 none), int exponent bias, guest colour format (-1 unknown)
 *   3 draw: n (draw_<n>.bin, XBDV: vertices, 256 vertex constants, viewport and game size, 256 pixel constants, 8 bool words), vertex
 *      shader, pixel shader (~0 none), primitive, the depth, colour mask, colour control and mode control words (~0 unknown), the packed
 *      blend word (~0 none), u32 count + (render state byte index, value) pairs, u32 count + (sampler, state byte index, value) triples,
 *      u32 count + (slot, gamma, sign bias) per texture, from tex_<n>_s<slot>.bin (XBTG: the fetch words and the host's level 0)
 *   4 resolve: kind (0 colour, 1 depth, 2 cube face), source, destination, int exponent bias, mode, face
 *   5 present: source (once, the last op)
 *   6 boxed resolve: as 4, then the source box (left, top, right, bottom) and the destination point (x, y) in host pixels, and the
 *     destination's guest format (int, -1 unknown) for the kit's picture of it; colour only
 * Each resolve's destination is written as pass_NNN.png in order, and the presented frame as final.png. The kit's own records (frame.jsonl)
 * come from xb_gpu_fcap.h as in a game's capture. */
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <dxgiformat.h>
#include "xb.h"
#include "frame_capture.h"

void xb_replay_device(unsigned w, unsigned h);
u8 *xb_replay_pixels(const XbHostTex *target, unsigned *w, unsigned *h);
int xb_replay_finish(const char *out, u32 frame, unsigned passes, unsigned max_passes);
void xb_replay_shader(unsigned n, int is_ps, unsigned n_inputs, const char *hlsl);

enum { SURFACES = 31, TEX_KEY = 32, TEX_KEYS = XB_REPLAY_OBJECTS - TEX_KEY, MAX_PASSES = 200 };
enum { S_COLOUR, S_DEPTH, S_TEXTURE, S_CUBE };
#define NO 0xffffffffu
typedef struct { FILE *f; const char *pack; unsigned w, h, shaders, nsurf, passes, tex_next; } Dv;
static XbHostTex *s_surf[SURFACES + 1];
static u32 s_kind[SURFACES + 1];

static int get(FILE *f, void *p, size_t n) { return fread(p, 1, n, f) == n; }

static int refuse(const char *why, u32 value)
{
    fprintf(stderr, "xb_gpu_replay: XBR2: %s (%u)\n", why, value);
    return 0;
}

static u32 *blob(const Dv *d, const char *name, size_t *size)
{
    char path[600];
    long n = -1;
    u32 *b = NULL;
    snprintf(path, sizeof path, "%s/%s", d->pack, name);
    FILE *f = port_fopen(path, "rb");
    if (!f) return NULL;
    if (!fseek(f, 0, SEEK_END)) n = ftell(f);
    if (n >= 48 && n <= (64L << 20) && !fseek(f, 0, SEEK_SET) && (b = malloc((size_t)n)) != NULL && !get(f, b, (size_t)n)) {
        free(b);
        b = NULL;
    }
    fclose(f);
    *size = n > 0 ? (size_t)n : 0;
    return b;
}

static int shaders(Dv *d)
{
    if (!get(d->f, &d->shaders, 4) || !d->shaders || d->shaders > XB_REPLAY_SHADERS) return refuse("shader count", d->shaders);
    for (unsigned i = 0; i < d->shaders; i++) {
        u32 w[3];
        if (!get(d->f, w, sizeof w) || w[0] > 1 || w[1] > 32 || !w[2] || w[2] > (1u << 20)) return refuse("shader header", i);
        size_t padded = (w[2] + 3u) & ~(size_t)3;
        char *text = calloc(1, padded + 1);   /* kept for the run: the shader table points at it */
        if (!text || !get(d->f, text, padded) || memchr(text, 0, w[2])) return refuse("shader text", i);
        xb_replay_shader(i, (int)w[0], w[1], text);
    }
    return 1;
}

static int surfaces(Dv *d)
{
    if (!get(d->f, &d->nsurf, 4) || !d->nsurf || d->nsurf > SURFACES) return refuse("surface count", d->nsurf);
    for (u32 id = 1; id <= d->nsurf; id++) {
        u32 s[4];
        if (!get(d->f, s, sizeof s) || s[0] > S_CUBE || !s[1] || !s[2] || s[1] > 4096 || s[2] > 4096) return refuse("surface", id);
        s_kind[id] = s[0];
        if (s[0] == S_CUBE) continue;   /* made by its first resolve (xb_gpu_resolve_cube), keyed by its id */
        s_surf[id] = xb_gpu_tex(id, s[1], s[2], (int)s[3], s[0] == S_DEPTH ? 0 : s[0] == S_TEXTURE ? 1 : 2, s[0] == S_DEPTH);
    }
    return 1;
}

static int surface(const Dv *d, u32 id, u32 kind)
{
    return id && id <= d->nsurf && s_kind[id] == kind && (kind == S_CUBE || s_surf[id]);
}

static int clear(Dv *d)
{
    u32 flags, stencil;
    float v[5];
    if (!get(d->f, &flags, 4) || !get(d->f, v, sizeof v) || !get(d->f, &stencil, 4) || flags & ~0x3f0u) return refuse("clear", flags);
    xb_gpu_clear(flags, v, v[4], stencil);
    return 1;
}

static int target(Dv *d)
{
    u32 t[4];
    if (!get(d->f, t, sizeof t) || !surface(d, t[0], S_COLOUR) || (t[1] && !surface(d, t[1], S_DEPTH))) return refuse("target", t[0]);
    xb_gpu_bind_target(0, s_surf[t[0]]);
    xb_gpu_bind_depth(t[1] ? s_surf[t[1]] : NULL);
    xb_gpu_target_bias(0, (int)t[2]);
    xb_gpu_target_format(0, (int)t[3]);
    return 1;
}

/* An XBTG texture into a fetch slot: the host's level 0 as captured, and the fetch words the kit's sampling reads */
static int texture(Dv *d, u32 n, u32 slot, u32 gamma, u32 bias)
{
    char name[48];
    size_t size;
    snprintf(name, sizeof name, "tex_%u_s%u.bin", n, slot);
    u32 *b = blob(d, name, &size);
    if (!b || b[0] != 0x47544258u) return free(b), refuse("XBTG blob", slot);
    u32 gsz = b[7], tw = b[8], th = b[9], half = b[10];
    size_t texel = half ? 8 : 4;
    if (!tw || !th || tw > 4096 || th > 4096 || half > 1 || gsz % 4 || size != 48 + (size_t)gsz + (size_t)tw * th * texel)
        return free(b), refuse("XBTG size", slot);
    /* tex_read gives RGBA8, RGBA16F (half) or one 32-bit float channel (word 11 R32_FLOAT) */
    int fmt = half ? DXGI_FORMAT_R16G16B16A16_FLOAT : b[11] == DXGI_FORMAT_R32_FLOAT ? DXGI_FORMAT_R32_FLOAT : DXGI_FORMAT_R8G8B8A8_UNORM;
    XbHostTex *t = xb_gpu_tex(TEX_KEY + d->tex_next++ % TEX_KEYS, tw, th, fmt, 0, 0);
    if (xb_gpu_tex_w(t) != tw || xb_gpu_tex_h(t) != th) return free(b), refuse("the host scaled an XBTG texture", slot);
    xb_gpu_upload(t, (const u8 *)(b + 12) + gsz, tw * (unsigned)texel);
    xb_slot_fetch[slot][0] = b[2], xb_slot_fetch[slot][1] = b[3], xb_slot_fetch[slot][2] = b[4], xb_slot_fetch[slot][3] = b[6];
    xb_slot_fetch_w05[slot][0] = b[1], xb_slot_fetch_w05[slot][1] = b[5], xb_slot_fetch_w05[slot][2] = 0;
    xb_tex_gamma[slot] = gamma, xb_tex_bias[slot] = bias;
    xb_gpu_bind_texture(slot, t, 0);
    free(b);
    return 1;
}

static int states(Dv *d, u32 n, u32 slots[16], unsigned *nslots)
{
    u32 count, p[3];
    TcArgs st;
    u64 ignored;
    if (!get(d->f, &count, 4) || count > XB_RS_COUNT) return refuse("render state count", count);
    for (u32 i = 0; i < count; i++) {
        if (!get(d->f, p, 8) || p[0] % 4 || p[0] / 4 >= XB_RS_COUNT) return refuse("render state", p[0]);
        memset(&st, 0, sizeof st);
        st.r[1] = p[1];
        xb_state_call(XB_XACT_BASE + (XB_CLASS_RS << 10) + p[0], &st, &ignored);
    }
    if (!get(d->f, &count, 4) || count > XB_SAMPLERS * XB_SS_COUNT) return refuse("sampler state count", count);
    for (u32 i = 0; i < count; i++) {
        if (!get(d->f, p, 12) || p[0] >= XB_SAMPLERS || p[1] % 4 || p[1] / 4 >= XB_SS_COUNT) return refuse("sampler state", p[1]);
        xb_ss_set(p[0], p[1] / 4, p[2]);
    }
    if (!get(d->f, &count, 4) || count > 16) return refuse("texture count", count);
    for (u32 i = 0; i < count; i++) {
        if (!get(d->f, p, 12) || p[0] >= 16 || !texture(d, n, p[0], p[1], p[2])) return refuse("texture", i);
        slots[(*nslots)++] = p[0];
    }
    return 1;
}

static int draw(Dv *d)
{
    u32 a[9], slots[16];
    unsigned nslots = 0;
    char name[48];
    size_t size;
    if (!get(d->f, a, sizeof a) || a[1] >= d->shaders || (a[2] != NO && a[2] >= d->shaders) || !a[3] || a[3] > 13) return refuse("draw", a[0]);
    snprintf(name, sizeof name, "draw_%u.bin", a[0]);
    u32 *b = blob(d, name, &size);
    if (!b || b[0] != 0x56444258u || !b[1] || !b[2] || b[2] > 32 || b[1] > (1u << 20)) return free(b), refuse("XBDV blob", a[0]);
    size_t verts = (size_t)b[1] * b[2] * 4;   /* floats */
    const float *vdata = (const float *)(b + 3), *vc = vdata + verts, *vp = vc + 1024, *pc = vp + 8;
    if (size != 12 + verts * 4 + 4096 + 32 + 4096 + 32 || !(vp[6] >= (float)d->w && vp[6] <= 8192 && vp[7] >= (float)d->h && vp[7] <= 8192))
        return free(b), refuse("XBDV size", a[0]);
    xb_gpu_viewport(vp[0], vp[1], vp[2], vp[3], vp[4], vp[5]);
    xb_gpu_set_constants(0, 0, 256, vc);
    xb_gpu_set_constants(1, 0, 256, pc);
    xb_gpu_bool_constants((const u32 *)(pc + 1024));
    if (a[4] != NO) xb_gpu_depth_word(a[4]);
    if (a[5] != NO) xb_gpu_dev_words(a[5], a[6], a[7]);
    if (a[8] != NO) xb_blend_packed(a[8]);
    if (!states(d, a[0], slots, &nslots)) return free(b), 0;
    xb_gpu_bind_shaders(XB_REPLAY_SHADER_BASE + a[1], a[2] == NO ? 0 : XB_REPLAY_SHADER_BASE + a[2]);
    xb_gpu_game_size((unsigned)vp[6], (unsigned)vp[7]);   /* the game's size for the draw only: its pixels (render state 304 off) onto the */
    xb_gpu_draw(a[3], b[1], b[2], vdata);                 /* pack-sized target; surfaces and textures keep being made at the pack's size */
    xb_gpu_game_size(d->w, d->h);
    for (unsigned i = 0; i < nslots; i++) {
        xb_gpu_bind_texture(slots[i], NULL, 0);
        memset(xb_slot_fetch[slots[i]], 0, sizeof xb_slot_fetch[0]), memset(xb_slot_fetch_w05[slots[i]], 0, sizeof xb_slot_fetch_w05[0]);
        xb_tex_gamma[slots[i]] = xb_tex_bias[slots[i]] = 0;
    }
    free(b);
    return 1;
}

static int picture(const char *name, const XbHostTex *t, int final)
{
    unsigned w, h;
    u8 *pixels = xb_replay_pixels(t, &w, &h);
    int ok = pixels && (final ? fcap_final_rgba(w, h, pixels, w * 4) : fcap_png(name, w, h, pixels, w * 4));
    free(pixels);
    return ok;
}

static int resolve(Dv *d, int boxed)
{
    u32 r[6], b[7];
    char name[24];
    const XbHostTex *out;
    if (!get(d->f, r, sizeof r) || r[0] > 2 || r[4] > 7 || r[5] > 5 || d->passes >= MAX_PASSES) return refuse("resolve", r[0]);
    if (boxed && (r[0] || !get(d->f, b, sizeof b))) return refuse("boxed resolve", r[0]);
    if (r[0] == 0) {
        if (!surface(d, r[1], S_COLOUR) || !(surface(d, r[2], S_TEXTURE) || surface(d, r[2], S_COLOUR))) return refuse("colour resolve", r[2]);
        if (boxed) xb_gpu_resolve_box(s_surf[r[1]], s_surf[r[2]], (int)r[3], (XbResolveMode)r[4], b, b[4], b[5], (int)b[6]);
        else xb_gpu_resolve(s_surf[r[1]], s_surf[r[2]], (int)r[3], 0, (XbResolveMode)r[4]);
        out = s_surf[r[2]];
    } else if (r[0] == 1) {
        XbHostTex *z = xb_gpu_depth_scene();
        if (!surface(d, r[1], S_DEPTH) || !surface(d, r[2], S_TEXTURE) || !z) return refuse("depth resolve", r[2]);
        xb_gpu_resolve_depth(z, s_surf[r[2]], 0, 0);
        out = s_surf[r[2]];
    } else {
        if (!surface(d, r[1], S_COLOUR) || !surface(d, r[2], S_CUBE) ||
            !xb_gpu_resolve_cube(s_surf[r[1]], s_surf[r[1]], (int)r[3], r[2], (XbResolveMode)r[4], r[5], 0, 1, 0, 0) ||
            !(out = xb_gpu_resolved_face(r[2], r[5], 0)))
            return refuse("cube resolve", r[2]);
    }
    snprintf(name, sizeof name, "pass_%03u", d->passes++);
    return picture(name, out, 0);
}

int xb_replay_dv(FILE *f, const char *pack, const char *out, u32 frame, unsigned w, unsigned h, unsigned ops)
{
    Dv d = {f, pack, w, h, 0, 0, 0, 0};
    int presented = 0;
    xb_replay_device(w, h);
    if (!shaders(&d) || !surfaces(&d)) return 0;
    fcap_arm(out);
    if (!g_fcap_on) return 0;
    for (unsigned i = 0; i < ops; i++) {
        u32 op, src;
        int ok = get(f, &op, 4) && !presented;
        if (ok && op == 1) ok = clear(&d);
        else if (ok && op == 2) ok = target(&d);
        else if (ok && op == 3) ok = draw(&d);
        else if (ok && (op == 4 || op == 6)) ok = resolve(&d, op == 6);
        else if (ok && op == 5) {
            ok = get(f, &src, 4) && (surface(&d, src, S_TEXTURE) || surface(&d, src, S_COLOUR));
            if (ok) xb_gpu_present(s_surf[src]), ok = presented = picture("final", NULL, 1);
        } else ok = 0;
        if (!ok) return refuse("op refused", i);
    }
    if (fgetc(f) != EOF || ferror(f) || !presented) return refuse("trailing bytes or no present", ops);
    return xb_replay_finish(out, frame, d.passes, MAX_PASSES);
}
