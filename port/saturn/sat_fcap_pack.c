/* sat_fcap_pack.c: a GPU pack (gpu_pack_v1): the Saturn video chips' whole state before a VDP1 list, about 1.03 MB, that
 * tools/sat_gpu_replay.c draws again with the kit's own VDP1 and VDP2 code and no game code, and that
 * targets/saturn_sh2/tools/sat_gpu_oracle.py draws with its integer reference to compare. A folder:
 *   manifest.json        {"format": "gpu_pack_v1", "console": "saturn", "game", "scene", "frame", "width", "height",
 *                         "stream": "stream.bin", "blobs": [{"name", "bytes", "role"}, ...]}
 *   stream.bin           "SATGPU1\0", then six little-endian u32: version 1, the display's width and height (TVMD), the
 *                        framebuffer mode (0: every word the fill, 1: mem/vdp1_fb.bin), the fill word, 0; then VDP1's
 *                        0x20 register bytes and VDP2's 0x200, as the chips hold them (big-endian words): 576 bytes
 *   mem/vdp1_vram.bin    VDP1's 512 KB (the command list from 0, textures, colour tables, Gouraud tables)
 *   mem/vdp2_vram.bin    VDP2's 512 KB; mem/cram.bin its 4 KB colour memory
 *   mem/vdp1_fb.bin      the 256 KB framebuffer the list draws into, only when it is not one fill word
 * SAT_WRITE_GPUPACK=<dir> writes one, at the first list at or after blank SAT_GPUPACK_VB (0 by default).
 *
 * Nearest existing: sat_state.c's save states - the whole machine with the game's memory and CPUs, not a few chips'
 * state a renderer reads alone; port/base/scene_dump.c - the game's scene, not the video chips'. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_fcap.h"
#include "console.h"

int sat_fcap_pack_want = 1;

static int put(const char *dir, const char *name, const void *p, size_t n)
{
    char path[600];
    FILE *f = NULL;
    size_t w;
    sprintf_s(path, sizeof path, "%s\\%s", dir, name);
    if (fopen_s(&f, path, "wb") || !f) return 0;
    w = fwrite(p, 1, n, f);
    fclose(f);
    return w == n;
}

void sat_fcap_mkdirs(const char *dir)
{
    char p[600];
    strcpy_s(p, sizeof p, dir);
    for (char *s = p + 1; *s; s++)
        if ((*s == '\\' || *s == '/') && s[-1] != ':') {
            char c = *s;
            *s = 0, CreateDirectoryA(p, NULL), *s = c;
        }
    CreateDirectoryA(p, NULL);
}

static void le32(u8 *p, u32 v) { p[0] = (u8)v, p[1] = (u8)(v >> 8), p[2] = (u8)(v >> 16), p[3] = (u8)(v >> 24); }

/* a name for the manifest: letters and digits, the rest '-' */
static void slug(char *out, size_t cap, const char *s)
{
    size_t i = 0;
    for (; s && *s && i + 1 < cap; s++) {
        char c = *s;
        out[i++] = (char)((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ? c : (c >= 'A' && c <= 'Z') ? c - 'A' + 'a' : '-');
    }
    out[i] = 0;
}

int sat_fcap_pack_write(const char *dir, const u8 *fb, const char *game, const char *scene, u32 frame)
{
    u8 st[32 + 0x20 + 0x200];
    char path[600], g[64], s[64], man[1400];
    u32 w, h, fill = (u32)fb[0] << 8 | fb[1], mode = 0;
    int ok;
    for (u32 o = 2; o < 0x40000u && !mode; o += 2) mode = fb[o] != fb[0] || fb[o + 1] != fb[1];
    sat_fcap_disp(&w, &h);
    sprintf_s(path, sizeof path, "%s\\mem", dir);
    sat_fcap_mkdirs(path);
    memset(st, 0, sizeof st);
    memcpy(st, "SATGPU1", 8);
    le32(st + 8, 1), le32(st + 12, w), le32(st + 16, h), le32(st + 20, mode), le32(st + 24, fill);
    memcpy(st + 32, sat_v1_reg, 0x20);
    memcpy(st + 64, sat_v2_reg, 0x200);
    ok = put(dir, "stream.bin", st, sizeof st) && put(dir, "mem\\vdp1_vram.bin", sat_v1_vram, sizeof sat_v1_vram) &&
         put(dir, "mem\\vdp2_vram.bin", sat_v2_vram, sizeof sat_v2_vram) && put(dir, "mem\\cram.bin", sat_v2_cram, sizeof sat_v2_cram) &&
         (!mode || put(dir, "mem\\vdp1_fb.bin", fb, 0x40000u));
    slug(g, sizeof g, game), slug(s, sizeof s, scene);
    sprintf_s(man, sizeof man,
              "{\n  \"format\": \"gpu_pack_v1\",\n  \"console\": \"saturn\",\n  \"game\": \"%s\",\n  \"scene\": \"%s\",\n  \"frame\": %u,\n  \"width\": %u,\n"
              "  \"height\": %u,\n  \"stream\": \"stream.bin\",\n  \"stream_bytes\": %u,\n  \"blobs\": [\n"
              "    {\"name\": \"mem/vdp1_vram.bin\", \"bytes\": %u, \"role\": \"vdp1_vram\"},\n    {\"name\": \"mem/vdp2_vram.bin\", \"bytes\": %u, \"role\": \"vdp2_vram\"},\n"
              "    {\"name\": \"mem/cram.bin\", \"bytes\": %u, \"role\": \"vdp2_cram\"}%s\n  ],\n  \"replay_with\": \"sat_gpu_replay.exe --pack <this folder> --out <dir>\"\n}\n",
              g, s, frame, w, h, (u32)sizeof st, (u32)sizeof sat_v1_vram, (u32)sizeof sat_v2_vram, (u32)sizeof sat_v2_cram,
              mode ? ",\n    {\"name\": \"mem/vdp1_fb.bin\", \"bytes\": 262144, \"role\": \"vdp1_fb_before\"}" : "");
    return ok && put(dir, "manifest.json", man, strlen(man));
}

void sat_fcap_pack_poll(const u8 *fb)
{
    static char dir[520];
    static u32 at;
    char scene[32];
    if (!dir[0]) {
        const char *e = getenv("SAT_WRITE_GPUPACK"), *v = getenv("SAT_GPUPACK_VB");
        if (!e || !*e) {
            sat_fcap_pack_want = 0;
            return;
        }
        strcpy_s(dir, sizeof dir, e);
        at = v ? (u32)strtoul(v, NULL, 0) : 0u;
    }
    if (sat_vblank_count() < at) return;
    sat_fcap_pack_want = 0;
    sprintf_s(scene, sizeof scene, "vb%u", sat_vblank_count());
    port_log("gpu pack: %s %s\n", sat_fcap_pack_write(dir, fb, port_console.game, scene, sat_vblank_count()) ? "written to" : "could not be written to", dir);
}
