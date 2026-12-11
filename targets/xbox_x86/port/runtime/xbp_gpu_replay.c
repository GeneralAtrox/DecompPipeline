/* xbp_gpu_replay.exe --pack DIR --out DIR [--max-draw N] [--warp]: one gpu_pack_v1 frame of an Xbox title's D3D8 calls
 * (xbp_d3d_pack.c) drawn again through the kit's own D3D8 (xbp_d3d*.c) on a headless Direct3D 11 device, with none of the
 * title's code. The pack's blobs go into an empty 64 MB (each checked against its sha256), its state is restored, and each
 * call is made by name with its arguments on a scratch stack, its memory patches written first. The frame capture records
 * it: frame.jsonl, pass_000.png, final.png and summary.json, which gets render_ms. With XBP_WRITE_GPUPACK=DIR the replayed
 * frame is written as a pack again (a round trip). Built and run by targets/xbox_x86/port/tools/xbp_gpu_oracle.py.
 *
 * Nearest existing: port/pvr/pvr_gpu_replay.c - draws the Dreamcast's TA lists through the PowerVR renderer, not D3D8 calls. */
#ifdef XBP_GPU_REPLAY
#include <windows.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "frame_capture.h"
#include "base.h"

#define STACK 0x03E80000u /* in the kit's kernel block, which no pack's memory uses */
int xbp_replay_device(int warp);

/* gpu_pack_v1 snapshots are also read by xbp_gpu_ref.py. */
_Static_assert(sizeof(XbpD3d) == 1912u && offsetof(XbpD3d, ps_const) == 1876u &&
               offsetof(XbpD3d, simple) == 868u && offsetof(XbpD3d, tss) == 1284u,
               "gpu_pack_v1 XbpD3d layout");
_Static_assert(sizeof(XbpVsh) == 2440u && offsetof(XbpVsh, in) == 2184u, "gpu_pack_v1 XbpVsh layout");

static u8 *read_file(const char *dir, const char *leaf, size_t *n)
{
    char path[700];
    FILE *f;
    u8 *data = NULL;
    long len;
    sprintf_s(path, sizeof path, "%s\\%s", dir, leaf);
    if (!(f = port_fopen(path, "rb"))) return NULL;
    if (!fseek(f, 0, SEEK_END) && (len = ftell(f)) >= 0 && !fseek(f, 0, SEEK_SET) && (data = (u8 *)malloc((size_t)len + 1u)) != NULL) {
        *n = fread(data, 1, (size_t)len, f);
        data[*n] = 0;
        if (*n != (size_t)len) free(data), data = NULL;
    }
    fclose(f);
    return data;
}

/* The string or number after "key": in [at, end); 0 if absent */
static int field(const char *at, const char *end, const char *key, char *out, size_t cap)
{
    const char *p = strstr(at, key);
    size_t k = 0;
    if (!p || p >= end) return 0;
    for (p += strlen(key); isspace((unsigned char)*p) || *p == ':'; p++) {}
    if (*p == '"') p++;
    while (*p && *p != '"' && *p != ',' && *p != '}' && k + 1u < cap) out[k++] = *p++;
    out[k] = 0;
    return k > 0;
}

static int load_blobs(const char *dir, const char *m)
{
    const char *at = strstr(m, "\"blobs\""), *end;
    char name[128], addr[32], size[32], sha[80], got[65];
    if (!at) return 0;
    for (at = strchr(at, '['); at && (at = strchr(at, '{')) != NULL; at = end) {
        size_t n = 0;
        u8 *data, *ram;
        u32 a, len;
        if (!(end = strchr(at, '}')) || !field(at, end, "\"name\"", name, sizeof name) || !field(at, end, "\"addr\"", addr, sizeof addr) ||
            !field(at, end, "\"size\"", size, sizeof size) || !field(at, end, "\"sha256\"", sha, sizeof sha) || strncmp(name, "mem/", 4) ||
            strstr(name, "..") || strchr(name, ':') || strchr(name, '\\'))
            return 0;
        a = (u32)strtoul(addr, NULL, 16), len = (u32)strtoul(size, NULL, 10);
        if (!(data = read_file(dir, name, &n))) return 0;
        ram = n == len && a < XBP_RAM_SIZE && len <= XBP_RAM_SIZE - a ? xbp_ram(XBP_KSEG | a, len) : NULL;
        if (ram) memcpy(ram, data, len);
        free(data);
        if (!ram || !xbp_sha256(ram, len, got) || strcmp(got, sha)) return fprintf(stderr, "xbp_gpu_replay: blob %s differs\n", name), 0;
    }
    return 1;
}

typedef struct Cur {
    const u8 *p, *end;
} Cur;

static int take(Cur *c, void *out, size_t n)
{
    size_t pad = (n + 3u) & ~(size_t)3u;
    if ((size_t)(c->end - c->p) < pad) return 0;
    if (out) memcpy(out, c->p, n);
    c->p += pad;
    return 1;
}

static int restore(Cur *c, const u32 *h)
{
    if (h[6] && h[6] != sizeof g_xd && h[6] != offsetof(XbpD3d, ps_const) && h[6] != offsetof(XbpD3d, tss_guest) &&
        h[6] != offsetof(XbpD3d, fog) &&
        h[6] != offsetof(XbpD3d, constant_mode) &&
        h[6] != offsetof(XbpD3d, pshader)) return 0;
    if (h[6] && !take(c, &g_xd, h[6])) return 0;
    if (h[6] && h[6] <= offsetof(XbpD3d, fog)) {
        for (u32 stage = 0; stage < 4u; stage++)
            g_xd.tss[stage][XBP_TSS_TEXCOORD] = g_xd.tss[stage][23];
    }
    if (h[7] == ~0u) return 1;
    if (h[7] > VSH_MAX || !take(c, g_xbp_vc, sizeof g_xbp_vc)) return 0;
    for (u32 i = 0; i < h[7]; i++)
        if (!(g_xbp_vsh[i] = (XbpVsh *)malloc(sizeof(XbpVsh))) || !take(c, g_xbp_vsh[i], sizeof(XbpVsh))) return 0;
    g_xbp_nvsh = h[7];
    return 1;
}

/* Each call: its patches written, its arguments on the stack, then the kit's D3D8 by name */
static int calls(Cur *c, u32 count)
{
    for (u32 i = 0; i < count; i++) {
        char name[208];
        u32 len, regs[2], a[8], np, r = 0;
        XbCpu cpu;
        if (!take(c, &len, 4) || len >= sizeof name || !take(c, name, len)) return 0;
        name[len] = 0;
        if (!take(c, regs, 8) || !take(c, a, 32) || !take(c, &np, 4)) return 0;
        for (u32 k = 0; k < np; k++) {
            u32 pa[2];
            u8 *ram;
            if (!take(c, pa, 8) || pa[0] >= XBP_RAM_SIZE || pa[1] > XBP_RAM_SIZE - pa[0] || (size_t)(c->end - c->p) < pa[1]) return 0;
            if (!(ram = xbp_ram(XBP_KSEG | pa[0], pa[1])) || !take(c, ram, pa[1])) return 0;
        }
        memset(&cpu, 0, sizeof cpu);
        cpu.esp = STACK, cpu.ecx = regs[0], cpu.edx = regs[1];
        memcpy(xbp_ram(STACK + 4u, 32u), a, 32);
        xbp_d3d_call(name, &cpu, &r);
    }
    return 1;
}

static int write_summary(const char *out, double ms)
{
    size_t n = 0;
    u8 *s = read_file(out, "summary.json", &n);
    char path[700];
    FILE *f;
    int ok;
    while (s && n && isspace(s[n - 1u])) n--;
    if (!s || !n || s[n - 1u] != '}') return free(s), 0;
    s[n - 1u] = 0;
    sprintf_s(path, sizeof path, "%s\\summary.json", out);
    if (!(f = port_fopen(path, "wb"))) return free(s), 0;
    ok = fprintf(f, "%s,\n  \"render_ms\": %.3f\n}\n", (const char *)s, ms) > 0;
    free(s);
    return (fclose(f) == 0) & ok;
}

static int replay(const char *pack, const char *out, int warp)
{
    size_t mn = 0, sn = 0;
    u8 *m = read_file(pack, "manifest.json", &mn), *s = NULL;
    char stream[64];
    u32 h[12];
    Cur c;
    LARGE_INTEGER t0, t1, hz;
    int ok = 0;
    if (!xbp_mem_init() || !m || !strstr((char *)m, "\"gpu_pack_v1\"") || !strstr((char *)m, "\"xbox\"") ||
        !field((char *)m, (char *)m + mn, "\"stream\"", stream, sizeof stream) || strchr(stream, '/') || strchr(stream, '\\') ||
        !(s = read_file(pack, stream, &sn)) || !load_blobs(pack, (char *)m))
        goto done;
    c.p = s, c.end = s + sn;
    if (!take(&c, h, sizeof h) || h[0] != 0x50474258u || h[1] != 0x00003155u || h[2] != 1u || !restore(&c, h)) goto done;
    if (strlen(out) >= 400u || !xbp_replay_device(warp) || (!port_create_directory(out, NULL) &&
        !(port_file_attributes(out) != INVALID_FILE_ATTRIBUTES && (port_file_attributes(out) & FILE_ATTRIBUTE_DIRECTORY))))
        goto done;
    g_xd.frames = h[3];
    if (h[6] && !xbp_gpu_init(g_xd.bb_w, g_xd.bb_h)) goto done;
    xbp_pack_init();
    if (g_xbp_pack_armed) xbp_pack_begin(h[3], h[6] != 0);
    fcap_arm(out);
    QueryPerformanceFrequency(&hz), QueryPerformanceCounter(&t0);
    ok = g_fcap_on && calls(&c, h[8]) && xbp_fcap_present();
    QueryPerformanceCounter(&t1);
    if (g_xbp_pack_on) xbp_pack_swap(h[3]);
    fcap_frame_end(h[3]);
    ok = ok && write_summary(out, 1000.0 * (double)(t1.QuadPart - t0.QuadPart) / (double)hz.QuadPart);
done:
    if (!ok) fputs("xbp_gpu_replay: the pack did not replay (manifest, blobs, stream, device or output)\n", stderr);
    free(m), free(s);
    return ok ? 0 : 1;
}

int xbp_gpu_replay(int argc, char **argv)
{
    const char *pack = NULL, *out = NULL;
    int warp = 0;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--warp")) warp = 1;
        else if (!strcmp(argv[i], "--pack") && i + 1 < argc) pack = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--max-draw") && i + 1 < argc) g_xbp_max_draw = (u32)strtoul(argv[++i], NULL, 10);
        else pack = NULL, i = argc;
    }
    if (pack && out) return replay(pack, out, warp);
    fputs("usage: xbp_gpu_replay.exe --pack DIR --out DIR [--max-draw N] [--warp]\n", stderr);
    return 2;
}
#endif
