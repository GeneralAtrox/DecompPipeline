/* XDK 3529 adaptive quads read their four edge factors from the index buffer.
 * Continuous triangles use the bound indices as three control points. */
static float quad_factor(u32 at, unsigned endian, float lo, float hi)
{
    u32 word = rd32r(at);
    if (endian == 1u) word = ((word & 0xff00ffu) << 8) | ((word >> 8) & 0xff00ffu);
    if (endian == 2u) word = _byteswap_ulong(word);
    if (endian == 3u) word = (word << 16) | (word >> 16);
    float factor;
    memcpy(&factor, &word, sizeof factor);
    return fminf(hi, fmaxf(lo, factor + 1.0f));
}

static void patch_fetch(u32 code, unsigned first, unsigned count, unsigned row_stride,
                        const float *patch_rows, float *rows, int quad)
{
    const u32 w0 = rd32(code), w1 = rd32(code + 4), w2 = rd32(code + 8);
    unsigned slot = 3u * ((w0 >> 20) & 31u) + ((w0 >> 25) & 3u);
    unsigned lane = w0 >> 30;
    if (slot > 95u || (w0 & 0xfffu) != (quad ? 0u : 32u) || lane > (quad ? 0u : 2u))
        xb_stop("d3d_tess", "vertex fetch does not use a patch input index", w0);
    const u32 fetch = rd32(s_fetch_dev + XB_VERTEX_FETCH(95u - slot));
    const u32 base = (fetch & 0x1ffffffcu) | 0x20000000u;
    const int offset = ((int)(w2 << 1) >> 9) * 4;
    const unsigned stride = (w2 & 255u) * 4;
    const u32 swizzle = w1 & 0xfffu;
    for (unsigned i = 0; i < count; ++i) {
        const size_t row_at = (size_t)i * row_stride * 4u;
        u32 index = quad ? (first + i) & 0xffffffu : (u32)patch_rows[row_at + 4u + lane];
        s64 address = (s64)base + (s64)stride * index + offset;
        float value[4] = {0, 0, 0, 1};
        if ((fetch & 3u) == 3u && address >= 0x20000000 && address + 16 <= 0x40000000 &&
            guest_readable((u32)address, 16) && !fetch_adjusted((u32)address, w1, value))
            xb_stop("d3d_tess", "unhandled patch vertex fetch format", w1);
        float *row = rows + row_at;
        for (unsigned c = 0; c < 4; ++c) {
            unsigned select = (swizzle >> (c * 3u)) & 7u;
            row[c] = select < 4u ? value[select] : select == 5u ? 1.0f : 0.0f;
        }
    }
}

static void draw_patches_3529(u32 dev, const TcArgs *a, int quad)
{
    static unsigned reported;
    const unsigned first = (u32)a->r[2], start = (u32)a->r[3], items = (u32)a->r[4];
    const unsigned count = quad ? items : items / 3;
    const XbShader *vs = xb_shader_find(s_vs_container);
    const u32 ib = rd32(dev + 0x2f84u);
    if (!count || xb_gpu_draw_nothing()) return;
    const u32 code = s_patched_fetch_code ? s_patched_fetch_code : s_bound_vs ? rd32(s_bound_vs + 0x20) : 0;
    if (!ib || !vs || !vs->n_inputs || !code)
        xb_stop("d3d_tess", "patch draw requires an index buffer and vertex program", s_vs_container);
    const u32 head = rd32(ib);
    const u32 base = (rd32(ib + HDR_BUF_DATA) & 0x1ffffffcu) | 0x20000000u;
    const unsigned size = rd32(ib + HDR_BUF_DATA + 4);
    const unsigned wide = quad || (head >> 31);
    const unsigned index_bytes = wide ? 4 : 2;
    const unsigned patch_bytes = quad ? 16 : 3 * index_bytes;
    const u64 begin = (u64)start * index_bytes, end = begin + (u64)count * patch_bytes;
    if (base + end > 0x40000000ull || !guest_readable(base + (u32)begin, count * patch_bytes))
        xb_stop("d3d_tess", "patch indices or factors are outside committed physical memory", ib);
    if (end > size && reported < 8)
        port_log("d3d tessellation: %u bytes from offset %llu in %u-byte index buffer %08x\n",
                 count * patch_bytes, (unsigned long long)begin, size, ib);

    const float lo = fminf(64.0f, fmaxf(2.0f, rdf32(dev + 0x2900u) + 1.0f));
    const float hi = fmaxf(lo, fminf(64.0f, rdf32(dev + 0x28fcu) + 1.0f));
    const unsigned header = quad ? 1 : 2;
    const unsigned stride = vs->n_inputs + header;
    if ((u64)count * stride * 16u > (128u << 20))
        xb_stop("d3d_tess", "patch rows exceed 128 MB", count);
    float *rows = vtx_out(count, stride, 0);
    for (unsigned i = 0; i < count; ++i) {
        float *row = rows + (size_t)i * stride * 4;
        u32 at = base + (u32)begin + i * patch_bytes;
        if (quad) {
            for (unsigned edge = 0; edge < 4; ++edge)
                row[edge] = quad_factor(at + edge * 4u, (head >> 29) & 3u, lo, hi);
        } else {
            row[0] = row[1] = row[2] = row[3] = hi;
            for (unsigned corner = 0; corner < 3; ++corner)
                row[4 + corner] = (float)((first + draw_index_at(at, corner, wide)) & 0xffffffu);
            row[7] = 0.0f;
        }
    }
    for (unsigned k = 0; k < vs->n_inputs; ++k)
        patch_fetch(code + vs->fetch[k] - 1, first, count, stride, rows, rows + 4u * (k + header), quad);

    if (reported++ < 8) {
        float min_factor = 64.0f, max_factor = 0.0f;
        for (unsigned i = 0; i < count; ++i)
            for (unsigned edge = 0; edge < (quad ? 4u : 3u); ++edge) {
                float factor = rows[(size_t)i * stride * 4 + edge];
                min_factor = fminf(min_factor, factor);
                max_factor = fmaxf(max_factor, factor);
            }
        port_log("d3d %s: %u patches at %u, index buffer %08x, edge range %g..%g\n",
                 quad ? "adaptive quad" : "continuous triangle", count, first,
                 base + (u32)begin, min_factor, max_factor);
    }
    textures_for_draw(vs);
    draw_constants(vs);
    mark_draw();
    xb_gpu_draw_patches(quad ? 18u : 17u, first, count, stride, rows);
    stage_dump("after_draw", s_target[0], 0);
}
