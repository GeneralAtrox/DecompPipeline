/* sat_gpu_replay.c: a Saturn GPU pack (gpu_pack_v1, sat_fcap_pack.c) drawn again with the kit's own VDP1 and VDP2 code
 * (sat_vdp1.c, sat_vdp1_list.c, sat_vdp2.c, sat_vdp2_rot.c, sat_vdp2_win.c: the CPU renderer every check run uses; with
 * --gpu the GPU renderer a play run shows: sat_v1g.c, sat_v1g_rec.c, sat_v2p.c, sat_v2g.c and sat_gpu_hlsl.c's shaders on
 * WARP) and the base's frame capture, with no game code: no SH-2 translation, no disc, no window. Built by
 * targets/saturn_sh2/tools/sat_gpu_oracle.py build, which also compares what it draws with its integer reference.
 *
 *   sat_gpu_replay.exe --pack DIR --out DIR [--max-draw M] [--gpu|--warp|--hw] [--vdp1-plant N] [--vdp2 gpu|soft] [--vdp2-plant N] [--repack DIR]
 *     writes frame.jsonl (sat_fcap.c's records), pass_000.png (VDP1's framebuffer after the list), pass_001.png (VDP2's
 *     picture), final.png, vdp1_fb.bin (the framebuffer's 256 KB as drawn) and summary.json into --out.
 *     --max-draw M: VDP1 drawing commands past the first M are not drawn (each recorded as a skip): bisect a list.
 *     --gpu (or --warp, the shared replay contract's name): VDP1's list drawn by ps_v1, the planes by ps_v2 and the sprite
 *     placed by ps_comp on a Direct3D 11 WARP device (sat_gpu_warp.c, no window), each read back at once: pass_000.png and
 *     vdp1_fb.bin are the GPU's VDP1 target, pass_001.png the GPU's picture. --vdp2 soft keeps the planes on the CPU
 *     (ps_comp over them); --vdp1-plant N and --vdp2-plant N plant the kit's own GPU faults for the oracle to catch.
 *     --hw: the same on the machine's own GPU (no window either), to tell a WARP fault from the kit's.
 *     --repack DIR: the loaded pack written again by the kit's pack writer (a check of the format both ways).
 *   exit 0 drawn, 2 bad arguments, 3 the pack could not be read, 4 --gpu: no WARP device or shaders, or the GPU declined.
 *
 * Nearest existing: the game exe's own --replay - it runs the whole game to a frame; this draws one frame's video state
 * alone in milliseconds. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "sat.h"
#include "sat_vdp.h"
#include "sat_fcap.h"
#include "sat_gpu.h"
#include "sat_gpu_warp.h"

static u8 g_st[576];
static char g_game[64] = "unknown", g_scene[64] = "unknown";
static u32 g_frame;

static size_t slurp(const char *dir, const char *name, void *p, size_t cap)
{
    char path[600];
    FILE *f = NULL;
    size_t n;
    sprintf_s(path, sizeof path, "%s\\%s", dir, name);
    if (fopen_s(&f, path, "rb") || !f) return 0;
    n = fread(p, 1, cap, f);
    fclose(f);
    return n;
}

static u32 le32(const u8 *p) { return (u32)p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24; }

/* a manifest's string member into out (no escapes in a pack's names) */
static void member(const char *man, const char *key, char *out, size_t cap)
{
    const char *p = strstr(man, key), *e;
    if (!p || !(p = strchr(p + strlen(key), '"')) || !(e = strchr(p + 1, '"')) || (size_t)(e - p - 1) >= cap) return;
    memcpy(out, p + 1, (size_t)(e - p - 1)), out[e - p - 1] = 0;
}

static int load(const char *dir, u8 *fb)
{
    static char man[8192];
    size_t n = slurp(dir, "manifest.json", man, sizeof man - 1);
    const char *fr;
    man[n] = 0;
    if (!n || !strstr(man, "\"gpu_pack_v1\"") || !strstr(man, "\"saturn\"")) return fprintf(stderr, "sat_gpu_replay: %s is not a Saturn gpu_pack_v1\n", dir), 0;
    member(man, "\"game\":", g_game, sizeof g_game), member(man, "\"scene\":", g_scene, sizeof g_scene);
    g_frame = (fr = strstr(man, "\"frame\":")) != NULL ? (u32)strtoul(fr + 8, NULL, 10) : 0u;
    if (slurp(dir, "stream.bin", g_st, sizeof g_st) != sizeof g_st || memcmp(g_st, "SATGPU1", 8) || le32(g_st + 8) != 1u)
        return fprintf(stderr, "sat_gpu_replay: %s\\stream.bin is not a version 1 Saturn stream\n", dir), 0;
    memcpy(sat_v1_reg, g_st + 32, 0x20);
    memcpy(sat_v2_reg, g_st + 64, 0x200);
    if (slurp(dir, "mem\\vdp1_vram.bin", sat_v1_vram, sizeof sat_v1_vram) != sizeof sat_v1_vram ||
        slurp(dir, "mem\\vdp2_vram.bin", sat_v2_vram, sizeof sat_v2_vram) != sizeof sat_v2_vram ||
        slurp(dir, "mem\\cram.bin", sat_v2_cram, sizeof sat_v2_cram) != sizeof sat_v2_cram)
        return fprintf(stderr, "sat_gpu_replay: %s: a memory blob is missing or short\n", dir), 0;
    if (le32(g_st + 20)) return slurp(dir, "mem\\vdp1_fb.bin", fb, 0x40000u) == 0x40000u || (fprintf(stderr, "sat_gpu_replay: mem\\vdp1_fb.bin is missing\n"), 0);
    for (u32 o = 0; o < 0x40000u; o += 2) fb[o] = g_st[25], fb[o + 1] = g_st[24]; /* the fill word, big-endian like the framebuffer */
    return 1;
}

static void put(const char *dir, const char *name, const void *p, size_t n)
{
    char path[600];
    FILE *f = NULL;
    sprintf_s(path, sizeof path, "%s\\%s", dir, name);
    if (!fopen_s(&f, path, "wb") && f) fwrite(p, 1, n, f), fclose(f);
}

static void jstr(char *out, size_t cap, const char *s) /* a JSON string's body: \ and " escaped */
{
    size_t i = 0;
    for (; *s && i + 2 < cap; s++) {
        if (*s == '\\' || *s == '"') out[i++] = '\\';
        out[i++] = *s;
    }
    out[i] = 0;
}

int main(int argc, char **argv)
{
    const char *pack = NULL, *out = NULL, *repack = NULL;
    char path[600], js[2400], pj[600], oj[600];
    const char *opt[6];
    int warp = 0, nopt = 0, cmds, records;
    LARGE_INTEGER f, t0, t1;
    u8 *fb = sat_v1_fb[0];
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--pack") && i + 1 < argc) pack = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--max-draw") && i + 1 < argc) sat_fcap_cut = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--repack") && i + 1 < argc) repack = argv[++i];
        else if (!strcmp(argv[i], "--warp") || !strcmp(argv[i], "--gpu")) warp = 1;
        else if (!strcmp(argv[i], "--hw")) warp = 1, sat_gpu_warp_hw = 1;
        else if ((!strcmp(argv[i], "--vdp1-plant") || !strcmp(argv[i], "--vdp2") || !strcmp(argv[i], "--vdp2-plant")) && i + 1 < argc && nopt < 6)
            opt[nopt++] = argv[i], opt[nopt++] = argv[++i];
        else return fprintf(stderr, "sat_gpu_replay: unknown argument %s\n", argv[i]), 2;
    }
    if (!pack || !out || sat_fcap_cut < 0 || (nopt && !warp))
        return fprintf(stderr, "usage: sat_gpu_replay --pack DIR --out DIR [--max-draw M] [--gpu|--warp [--vdp1-plant N] [--vdp2 gpu|soft] [--vdp2-plant N]] [--repack DIR]\n"), 2;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t0);
    sat_fcap_pack_want = 0; /* this exe writes a pack only when told (--repack) */
    if (!load(pack, fb)) return 3;
    if (warp && !sat_gpu_warp_arm(nopt, opt)) return fprintf(stderr, "sat_gpu_replay: --gpu: no WARP device or its shaders did not compile\n"), 4;
    sat_v1g_replay = 1;
    if (repack && !sat_fcap_pack_write(repack, fb, g_game, g_scene, g_frame)) return fprintf(stderr, "sat_gpu_replay: could not write %s\n", repack), 3;
    sat_fcap_mkdirs(out);
    fcap_arm(out);
    sat_fcap_v1_pre(fb);
    sat_v1_mode(0, 0, 255);
    if (!warp) cmds = sat_v1_run(fb);
    else if (sat_v1g_draw(fb, NULL) && sat_gpu_warp_v1_back(fb)) cmds = (int)sat_v1g_cmds; /* the GPU's target is the framebuffer now */
    else return fprintf(stderr, "sat_gpu_replay: --gpu: the kit's GPU VDP1 declined this list or readback failed\n"), 4;
    sat_fcap_v1_post(fb);
    put(out, "vdp1_fb.bin", fb, 0x40000u);
    sat_compose(); /* sat_fcap_v2 records pass 1 at its end */
    if (warp && (!sat_v2g_v1() || ((sat_v2_reg[0] & 0x80u) && !sat_v2g_readback()))) return fprintf(stderr, "sat_gpu_replay: --gpu: the kit's GPU compose declined this picture\n"), 4;
    for (u32 i = 0; i < sat_frame_w * sat_frame_h; i++) {
        u8 *p = sat_fcap_rgba + i * 4u;
        p[0] = (u8)(sat_frame[i] >> 16), p[1] = (u8)(sat_frame[i] >> 8), p[2] = (u8)sat_frame[i], p[3] = 255;
    }
    sprintf_s(path, sizeof path, "%s\\final.png", out);
    fcap_write_png(path, sat_frame_w, sat_frame_h, sat_fcap_rgba, sat_frame_w * 4u);
    records = (int)fcap_next();
    fcap_frame_end(g_frame);
    QueryPerformanceCounter(&t1);
    jstr(pj, sizeof pj, pack), jstr(oj, sizeof oj, out);
    sprintf_s(js, sizeof js,
              "{\n  \"format\": \"sat_gpu_replay_v1\",\n  \"console\": \"saturn\",\n  \"pack\": \"%s\",\n  \"out\": \"%s\",\n  \"game\": \"%s\",\n  \"scene\": \"%s\",\n"
              "  \"frame\": %u,\n  \"width\": %u,\n  \"height\": %u,\n  \"records\": %d,\n  \"records_file\": \"frame.jsonl\",\n  \"vdp1_commands\": %d,\n"
              "  \"max_draw\": %d,\n  \"passes\": [\"pass_000.png\", \"pass_001.png\"],\n  \"final\": \"final.png\",\n  \"vdp1_fb\": \"vdp1_fb.bin\",\n"
              "  \"renderer\": \"%s\",\n  \"warp\": %s,\n  \"ms\": %.3f\n}\n",
              pj, oj, g_game, g_scene, g_frame, sat_frame_w, sat_frame_h, records, cmds, sat_fcap_cut,
              !warp ? "kit CPU renderer: sat_vdp1.c, sat_vdp1_list.c, sat_vdp2.c, sat_vdp2_rot.c, sat_vdp2_win.c"
              : sat_v2p_wanted() ? sat_gpu_warp_hw ? "kit GPU renderer on the machine's GPU: sat_v1g.c + sat_v1g_rec.c (ps_v1), sat_v2p.c (ps_v2), sat_v2g.c (ps_comp), sat_gpu_hlsl.c"
              : "kit GPU renderer on WARP: sat_v1g.c + sat_v1g_rec.c (ps_v1), sat_v2p.c (ps_v2), sat_v2g.c (ps_comp), sat_gpu_hlsl.c"
                                 : "kit GPU renderer on WARP: sat_v1g.c + sat_v1g_rec.c (ps_v1), CPU planes, sat_v2g.c (ps_comp), sat_gpu_hlsl.c",
              warp && !sat_gpu_warp_hw ? "true" : "false", 1000.0 * (double)(t1.QuadPart - t0.QuadPart) / (double)f.QuadPart);
    put(out, "summary.json", js, strlen(js));
    printf("sat_gpu_replay: %d VDP1 commands, %d records, %ux%u, %.2f ms -> %s\n", cmds, records, sat_frame_w, sat_frame_h,
           1000.0 * (double)(t1.QuadPart - t0.QuadPart) / (double)f.QuadPart, out);
    return 0;
}
