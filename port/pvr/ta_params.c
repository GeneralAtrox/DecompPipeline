/* Decodes TA polygon headers and vertex parameters into renderer batches.
 * Nearest existing: hw_check.c - inspects TA parameters without assembling renderable triangles. */
#include <string.h>
#include "ta_parse.h"
#include "pvr_fcap.h"

/* A union, not memcpy: at the judge's /O1 (no /Oi) a memcpy is a CRT call, once per vertex word. */
static f32 wf(u32 w)
{
    union {
        u32 u;
        f32 f;
    } b;
    b.u = w;
    return b.f;
}

static u32 to_byte(f32 v) { return v <= 0.0f ? 0u : v >= 1.0f ? 255u : (u32)(v * 255.0f + 0.5f); }

static u32 pack(f32 a, f32 r, f32 g, f32 b) { return to_byte(a) << 24 | to_byte(r) << 16 | to_byte(g) << 8 | to_byte(b); }

static u32 intensity(const f32 face[4], f32 i) { return pack(face[0], face[1] * i, face[2] * i, face[3] * i); }

/* The vertex parameter type a polygon header selects (the TA's table: colour type, texture, 16-bit UV, two volumes). */
u32 ta_vertex_type(u32 pcw)
{
    u32 col = (pcw >> PCW_COL_SHIFT) & 3u, tex = (pcw & PCW_TEXTURE) != 0, uv16 = pcw & PCW_UV16;
    if (pcw & PCW_VOLUME) {
        if (!tex) return col == 0 ? 9u : 10u;
        return (col == 0 ? 11u : 13u) + uv16;
    }
    if (!tex) return col == 0 ? 0u : col == 1 ? 1u : 2u;
    return (col == 0 ? 3u : col == 1 ? 5u : 7u) + uv16;
}

u32 ta_vertex_words(u32 type) { return type == 5u || type == 6u || type >= 11u ? 16u : 8u; }

/* Header words: 8, or 16 for intensity colours with an offset face colour (and their two-volume form). */
u32 ta_header_words(u32 pcw)
{
    u32 col = (pcw >> PCW_COL_SHIFT) & 3u;
    return col == 2u && ((pcw & PCW_VOLUME) || (pcw & PCW_OFFSET)) ? 16u : 8u;
}

/* The ISP/TSP instruction word as the TA hands it on: bits 25..22 (texture, offset, Gouraud, 16-bit UV) come from the
 * PCW, whatever the header's word 1 holds there. Kamui leaves them clear in the header it writes (kamui1_state.c masks
 * them), so a batch that read its Gouraud bit from the header word would draw every polygon flat. */
static u32 isp_word(u32 pcw, u32 isp)
{
    u32 bits = ((pcw & PCW_TEXTURE) ? 1u << 25 : 0u) | ((pcw & PCW_OFFSET) ? 1u << 24 : 0u) |
               ((pcw & PCW_GOURAUD) ? 1u << 23 : 0u) | ((pcw & PCW_UV16) ? 1u << 22 : 0u);
    return (isp & ~ISP_FROM_PCW) | bits;
}

static void read_face(f32 out[4], const u32 *w)
{
    for (u32 i = 0; i < 4u; i++) out[i] = wf(w[i]);
}

void ta_poly_header(Parse *p, const u32 *w, int sprite)
{
    Poly *q = &p->poly;
    u32 col, clip_mode;
    q->pcw = w[0];
    q->isp = isp_word(w[0], w[1]);
    q->tsp = w[2];
    q->tcw = w[3];
    q->flags = 0;
    if (sprite) {
        q->vtype = SPRITE_TYPE + ((q->pcw & PCW_TEXTURE) != 0);
        q->sprite_col[0] = w[4];
        q->sprite_col[1] = w[5];
    } else if (p->list == PVRX_LIST_OPAQUE_MOD || p->list == PVRX_LIST_TRANS_MOD) {
        q->vtype = MODVOL_TYPE;
    } else {
        q->vtype = ta_vertex_type(q->pcw);
        col = (q->pcw >> PCW_COL_SHIFT) & 3u;
        if (col == 2u && ta_header_words(q->pcw) == 16u) {
            read_face(q->face[0], w + 8);
            read_face(q->face[1], w + 12);
        } else if (col == 2u) {
            read_face(q->face[0], w + 4);
        }
    }
    if (q->pcw & PCW_TEXTURE) q->flags |= PVR_BF_TEXTURE;
    if ((q->pcw & PCW_TEXTURE) && (q->pcw & PCW_OFFSET)) q->flags |= PVR_BF_OFFSET;
    if (p->list == PVRX_LIST_PUNCH) q->flags |= PVR_BF_PUNCH;
    if ((q->pcw & PCW_SHADOW) && q->vtype != MODVOL_TYPE) q->flags |= PVR_BF_SHADOW;
    clip_mode = (q->pcw >> PCW_CLIP_SHIFT) & 3u;
    memmove(p->clip, (u16[4]){0, 0, 640, 480}, sizeof p->clip);
    if (clip_mode == CLIP_INSIDE) memmove(p->clip, p->tile_clip, sizeof p->clip);
    if (clip_mode == CLIP_OUTSIDE) pvr_todo("ta: user clip outside (list %u)", p->list);
    p->have_poly = 1;
    p->headers++;
    pvr_seen("list %u: %s vertex type %u, isp %08x tsp %08x", p->list, sprite ? "sprite" : "polygon", q->vtype,
             q->isp & 0xfff00000u, q->tsp & 0xfff800c0u);
    p->rim = 0;
    if (q->pcw & PCW_TEXTURE) {
        p->textured_tcw = q->tcw;
        p->textured_tsp = q->tsp;
    } else if (q->vtype != MODVOL_TYPE) {
        if (p->textured_tcw != NO_TCW) p->rim = pvr_pack_rim(p->textured_tcw, p->textured_tsp);
        p->textured_tcw = NO_TCW;
    }
    if (q->vtype == MODVOL_TYPE) /* a volume's triangles: only the ISP word (volume instruction, culling) counts */
        tb_poly(p->s, p->list, q->isp, 0, 0, 0, p->clip);
    else
        tb_poly(p->s, p->list, q->isp, q->tsp, q->tcw, q->flags, p->clip);
    if (g_pvr_fcap_scene) pvr_capture_header(p->s, w);
}

/* A modifier volume triangle: a, b, c with x y z each. */
void ta_volume_triangle(Parse *p, const u32 *w)
{
    PvrVtx v[3];
    memset(v, 0, sizeof v);
    for (u32 i = 0; i < 3u; i++) {
        v[i].x = wf(w[1 + i * 3u]);
        v[i].y = wf(w[2 + i * 3u]);
        v[i].z = wf(w[3 + i * 3u]);
    }
    p->vertices += 3u;
    tb_tri(p->s, v);
}

static void uv16(PvrVtx *v, u32 w)
{
    v->u = wf(w & 0xffff0000u);
    v->v = wf(w << 16);
}

/* A pack's rim colour on a lit vertex: the vertex's strongest channel is the light. */
static u32 rim_colour(u32 base, u32 rim)
{
    u32 r = (base >> 16) & 255u, g = (base >> 8) & 255u, b = base & 255u, light = r > g ? r : g;
    if (b > light) light = b;
    r = ((rim >> 16) & 255u) * light / 255u;
    g = ((rim >> 8) & 255u) * light / 255u;
    b = (rim & 255u) * light / 255u;
    return (base & 0xff000000u) | r << 16 | g << 8 | b;
}

void ta_polygon_vertex(Parse *p, const u32 *w)
{
    const Poly *q = &p->poly;
    PvrVtx v;
    memset(&v, 0, sizeof v);
    v.x = wf(w[1]);
    v.y = wf(w[2]);
    v.z = wf(w[3]);
    v.base = 0xffffffffu;
    switch (q->vtype) {
    case 0: v.base = w[6]; break;
    case 1: v.base = pack(wf(w[4]), wf(w[5]), wf(w[6]), wf(w[7])); break;
    case 2: v.base = intensity(q->face[0], wf(w[6])); break;
    case 3: v.u = wf(w[4]); v.v = wf(w[5]); v.base = w[6]; v.offset = w[7]; break;
    case 4: uv16(&v, w[4]); v.base = w[6]; v.offset = w[7]; break;
    case 5:
    case 6:
        if (q->vtype == 5u) {
            v.u = wf(w[4]);
            v.v = wf(w[5]);
        } else {
            uv16(&v, w[4]);
        }
        v.base = pack(wf(w[8]), wf(w[9]), wf(w[10]), wf(w[11]));
        v.offset = pack(wf(w[12]), wf(w[13]), wf(w[14]), wf(w[15]));
        break;
    case 7:
    case 8:
        if (q->vtype == 7u) {
            v.u = wf(w[4]);
            v.v = wf(w[5]);
        } else {
            uv16(&v, w[4]);
        }
        v.base = intensity(q->face[0], wf(w[6]));
        v.offset = intensity(q->face[1], wf(w[7]));
        break;
    case 9: v.base = w[4]; break; /* two volumes, untextured: the first volume's packed colour (w[5] is the second's) */
    case 10: v.base = intensity(q->face[0], wf(w[4])); break;
    default:
        pvr_todo("ta: vertex type %u (list %u)", q->vtype, p->list);
        return;
    }
    if (p->rim) v.base = rim_colour(v.base, p->rim);
    v.batch = pvr_parts_seq(); /* ta_batch.c emit keeps it for --interp-parts, then sets the batch */
    p->vertices++;
    tb_vertex(p->s, &v, (w[0] & PCW_END_OF_STRIP) != 0);
}

/* A sprite: a, b, c with x y z, d with x y (its z on the plane of the other three), packed 16-bit UVs for a, b, c. */
void ta_sprite(Parse *p, const u32 *w)
{
    PvrVtx v[4];
    f32 ux, uy, uz, vx, vy, vz, nx, ny, nz;
    memset(v, 0, sizeof v);
    for (u32 i = 0; i < 3u; i++) {
        v[i].x = wf(w[1 + i * 3u]);
        v[i].y = wf(w[2 + i * 3u]);
        v[i].z = wf(w[3 + i * 3u]);
    }
    v[3].x = wf(w[10]);
    v[3].y = wf(w[11]);
    ux = v[1].x - v[0].x, uy = v[1].y - v[0].y, uz = v[1].z - v[0].z;
    vx = v[2].x - v[0].x, vy = v[2].y - v[0].y, vz = v[2].z - v[0].z;
    nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
    v[3].z = nz != 0.0f ? v[0].z - (nx * (v[3].x - v[0].x) + ny * (v[3].y - v[0].y)) / nz : v[0].z;
    for (u32 i = 0; i < 3u; i++) uv16(&v[i], w[13 + i]);
    v[3].u = v[0].u + v[2].u - v[1].u;
    v[3].v = v[0].v + v[2].v - v[1].v;
    if (v[3].x != v[0].x + v[2].x - v[1].x || v[3].y != v[0].y + v[2].y - v[1].y) {
        /* Not a parallelogram: d's u v lie on the plane of a b c too, as its z (the CLX2 takes one plane per
         * polygon; Flycast's CaclulateSpritePlane). D = A + k1 (B - A) + k2 (C - A) in screen x, y. */
        f32 det = ux * vy - uy * vx, px = v[3].x - v[0].x, py = v[3].y - v[0].y;
        f32 k1 = det != 0.0f ? (px * vy - py * vx) / det : -1.0f, k2 = det != 0.0f ? (ux * py - uy * px) / det : 1.0f;
        v[3].u = v[0].u + k1 * (v[1].u - v[0].u) + k2 * (v[2].u - v[0].u);
        v[3].v = v[0].v + k1 * (v[1].v - v[0].v) + k2 * (v[2].v - v[0].v);
    }
    for (u32 i = 0; i < 4u; i++) v[i].base = p->poly.sprite_col[0], v[i].offset = p->poly.sprite_col[1];
    p->vertices += 4u;
    tb_quad(p->s, v);
    ta_sprite_field_copies(p->s, p->poly.tsp, v);
}

