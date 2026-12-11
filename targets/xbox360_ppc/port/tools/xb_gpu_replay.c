/* Standalone Xbox 360 GpuOracle replay using the port's renderer on D3D11 WARP: gpu_pack_v1 (XBR1, below) or gpu_pack_v2 (XBR2: the frame
 * capture's own XBDV draw and XBTG texture blobs with converted shaders and render-state words, xb_gpu_replay_dv.c).
 * Nearest existing: port/pvr/pvr_gpu_replay.c - replays a Dreamcast TA stream, not Xbox draw inputs.
 *
 * The XBR1 stream (stream.bin, no external blobs) is little endian: "XBR1", then u32 frame,
 * width, height and pass count. Each pass is RGBA float4 clear color and u32 draw count.
 * Each draw is u32 vertex count, RGBA float4 pixel c0 and that many float4 clip positions
 * (triangle list, already in the clip volume). The stream supports up to 200 passes, 65,535
 * draws, 65,535 vertices per draw and a 4096 x 4096 RGBA8 target, with fixed untextured shaders.
 * Each pass resolves that target, and
 * the last resolve is presented. --max-draw M snapshots after the first M draws, with
 * M=0 capturing the first clear. Metadata-only port captures cannot supply these inputs.
 */
#include <ctype.h>
#include <errno.h>
#include <locale.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <dxgiformat.h>
#include "xb.h"
#include "frame_capture.h"

void xb_replay_device(unsigned w, unsigned h);
u8 *xb_replay_pixels(const XbHostTex *target, unsigned *w, unsigned *h);
int xb_replay_output(const char *pack, const char *out, char dir[MAX_PATH]);
int xb_replay_finish(const char *out, u32 frame, unsigned passes, unsigned max_passes);
int xb_replay_dv(FILE *f, const char *pack, const char *out, u32 frame, unsigned w, unsigned h, unsigned ops);

typedef struct { char magic[4]; u32 frame, width, height, passes; } ReplayHeader;
typedef struct { float clear[4]; u32 draws; } ReplayPass;
typedef struct { u32 verts; float color[4]; } ReplayDraw;
_Static_assert(sizeof(ReplayHeader) == 20 && sizeof(ReplayPass) == 20 && sizeof(ReplayDraw) == 20,
               "XBR1 stream layout");
enum { MAX_PASSES = 200, MAX_VERTS = 65535, MAX_DRAWS = 65535 };

static int read_bytes(FILE *f, void *data, size_t size)
{
    return fread(data, 1, size, f) == size;
}

static const char *member(const char *json, const char *key)
{
    size_t len = strlen(key);
    unsigned depth = 0;
    for (const char *p = json; *p; p++) {
        if (*p == '{' || *p == '[') depth++;
        else if (*p == '}' || *p == ']') depth--;
        else if (*p == '"') {
            const char *start = ++p;
            for (; *p && *p != '"'; p++) if (*p == '\\' && p[1]) p++;
            if (!*p) break;
            if (depth != 1 || (size_t)(p - start) != len || memcmp(start, key, len)) continue;
            const char *value = p + 1;
            while (isspace((unsigned char)*value)) value++;
            if (*value++ != ':') continue;
            while (isspace((unsigned char)*value)) value++;
            return value;
        }
    }
    return "";
}

static int manifest_is(const char *json, const char *key, const char *literal)
{
    const char *value = member(json, key);
    size_t n = strlen(literal);
    if (strncmp(value, literal, n)) return 0;
    value += n;
    while (isspace((unsigned char)*value)) value++;
    return *value == ',' || *value == '}';
}

static int manifest_has_u32(const char *json, const char *key, u32 value)
{
    char number[16];
    snprintf(number, sizeof number, "%u", value);
    return manifest_is(json, key, number);
}

static int load_manifest(const char *dir, const ReplayHeader *h, int v2)
{
    char path[600], json[16384];
    snprintf(path, sizeof path, "%s/manifest.json", dir);
    FILE *f = port_fopen(path, "rb");
    if (!f) return 0;
    size_t n = fread(json, 1, sizeof json - 1, f);
    int ok = fgetc(f) == EOF && !ferror(f);
    fclose(f);
    json[n] = 0;
    const char *blobs = member(json, "blobs");
    if (*blobs++ != '[') return 0;
    while (isspace((unsigned char)*blobs)) blobs++;
    return ok && (v2 || *blobs == ']') && manifest_is(json, "format", v2 ? "\"gpu_pack_v2\"" : "\"gpu_pack_v1\"") &&
           manifest_is(json, "console", "\"xbox360\"") && manifest_is(json, "stream", "\"stream.bin\"") &&
           manifest_has_u32(json, "frame", h->frame) && manifest_has_u32(json, "width", h->width) &&
           manifest_has_u32(json, "height", h->height);
}

static int rgba_valid(const float rgba[4])
{
    for (unsigned c = 0; c < 4; c++) if (!(rgba[c] >= 0.0f && rgba[c] <= 1.0f)) return 0;
    return 1;
}

static int draw(FILE *f, const ReplayHeader *h, unsigned pass, int submit)
{
    static float vertices[MAX_VERTS][4];
    ReplayDraw d;
    if (!read_bytes(f, &d, sizeof d) || !d.verts || d.verts > MAX_VERTS || d.verts % 3 || !rgba_valid(d.color) ||
        !read_bytes(f, vertices, d.verts * sizeof vertices[0])) return 0;
    double box[4] = {h->width, h->height, 0, 0};
    for (unsigned i = 0; i < d.verts; i++) {
        const float *p = vertices[i];
        double w = p[3];
        if (!(isfinite(w) && w >= 0x1p-14 && p[0] >= -w && p[0] <= w && p[1] >= -w && p[1] <= w &&
              p[2] >= 0 && p[2] <= w)) return 0;
        double x = (1.0 + p[0] / w) * h->width * 0.5;
        double y = (1.0 - p[1] / w) * h->height * 0.5;
        box[0] = fmin(box[0], x); box[1] = fmin(box[1], y);
        box[2] = fmax(box[2], x); box[3] = fmax(box[3], y);
    }
    if (!submit) return 1;
    g_fcap_on = 0;
    xb_gpu_set_constants(1, 0, 1, d.color);
    xb_gpu_draw(4, d.verts, 1, vertices[0]);
    g_fcap_on = 1;
    fcap_rec("\"k\":\"draw\",\"pass_id\":%u,\"prim\":4,\"vtx_count\":%u,\"target\":{\"id\":1,\"w\":%u,\"h\":%u,\"fmt\":\"RGBA8\"},"
             "\"viewport\":[0,0,%u,%u,0,1],\"scissor\":[0,0,%u,%u],\"blend\":{\"enable\":false,\"src_rgb\":\"ONE\",\"dst_rgb\":\"ZERO\","
             "\"op_rgb\":\"ADD\",\"src_a\":\"ONE\",\"dst_a\":\"ZERO\",\"op_a\":\"ADD\",\"logic_op\":\"copy\",\"write_mask\":15},"
             "\"depth\":{\"enable\":false,\"write\":false,\"func\":\"always\",\"bias\":0},\"alpha_test\":{\"enable\":false,\"func\":\"always\",\"ref\":0},"
             "\"cull\":\"none\",\"prog_hash\":\"0000000100000002\",\"textures\":[],\"bbox_px\":[%.17g,%.17g,%.17g,%.17g],\"nan_inf\":0",
             pass, d.verts, h->width, h->height, h->width, h->height, h->width, h->height, box[0], box[1], box[2], box[3]);
    return 1;
}

static int resolve(XbHostTex *target, XbHostTex *front, unsigned pass)
{
    unsigned w, h, low = 255, high = 0;
    u64 sum = 0, zero = 0;
    char name[24];
    g_fcap_on = 0;
    xb_gpu_resolve(target, front, 0, 2, XB_RESOLVE_DEFAULT);
    g_fcap_on = 1;
    u8 *pixels = xb_replay_pixels(front, &w, &h);
    if (!pixels) return 0;
    size_t count = (size_t)w * h;
    for (size_t i = 0; i < count; i++)
        for (unsigned c = 0; c < 3; c++) {
            unsigned v = pixels[4 * i + c];
            if (v < low) low = v;
            if (v > high) high = v;
            sum += v;
            zero += v == 0;
        }
    snprintf(name, sizeof name, "pass_%03u", pass);
    int ok = fcap_png(name, w, h, pixels, w * 4);
    free(pixels);
    fcap_rec("\"k\":\"copy\",\"pass_id\":%u,\"kind\":\"color\",\"dst_png\":\"%s.png\",\"fmt\":\"RGBA8\",\"src\":1,\"dst\":2,"
             "\"stats\":{\"min\":%.17g,\"max\":%.17g,\"mean\":%.17g,\"pct_zero\":%.17g,\"pct_over_1\":0,\"nan_inf\":0}",
             pass, name, low / 255.0, high / 255.0, (double)sum / (255.0 * 3 * count), 100.0 * zero / (3 * count));
    return ok;
}

static int replay(FILE *f, const ReplayHeader *h, const char *out, u32 max_draw)
{
    unsigned drawn = 0, total = 0, passes = 0, w, height;
    xb_replay_device(h->width, h->height);
    XbHostTex *target = xb_gpu_tex(1, h->width, h->height, DXGI_FORMAT_R8G8B8A8_UNORM, 2, 0);
    XbHostTex *front = xb_gpu_tex(2, h->width, h->height, DXGI_FORMAT_R8G8B8A8_UNORM, 1, 0);
    TcArgs state = {0};
    u64 ignored;
    state.r[1] = 15;
    xb_state_call(XB_XACT_BASE + (XB_CLASS_RS << 10) + 212, &state, &ignored);
    xb_gpu_bind_target(0, target);
    xb_gpu_bind_shaders(1, 2);
    xb_gpu_viewport(0, 0, (float)h->width, (float)h->height, 0, 1);
    fcap_arm(out);
    if (!g_fcap_on) return 0;
    for (unsigned pass = 0; pass < h->passes; pass++) {
        ReplayPass p;
        if (!read_bytes(f, &p, sizeof p) || !rgba_valid(p.clear) || p.draws > MAX_DRAWS - total) return 0;
        total += p.draws;
        int active = !pass || drawn < max_draw;
        if (active) {
            g_fcap_on = 0;
            xb_gpu_clear(0x10, p.clear, 1, 0);
            g_fcap_on = 1;
            fcap_rec("\"k\":\"clear\",\"pass_id\":%u,\"target\":1,\"rgba\":[%.9g,%.9g,%.9g,%.9g],\"z\":1,\"flags\":\"10\"",
                     pass, p.clear[0], p.clear[1], p.clear[2], p.clear[3]);
        }
        for (unsigned i = 0; i < p.draws; i++) {
            int submit = drawn < max_draw;
            if (!draw(f, h, pass, submit)) return 0;
            drawn += (unsigned)submit;
        }
        if (active && !resolve(target, front, passes++)) return 0;
    }
    if (fgetc(f) != EOF || ferror(f)) return 0;
    g_fcap_on = 0;
    xb_gpu_present(front);
    g_fcap_on = 1;
    fcap_rec("\"k\":\"present\",\"pass_id\":%u,\"src\":2", passes - 1);
    u8 *pixels = xb_replay_pixels(NULL, &w, &height);
    int ok = pixels && fcap_final_rgba(w, height, pixels, w * 4) && fcap_next() == drawn + 2 * passes + 1;
    free(pixels);
    return ok && xb_replay_finish(out, h->frame, passes, MAX_PASSES);
}

int main(void)
{
    int argc;
    char **argv = port_utf8_argv(&argc), *pack = NULL, *out = NULL;
    u32 cutoff = UINT32_MAX;
    for (int i = 1; argv && i < argc; i++) {
        if (!strcmp(argv[i], "--pack") && i + 1 < argc) pack = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--warp")) continue;
        else if (!strcmp(argv[i], "--max-draw") && i + 1 < argc) {
            char *arg = argv[++i], *end;
            errno = 0;
            cutoff = strtoul(arg, &end, 10);
            if (!isdigit((unsigned char)*arg) || *end || errno) goto usage;
        } else goto usage;
    }
    if (!pack || !*pack || strlen(pack) >= MAX_PATH || !out || !*out || strlen(out) >= MAX_PATH) goto usage;
    setlocale(LC_CTYPE, ".UTF-8");
    char stream[600], dir[MAX_PATH];
    snprintf(stream, sizeof stream, "%s/stream.bin", pack);
    FILE *f = port_fopen(stream, "rb");
    ReplayHeader h = {{0}};
    int v2 = 0;
    if (!f || !read_bytes(f, &h, sizeof h) || (memcmp(h.magic, "XBR1", 4) && !(v2 = !memcmp(h.magic, "XBR2", 4))) || !h.width ||
        !h.height || h.width > 4096 || h.height > 4096 || !h.passes || (!v2 && h.passes > MAX_PASSES) || !load_manifest(pack, &h, v2))
        xb_stop("pack", "expected Xbox 360 gpu_pack_v1 (XBR1) or gpu_pack_v2 (XBR2)", 0);
    if (!xb_replay_output(pack, out, dir)) xb_stop("output", "cannot prepare the replay directory", 0);
    if (v2) {
        if (cutoff != UINT32_MAX) xb_stop("replay", "--max-draw is for XBR1 streams", cutoff);
        if (!xb_replay_dv(f, pack, dir, h.frame, h.width, h.height, h.passes)) xb_stop("replay", "invalid XBR2 stream or capture failed", 0);
    } else if (!replay(f, &h, dir, cutoff)) xb_stop("replay", "invalid stream or capture failed", 0);
    fclose(f);
    return 0;
usage:
    fputs("usage: xb_gpu_replay.exe --pack DIR --out DIR [--max-draw M] [--warp]\n", stderr);
    return 2;
}
