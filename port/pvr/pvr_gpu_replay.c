/* Replays a DCTA v1 stream through the Dreamcast renderer with the original texture bytes.
 * Nearest existing: port/tools/hw_check.py - verifies what the CPU submitted without rendering the pixels. */
#ifdef PVR_GPU_REPLAY
#include <ctype.h>
#include <errno.h>
#include <locale.h>
#include <stdlib.h>
#include <string.h>
#include "pvr_fcap.h"

/* The TA parser takes 32-bit address ranges, as in the ordinary Dreamcast port build. */
_Static_assert(sizeof(void *) == sizeof(u32), "build replay with the x86 toolchain");
int pvr_replay_device(int warp);

static int join(char *path, size_t cap, const char *dir, const char *leaf)
{
    int n = snprintf(path, cap, "%s/%s", dir, leaf);
    return n > 0 && (size_t)n < cap;
}

static FILE *open_input(const char *dir, const char *leaf)
{
    char path[600];
    return join(path, sizeof path, dir, leaf) ? port_fopen(path, "rb") : NULL;
}

static const char *value(const char *json, const char *key)
{
    const char *at = json;
    size_t len = strlen(key);
    while ((at = strstr(at, key)) != NULL) {
        at += len;
        while (isspace((unsigned char)*at)) at++;
        if (*at != ':') continue;
        at++;
        while (isspace((unsigned char)*at)) at++;
        return at;
    }
    return "";
}

static int field_is(const char *json, const char *key, const char *expected)
{
    const char *at = value(json, key);
    size_t n = strlen(expected);
    if (strncmp(at, expected, n)) return 0;
    at += n;
    while (isspace((unsigned char)*at)) at++;
    return *at == ',' || *at == '}';
}

static int load_vram(const char *dir, u32 frame)
{
    char manifest[4096], hash[65], frame_text[16];
    const char *digest;
    FILE *f = open_input(dir, "manifest.json");
    size_t n;
    int ok;
    if (!f) return 0;
    n = fread(manifest, 1, sizeof manifest, f);
    ok = n < sizeof manifest && !ferror(f);
    fclose(f);
    if (!ok) return 0;
    manifest[n] = 0;
    snprintf(frame_text, sizeof frame_text, "%u", frame);
    if (!field_is(manifest, "\"format\"", "\"gpu_pack_v1\"") ||
        !field_is(manifest, "\"console\"", "\"dreamcast\"") ||
        !field_is(manifest, "\"frame\"", frame_text) ||
        !field_is(manifest, "\"width\"", "640") || !field_is(manifest, "\"height\"", "480") ||
        !field_is(manifest, "\"stream\"", "\"stream.bin\"") ||
        !field_is(manifest, "\"name\"", "\"mem/vram.bin\"") ||
        !field_is(manifest, "\"addr\"", "\"0x05000000\"") || !field_is(manifest, "\"size\"", "8388608")) return 0;
    f = open_input(dir, "mem/vram.bin");
    if (!f) return 0;
    ok = fread(pvr_vram(), 1, PVRX_VRAM_SIZE, f) == PVRX_VRAM_SIZE && fgetc(f) == EOF && !ferror(f);
    fclose(f);
    if (!ok || !pvr_gpu_pack_sha256(pvr_vram(), PVRX_VRAM_SIZE, hash)) return 0;
    digest = value(manifest, "\"sha256\"");
    return *digest == '"' && !_strnicmp(digest + 1, hash, 64) && digest[65] == '"';
}

static int read_pass(PvrPass *pass, const u8 **cursor, size_t *left)
{
    u32 desc[2 + PVRX_LISTS];
    if (*left < sizeof desc) return 0;
    memcpy(desc, *cursor, sizeof desc);
    *cursor += sizeof desc;
    *left -= sizeof desc;
    if (desc[0] > 1u || desc[1] > 1u) return 0;
    pass->autosort = (int)desc[0];
    pass->z_clear = (int)desc[1];
    for (u32 l = 0; l < PVRX_LISTS; l++) {
        u32 n = desc[2 + l];
        if (n > *left || n % 32u) return 0;
        pass->start[l] = (u32)(uintptr_t)*cursor;
        *cursor += n;
        *left -= n;
        pass->end[l] = (u32)(uintptr_t)*cursor;
    }
    return 1;
}

static int unpack_stream(const u8 *bytes, size_t size, PvrPackHeader *h, PvrPass *passes)
{
    if (size < sizeof *h) return 0;
    memcpy(h, bytes, sizeof *h);
    if (memcmp(h->magic, "DCTA", 4) || h->version != 1u || h->pass_count > PVRX_MAX_PASSES ||
        h->palette_format > 3u || h->regs.clip[0] > h->regs.clip[2] || h->regs.clip[1] > h->regs.clip[3] ||
        h->regs.clip[2] >= 640u || h->regs.clip[3] >= 480u) return 0;
    bytes += sizeof *h;
    size -= sizeof *h;
    for (u32 i = 0; i < h->pass_count; i++)
        if (!read_pass(&passes[i], &bytes, &size)) return 0;
    return size == 0;
}

static u8 *load_stream(const char *dir, PvrPackHeader *header, PvrPass *passes)
{
    FILE *f = open_input(dir, "stream.bin");
    u8 *data = NULL;
    long n;
    if (!f) return NULL;
    if (!fseek(f, 0, SEEK_END) && (n = ftell(f)) >= (long)sizeof *header && !fseek(f, 0, SEEK_SET)) {
        data = malloc((size_t)n);
        if (data && (fread(data, 1, (size_t)n, f) != (size_t)n || !unpack_stream(data, (size_t)n, header, passes))) {
            free(data);
            data = NULL;
        }
    }
    fclose(f);
    return data;
}

static int write_results(const char *out, double render_ms)
{
    char path[600], summary[1024];
    FILE *f;
    size_t n;
    int ok;
    if (!join(path, sizeof path, out, "frame.jsonl") || port_file_attributes(path) == INVALID_FILE_ATTRIBUTES ||
        !join(path, sizeof path, out, "summary.json")) return 0;
    f = port_fopen(path, "rb");
    if (!f) return 0;
    n = fread(summary, 1, sizeof summary - 1u, f);
    fclose(f);
    while (n && isspace((unsigned char)summary[n - 1u])) n--;
    if (!n || summary[n - 1u] != '}') return 0;
    summary[n - 1u] = 0;
    f = port_fopen(path, "wb");
    if (!f) return 0;
    ok = fprintf(f, "%s,\n  \"render_ms\": %.3f\n}\n", summary, render_ms) > 0;
    return fclose(f) == 0 && ok;
}

static int draw_pack(const char *pack, const char *out, int warp)
{
    const f32 initial[4] = {0};
    PvrPackHeader header;
    PvrPass passes[PVRX_MAX_PASSES];
    LARGE_INTEGER began, ended, hz;
    int ok;
    u8 *stream = load_stream(pack, &header, passes);
    if (!stream || !load_vram(pack, header.frame)) {
        fputs("pvr_gpu_replay: invalid Dreamcast pack (manifest, DCTA stream or VRAM)\n", stderr);
        free(stream);
        return 1;
    }
    if (strlen(out) >= 520u || !pvr_replay_device(warp) ||
        (!port_create_directory(out, NULL) && !(port_file_attributes(out) != INVALID_FILE_ATTRIBUTES &&
                                                (port_file_attributes(out) & FILE_ATTRIBUTE_DIRECTORY)))) {
        fputs("pvr_gpu_replay: device or output directory initialization failed\n", stderr);
        free(stream);
        return 1;
    }
    g_pvr = header.regs;
    g_gfx.frames = header.frame;
    ID3D11DeviceContext_ClearRenderTargetView(g_gfx.ctx, g_gfx.frame_rtv, initial);
    pvr_set_palette_format(header.palette_format);
    pvr_set_palette(0, header.palette, 1024);
    fcap_arm(out);
    QueryPerformanceFrequency(&hz);
    QueryPerformanceCounter(&began);
    ok = g_fcap_on && pvr_render(passes, header.pass_count) && g_pvr_capture_ok;
    QueryPerformanceCounter(&ended);
    fcap_frame_end(header.frame);
    free(stream);
    if (!ok || !write_results(out, 1000.0 * (double)(ended.QuadPart - began.QuadPart) / (double)hz.QuadPart)) {
        fputs("pvr_gpu_replay: rendering or writing capture failed\n", stderr);
        return 1;
    }
    return 0;
}

int pvr_gpu_replay(int argc, char **argv)
{
    const char *pack = NULL, *out = NULL;
    int warp = 0;
    setlocale(LC_CTYPE, ".UTF-8");
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--warp")) warp = 1;
        else if (!strcmp(argv[i], "--pack") && i + 1 < argc) pack = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--max-draw") && i + 1 < argc) {
            const char *arg = argv[++i];
            char *end;
            unsigned long n;
            errno = 0;
            n = strtoul(arg, &end, 10);
            if (*arg < '0' || *arg > '9' || *end || errno) goto usage;
            g_pvr_max_draw = (u32)n;
        } else goto usage;
    }
    if (pack && *pack && out && *out) return draw_pack(pack, out, warp);
usage:
    fputs("usage: pvr_gpu_replay.exe --pack DIR --out DIR [--max-draw N] [--warp]\n", stderr);
    return 2;
}
#else
typedef int pvr_gpu_replay_standalone_only;
#endif
