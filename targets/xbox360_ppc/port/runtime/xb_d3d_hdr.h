/* xb_d3d.c, the decoding of a header the kit did not make (one translation unit with it, for its state; here for the 400-line cap) */

/* A header no create of the kit's made: Too Human builds its device's own back buffer and depth surface (device +0x5fa0 on) and its front
 * buffer texture itself. The type is the low four bits of the first word (GetType, 827447d0): a texture (3) has its size in its fetch
 * constant's +0x24, width - 1 in bits 0..12 and height - 1 in 13..25, as Resolve (8275e9e0) reads it; a surface (4) at +0x24 too, width - 1
 * from bit 18 and height - 1 from bit 3, as Clear's 82765bc0 reads it */
/* XB_D3D_HEADERS_2417 (xb_game.h): the headers of older XDK builds (Full Auto, 2417), where the type is in bits 16..18 of the first word (its low 16 bits
 * are the count: 01030001 a texture held once) and the fetch constant starts at +0x10, so a texture's size word is +0x18 (Resolve, 82142490, reads it
 * there), and a surface of a texture's level (8213aa70) carries its texture's at +0x18 too (21010c40, 64x64, under 21010c00). The low four bits being the
 * count, the build cannot be told from the header: the game folder says which */
#ifdef XB_D3D_HEADERS_2417
#define HDR_TYPE(w0) (((w0) >> 16) & 7u)
#define HDR_SIZE 0x18u
#define HDR_BASE 0x14u       /* a texture's fetch constant word 1 (format, base address): +0x10 + 4 */
#define HDR_BUF_DATA 0x0cu   /* a vertex or index buffer's fetch words: data | 3 at +0xc, size | 2 at +0x10 (DrawIndexedVertices 82315500 reads +0xc) */
#else
#define HDR_TYPE(w0) ((w0) & 15u)
#define HDR_SIZE 0x24u
#define HDR_BASE 0x20u       /* a texture's fetch constant word 1 (format, base address), as Resolve and Swap read it */
#define HDR_BUF_DATA 0x18u   /* Too Human's: the data at +0x18, its size at +0x1c (DrawIndexedVertices 829fcfc0) */
#endif

static u32 header_decode(u32 guest, u32 *w, u32 *h)
{
    u32 type = HDR_TYPE(rd32(guest)), v = rd32(guest + HDR_SIZE);
#ifdef XB_D3D_HEADERS_2417
    int old = 1;
#else
    int old = 0;
#endif
    if (type == 3 || (old && type == 4)) { *w = (v & 0x1FFF) + 1; *h = ((v >> 13) & 0x1FFF) + 1; }
    else if (type == 4) { *w = ((v >> 18) & 0x3FFF) + 1; *h = ((v >> 3) & 0x7FFF) + 1; }
    else {   /* the header as it stands, for the fault seen in 3 of 20 runs (type 9, 2026-11-09) */
        port_log("d3d_resource: header %08x holds %08x %08x %08x %08x %08x %08x %08x %08x, +20 %08x %08x %08x %08x; %u resources made, targets %08x %08x depth %08x\n", guest, rd32(guest), rd32(guest + 4),
                 rd32(guest + 8), rd32(guest + 12), rd32(guest + 16), rd32(guest + 20), rd32(guest + 24), rd32(guest + 28), rd32(guest + 32), v, rd32(guest + 40), rd32(guest + 44), s_res_n, s_target[0],
                 s_target[1], s_depth);
        xb_stop("d3d_resource", "a header the kit did not make, of a type it has no case for", type);
    }
    return type;
}
