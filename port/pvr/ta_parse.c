/* The TA parameter stream: each list of each pass, from its start to the end the SDK recorded, read the way the
 * Tile Accelerator reads it. A parameter control word (PCW) says what the 32- or 64-byte parameter is; vertices
 * take their layout from the last polygon header. Only the words a parameter type defines are read: games leave
 * stale words in the unused ones.
 *
 * The log gets each class the stream uses once ("ta: ..."), what the renderer does not handle as a to-do, and a
 * per-scene count line at the first scene and every STATS_EVERY scenes. --ta-dump SCENE writes that scene's lists as
 * words to ta_scene_SCENE.txt, for reading the stream by hand; --dump-vram SCENE writes the texture memory at that
 * scene to ta_vram_SCENE.bin (pvr_state.c). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ta_parse.h"
#include "pvr_fcap.h"
#include "platform.h"
#include "prof.h"
#include "work_count.h"

static void parse_list(Parse *p, u32 start, u32 end)
{
    const u32 *w = (const u32 *)(uintptr_t)start, *stop = (const u32 *)(uintptr_t)end;
    p->have_poly = 0;
    p->s->open = 0;
    memmove(p->tile_clip, (u16[4]){0, 0, 640, 480}, sizeof p->tile_clip);
    if (start == end) return;
    while ((size_t)(stop - w) >= SLOT_WORDS) {
        u32 type = w[0] >> 29, words = SLOT_WORDS;
        switch (type) {
        case PARA_END: p->have_poly = 0; break;
        case PARA_CLIP:
            p->tile_clip[0] = (u16)((w[4] & 0x3fu) * TILE);
            p->tile_clip[1] = (u16)((w[5] & 0xfu) * TILE);
            p->tile_clip[2] = (u16)(((w[6] & 0x3fu) + 1u) * TILE);
            p->tile_clip[3] = (u16)(((w[7] & 0xfu) + 1u) * TILE);
            break;
        case PARA_OBJ_LIST_SET: pvr_todo("ta: object list set (list %u)", p->list); break;
        case PARA_POLY:
            words = p->list == PVRX_LIST_OPAQUE_MOD || p->list == PVRX_LIST_TRANS_MOD ? SLOT_WORDS : ta_header_words(w[0]);
            if ((size_t)(stop - w) < words) {
                pvr_todo("ta: truncated parameter (list %u)", p->list);
                return;
            }
            ta_poly_header(p, w, 0);
            break;
        case PARA_SPRITE: ta_poly_header(p, w, 1); break;
        case PARA_VERTEX:
            if (!p->have_poly) {
                pvr_seen("list %u: vertices after an end of list, ignored as the TA does", p->list);
                if (g_pvr_fcap_scene) pvr_capture_skip("vertex without a polygon header", 1);
                p->odd = 1;
                break;
            }
            words = p->poly.vtype >= SPRITE_TYPE ? 16u : ta_vertex_words(p->poly.vtype);
            if ((size_t)(stop - w) < words) {
                pvr_todo("ta: truncated parameter (list %u)", p->list);
                return;
            }
            if (p->poly.vtype == MODVOL_TYPE)
                ta_volume_triangle(p, w);
            else if (p->poly.vtype >= SPRITE_TYPE)
                ta_sprite(p, w);
            else
                pvr_parts_vertex(p->list, (u32)(uintptr_t)w), ta_polygon_vertex(p, w);
            break;
        default:
            p->odd = 1;
            pvr_todo("ta: parameter %08x (list %u, offset %x): the rest of the list is skipped", w[0], p->list,
                     (u32)((uintptr_t)w - start));
            return;
        }
        w += words;
    }
}

static u32 g_dump_scene = 0xffffffffu, g_vram_scene = 0xffffffffu;
static int g_dump_odd;

int pvr_option(const char *arg, const char *value)
{
    if (fcap_option(arg, value)) return g_pvr_capture_request = 1, 2;
    if (value && !strcmp(arg, "--pvr-debug")) {
        g_pvr_debug |= strstr(value, "nocull") ? PVR_DBG_NOCULL : 0u;
        g_pvr_debug |= strstr(value, "nofog") ? PVR_DBG_NOFOG : 0u;
        g_pvr_debug |= strstr(value, "nodepth") ? PVR_DBG_NODEPTH : 0u;
        g_pvr_debug |= strstr(value, "shadowflag") ? PVR_DBG_SHADOWFLAG : 0u;
        g_pvr_debug |= strstr(value, "shadowvol") ? PVR_DBG_SHADOWVOL : 0u;
        return 2;
    }
    if (value && !strcmp(arg, "--pvr-yuv")) return pvr_yuv_option(value);
    if (value && !strncmp(arg, "--interp-", 9) && pvr_blend_option(arg, value)) return 2; /* pvr_blend_opt.c */
    if (value && !strcmp(arg, "--dump-vram")) {
        g_vram_scene = (u32)strtoul(value, NULL, 10);
        return 2;
    }
    if (!value || strcmp(arg, "--ta-dump")) return 0;
    if (!strcmp(value, "odd"))
        g_dump_odd = 1;
    else
        g_dump_scene = (u32)strtoul(value, NULL, 10);
    return 2;
}

static void dump(u32 scene, const PvrPass *passes, u32 count)
{
    char name[64];
    FILE *f;
    snprintf(name, sizeof name, "ta_scene_%u.txt", scene);
    if (fopen_s(&f, name, "w") || !f) return;
    for (u32 i = 0; i < count; i++)
        for (u32 l = 0; l < PVRX_LISTS; l++) {
            const u32 *w = (const u32 *)(uintptr_t)passes[i].start[l];
            u32 n = (passes[i].end[l] - passes[i].start[l]) / 4u;
            fprintf(f, "pass %u list %u: %08x..%08x (%u bytes)\n", i, l, passes[i].start[l], passes[i].end[l], n * 4u);
            for (u32 k = 0; k < n; k++) {
                if (k % 8u == 0) fprintf(f, "  %04x:", k * 4u);
                fprintf(f, " %08x", w[k]);
                if (k % 8u == 7u || k + 1u == n) fputc('\n', f);
            }
        }
    fclose(f);
    port_log("ta: scene %u written to %s\n", scene, name);
}

void ta_parse(PvrScene *s, const PvrPass *passes, u32 count)
{
    static u32 scenes;
    Parse p;
    u64 pt = prof_begin(PROF_TA);
    if (scenes == g_dump_scene) dump(scenes, passes, count);
    if (scenes == g_vram_scene) pvr_vram_dump(scenes);
    memset(&p, 0, sizeof p);
    p.s = s;
    tb_reset(s);
    s->passes = count < PVRX_MAX_PASSES ? count : PVRX_MAX_PASSES;
    for (u32 i = 0; i < s->passes; i++) {
        for (u32 l = 0; l < PVRX_LISTS; l++) {
            p.list = l;
            if (g_pvr_fcap_scene) pvr_capture_list(i, l);
            s->range[i][l][0] = s->nbatch;
            parse_list(&p, passes[i].start[l], passes[i].end[l]);
            s->range[i][l][1] = s->nbatch;
        }
    }
    if (p.odd && g_dump_odd) {
        dump(scenes, passes, count);
        g_dump_odd = 0;
    }
    prof_end(pt);
    prof_scene(p.headers, s->nvtx / 3u);
    work_add(WC_SCENE_HEADERS, p.headers);
    work_add(WC_SCENE_TRIANGLES, s->nvtx / 3u);
    pvr_parts_from(s);
    if (scenes++ % STATS_EVERY == 0)
        port_log("ta: scene %u (vblank %u): %u pass(es), %u headers, %u vertices, %u batches, %u triangles\n",
                 scenes - 1u, port_vblank_count(), s->passes, p.headers, p.vertices, s->nbatch, s->nvtx / 3u);
}
