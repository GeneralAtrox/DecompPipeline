/* DXT blocks smaller than a host BC texture, decoded to their logical dimensions. */
static void bc_color(const u8 *p, u8 color[4])
{
    u32 v = (u32)p[0] | (u32)p[1] << 8;
    color[0] = (u8)expand(v >> 11, 5);
    color[1] = (u8)expand(v >> 5 & 63u, 6);
    color[2] = (u8)expand(v & 31u, 5);
    color[3] = 255;
}

static void bc_block(const u8 *block, u32 dxt, u8 *out, u32 pitch, u32 w, u32 h)
{
    const u8 *c = block + (dxt == 1u ? 0u : 8u);
    u32 c0 = (u32)c[0] | (u32)c[1] << 8, c1 = (u32)c[2] | (u32)c[3] << 8;
    u8 color[4][4] = {{0}}, alpha[8] = {block[0], block[1], 0, 0, 0, 0, 0, 255};
    u64 alpha_bits = 0;
    bc_color(c, color[0]);
    bc_color(c + 2, color[1]);
    for (u32 k = 0; k < 4u; ++k) {
        if (dxt != 1u || c0 > c1) {
            color[2][k] = (u8)((2u * color[0][k] + color[1][k]) / 3u);
            color[3][k] = (u8)((color[0][k] + 2u * color[1][k]) / 3u);
        } else {
            color[2][k] = (u8)((color[0][k] + color[1][k]) / 2u);
        }
    }
    if (dxt == 5u) {
        u32 steps = alpha[0] > alpha[1] ? 7u : 5u;
        for (u32 i = 1; i < steps; ++i)
            alpha[i + 1u] = (u8)(((steps - i) * alpha[0] + i * alpha[1]) / steps);
        for (u32 i = 0; i < 6u; ++i) alpha_bits |= (u64)block[2u + i] << (8u * i);
    }
    for (u32 y = 0; y < h; ++y) {
        for (u32 x = 0; x < w; ++x) {
            u32 i = y * 4u + x;
            u8 *pixel = out + y * pitch + x * 4u;
            memcpy(pixel, color[(c[4u + y] >> (2u * x)) & 3u], 4);
            if (dxt == 3u) pixel[3] = (u8)(((block[i / 2u] >> ((i & 1u) * 4u)) & 15u) * 17u);
            if (dxt == 5u) pixel[3] = alpha[(alpha_bits >> (3u * i)) & 7u];
        }
    }
}
