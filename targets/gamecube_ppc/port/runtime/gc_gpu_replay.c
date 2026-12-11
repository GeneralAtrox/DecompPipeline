/* Standalone headless GameCube GX FIFO replay.
 * Nearest existing: gc_gx_fifo.c - consumes the live write-gather pipe without a pack or command-line runner. */
#ifdef GC_GPU_REPLAY
#include <windows.h>
#include <errno.h>
#include <locale.h>
#include <stdlib.h>
#include <string.h>
#include "gc_replay_pack.h"
#include "scene_host.h"

#if defined(GC_REPLAY_TESTS)
int gx_replay_plant;
#endif

static int replay(const char *directory, const char *out, u32 max_draw, int warp)
{
    GxReplayPack pack = {0};
    int result, ok;
    if (!gx_replay_load(directory, &pack)) {
        gx_replay_free(&pack);
        fputs("gc_gpu_replay: invalid GameCube pack\n", stderr);
        return 1;
    }
    if (!scene_make_dir(out) || !gx_replay_device(warp)) {
        gx_replay_free(&pack);
        fputs("gc_gpu_replay: could not create output directory or D3D11 device\n", stderr);
        return 1;
    }
    pack.out = out;
    result = gx_fifo_replay(pack.stream, pack.size, max_draw, gx_replay_update, &pack);
    ok = result >= 0 && gx_dev_ready();
    if (ok && (result > 0 || !gx_fcap_has_final())) gx_fcap_prefix();
    ok = ok && g_fcap_on && gx_fcap_ok;
    fcap_frame_end(pack.frame);
    gx_replay_free(&pack);
    if (!ok) fputs("gc_gpu_replay: FIFO, rendering or capture failed\n", stderr);
    return ok ? 0 : 1;
}

int gc_gpu_replay(int argc, char **argv)
{
    const char *pack = NULL, *out = NULL;
    u32 max_draw = UINT32_MAX;
    int warp = 0;
    setlocale(LC_CTYPE, ".UTF-8");
#if defined(GC_REPLAY_TESTS)
    gx_pack_init();
    {
        char value[8];
        if (GetEnvironmentVariableA("GC_REPLAY_PLANT", value, sizeof value) == 1)
            gx_replay_plant = atoi(value);
    }
#endif
    for (int i = 1; i < argc; i++) {
        const char *arg = argv[i];
        if (!strcmp(arg, "--warp")) warp = 1;
        else if (!strcmp(arg, "--pack") && i + 1 < argc) pack = argv[++i];
        else if (!strcmp(arg, "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(arg, "--max-draw") && i + 1 < argc) {
            char *end;
            const char *s = argv[++i];
            errno = 0;
            max_draw = (u32)strtoul(s, &end, 10);
            if (errno || *end || *s < '0' || *s > '9') goto usage;
        } else goto usage;
    }
    if (pack && *pack && out && *out && strlen(out) < 520u) return replay(pack, out, max_draw, warp);
usage:
    fputs("usage: gc_gpu_replay.exe --pack DIR --out DIR [--max-draw N] [--warp]\n", stderr);
    return 2;
}
#endif
