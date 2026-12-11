/* TA parameter decoding shared by the list walk and the parameter handlers. */
#ifndef PVR_TA_PARSE_H
#define PVR_TA_PARSE_H

#include "pvr_int.h"

#define PARA_END 0u
#define PARA_CLIP 1u
#define PARA_OBJ_LIST_SET 2u
#define PARA_POLY 4u
#define PARA_SPRITE 5u
#define PARA_VERTEX 7u
#define PCW_END_OF_STRIP (1u << 28)
#define PCW_CLIP_SHIFT 16
#define PCW_SHADOW (1u << 7)
#define PCW_VOLUME (1u << 6)
#define PCW_COL_SHIFT 4
#define PCW_TEXTURE (1u << 3)
#define PCW_OFFSET (1u << 2)
#define PCW_GOURAUD (1u << 1)
#define PCW_UV16 1u
#define ISP_FROM_PCW 0x03c00000u /* the ISP word's texture, offset, Gouraud and 16-bit UV bits (25..22) */
#define CLIP_INSIDE 2u
#define CLIP_OUTSIDE 3u
#define TILE 32u
#define SLOT_WORDS 8u
#define SPRITE_TYPE 15u
#define MODVOL_TYPE 17u
#define STATS_EVERY 600u
#define NO_TCW 0xffffffffu

typedef struct Poly {
    u32 pcw, isp, tsp, tcw, vtype, flags;
    f32 face[2][4]; /* intensity polygons: the face base and offset colours, a r g b */
    u32 sprite_col[2];
} Poly;

typedef struct Parse {
    PvrScene *s;
    u32 list;
    Poly poly;
    int have_poly;
    u32 textured_tcw, textured_tsp; /* the last polygon, if textured; else NO_TCW */
    u32 rim;                        /* pvr_pack_rim for this polygon */
    u16 tile_clip[4], clip[4];
    u32 headers, vertices;
    int odd; /* a stray vertex or an unknown parameter: --ta-dump odd writes the scene */
} Parse;

void ta_poly_header(Parse *p, const u32 *w, int sprite);
void ta_volume_triangle(Parse *p, const u32 *w);
void ta_polygon_vertex(Parse *p, const u32 *w);
void ta_sprite(Parse *p, const u32 *w);

#endif
