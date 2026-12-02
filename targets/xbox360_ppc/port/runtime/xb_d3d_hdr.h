/* xb_d3d.c, the decoding of a header the kit did not make (one translation unit with it, for its state; here for the 400-line cap) */

/* A header no create of the kit's made: Too Human builds its device's own back buffer and depth surface (device +0x5fa0 on) and its front
 * buffer texture itself. The type is the low four bits of the first word (GetType, 827447d0): a texture (3) has its size in its fetch
 * constant's +0x24, width - 1 in bits 0..12 and height - 1 in 13..25, as Resolve (8275e9e0) reads it; a surface (4) at +0x24 too, width - 1
 * from bit 18 and height - 1 from bit 3, as Clear's 82765bc0 reads it */
static u32 header_decode(u32 guest, u32 *w, u32 *h)
{
    u32 type = rd32(guest) & 15, v = rd32(guest + 0x24);
    if (type == 3) { *w = (v & 0x1FFF) + 1; *h = ((v >> 13) & 0x1FFF) + 1; }
    else if (type == 4) { *w = ((v >> 18) & 0x3FFF) + 1; *h = ((v >> 3) & 0x7FFF) + 1; }
    else {   /* the header as it stands, for the fault seen in 3 of 20 runs (type 9, 2026-11-09) */
        port_log("d3d_resource: header %08x holds %08x %08x %08x %08x %08x %08x %08x %08x, +20 %08x %08x %08x %08x; %u resources made, targets %08x %08x depth %08x\n", guest, rd32(guest), rd32(guest + 4),
                 rd32(guest + 8), rd32(guest + 12), rd32(guest + 16), rd32(guest + 20), rd32(guest + 24), rd32(guest + 28), rd32(guest + 32), v, rd32(guest + 40), rd32(guest + 44), s_res_n, s_target[0],
                 s_target[1], s_depth);
        xb_stop("d3d_resource", "a header the kit did not make, of a type it has no case for", type);
    }
    return type;
}
