/* 3D textures for xb_d3d_tex.h's fetch_texture: a fetch constant whose word 5 dimension is 2. Their size is 11, 11 and 10 bits of word 2 (width,
 * height, depth, each less one), not the 13 and 13 of a 2D texture. Before 2026-12-09 they had no case and their slot sampled nothing: Full Auto's
 * cloud volume (slot 10, DXT5 64x64x4, tiled, "format 20, dimension 2, 6208x1552 has no case") left the sky's band before a race dark.
 * Decoded into one host Texture3D (xb_gpu_vol.h); the converted shader declares a Texture3D for that constant (tools/shader_convert.py).
 * XB_TEX_3D=0 leaves them unbound, as before */
static int tex3d_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_TEX_3D"); on = !(e && e[0] == '0'); }
    return on;
}

/* The byte offset of block (x, y, z) in a tiled volume whose rows hold pitch blocks and whose slices hold height block rows (both multiples of 32),
 * 2^lb bytes a block: 32 x 16 x 4 macro tiles, banks alternating every 8 rows and every 4 slices (the 3D layout as Xenia's texture_address.h
 * Tiled3D describes it, BSD-3-Clause, see data/NOTICE-xenia.txt; written here from that description) */
static u32 tiled3d_byte(u32 x, u32 y, u32 z, u32 pitch, u32 height, u32 lb)
{
    u32 outer = ((((z >> 2) * (height >> 4) + (y >> 4)) * (pitch >> 5)) + (x >> 5)) << 7;
    u32 inner = ((z & 3u) << 5) | (((y >> 1) & 3u) << 3) | (x & 7u);
    u32 oi = (outer | inner) << lb;
    u32 bank = ((y >> 3) ^ (z >> 2)) & 1u, pipe = ((x >> 3) & 3u) ^ (bank << 1);
    return ((y & 1u) << 4) | (pipe << 6) | (bank << 11) | (oi & 15u) | (((oi >> 4) & 1u) << 5) | (((oi >> 5) & 7u) << 8) | ((oi >> 8) << 12);
}

/* The 16 texels of the compressed block at at (formats 18, 19, 20 and 49), as decode_core reads them */
static void tex3d_block(u32 fmt, u32 bpb, u32 at, u32 e, u32 c[16])
{
    u32 a[16], m, w0 = gw(raw_at(at), e), w1 = gw(raw_at(at + 4), e), w2 = 0, w3 = 0;
    if (bpb == 16) w2 = gw(raw_at(at + 8), e), w3 = gw(raw_at(at + 12), e);
    if (fmt == 18) { dxt_colours(w0, w1, (w0 & 0xffff) <= (w0 >> 16), c); return; }
    if (fmt == 49) {
        dxt_alpha(w0, w1, a);
        dxt_alpha(w2, w3, c);
        for (m = 0; m < 16; m++) c[m] = a[m] | c[m] << 8 | 0xff000000u;
        return;
    }
    dxt_colours(w2, w3, 0, c);
    if (fmt == 19) for (m = 0; m < 16; m++) a[m] = (((m >> 3) ? w1 : w0) >> (4 * (m & 7)) & 15) * 17;
    else dxt_alpha(w0, w1, a);
    for (m = 0; m < 16; m++) c[m] = (c[m] & 0xffffff) | a[m] << 24;
}

/* Every slice into rgba, slice after slice of w x h. pb: a row's blocks, hb: a slice's block rows */
static void tex3d_decode(u32 *rgba, u32 base, u32 w, u32 h, u32 d, u32 pb, u32 hb, u32 tiled, u32 fmt, u32 e, u32 swz, u32 bw, u32 bpb, u32 signed_lanes)
{
    XbSwz t;
    u32 x, y, z, m, lb = bpb == 1 ? 0 : bpb == 2 ? 1 : bpb == 4 ? 2 : bpb == 8 ? 3 : 4, c[16];
    swz_init(&t, swz);
    for (z = 0; z < d; z++) {
        u32 *slice = rgba + (size_t)z * w * h * (signed_lanes ? 4u : 1u);
        for (y = 0; y < (h + bw - 1) / bw; y++)
            for (x = 0; x < (w + bw - 1) / bw; x++) {
                u32 at = base + (tiled ? tiled3d_byte(x, y, z, pb, hb, lb) : ((z * hb + y) * pb + x) * bpb);
                if (bw == 1) {
                    if (signed_lanes) texel_signed((float *)slice + 4 * ((size_t)y * w + x), fmt, bpb, at, e, swz, signed_lanes);
                    else slice[(size_t)y * w + x] = swz_apply(&t, texel_c(fmt, bpb, at, e));
                    continue;
                }
                tex3d_block(fmt, bpb, at, e, c);
                for (m = 0; m < 16; m++) {
                    u32 tx = x * 4 + (m & 3), ty = y * 4 + (m >> 2);
                    if (tx >= w || ty >= h) continue;
                    if (signed_lanes) texel_float((float *)slice + 4 * ((size_t)ty * w + tx), c[m], 0x8888u, swz, signed_lanes);
                    else slice[(size_t)ty * w + tx] = swz_apply(&t, c[m]);
                }
            }
    }
}

/* The host copy of the 3D texture in fetch slot i, decoded again when its memory changed; 0 when it has no case */
static XbHostTex *fetch_volume(unsigned i, u32 f0, u32 f1, u32 f2, u32 f3, u32 fmt, u32 bw, u32 bpb, u32 signed_lanes)
{
    static struct { u64 key; unsigned long long sum; } seen[256];
    static unsigned said, said_no;
    u32 w = (f2 & 0x7ffu) + 1, h = ((f2 >> 11) & 0x7ffu) + 1, d = ((f2 >> 22) & 0x3ffu) + 1;
    u32 endian = (f1 >> 6) & 3, base = (f1 & ~0xfffu) | 0x20000000u, tiled = f0 >> 31, pitch = ((f0 >> 22) & 0x1ff) << 5, swz = (f3 >> 1) & 0xfff;
    u32 pb, hb, k, pixel_bytes = signed_lanes ? 16u : 4u;
    u64 key;
    unsigned long long sum = 0;
    size_t bytes;
    u32 *rgba;
    XbHostTex *t;
    if (!bpb || (size_t)w * h * d > (1u << 24)) {
        if (said_no++ < 4) port_log("d3d texture in fetch slot %u: 3D format %u, %ux%ux%u has no case (%08x %08x %08x %08x)\n", i, fmt, w, h, d, f0, f1, f2, f3);
        return 0;
    }
    if (pitch < w) pitch = (w + 31) & ~31u;
    pb = tiled ? ((pitch / bw + 31) & ~31u) : pitch / bw;
    hb = ((h + bw - 1) / bw + 31) & ~31u;   /* a slice's rows: 32-row aligned, tiled or not; slices in fours */
    bytes = (size_t)pb * hb * ((d + 3) & ~3u) * bpb;
    key = (f1 & ~0xfffu) | ((fmt * 0x9e5u + w * 0x2b3u + h * 0x47u + d * 0x6dbu + 0x3c3u) & 0xfffu);
    key = texture_view_key((u32)key, fmt, endian, swz, signed_lanes);
    t = xb_gpu_tex_volume(key, w, h, d);
    if (!t) return 0;
    if (bytes < 0x10000000u && guest_readable(base, (u32)bytes)) sum = data_hash(base, bytes);
    k = (((u32)key ^ (u32)(key >> 32)) * 2654435761u) >> 24;
    if (sum && seen[k].key == key && seen[k].sum == sum) { s_tex_same++; return t; }
    if (!(rgba = (u32 *)malloc((size_t)w * h * d * pixel_bytes))) return 0;
    seen[k].key = key, seen[k].sum = sum;
    s_tex_decodes++;
    s_tex_texels += (LONG64)w * h * d;
    tex3d_decode(rgba, base, w, h, d, pb, hb, tiled, fmt, endian, swz, bw, bpb, signed_lanes);
    xb_gpu_upload(t, rgba, w * pixel_bytes);
    free(rgba);
    if (said++ < 8) port_log("d3d texture in fetch slot %u: 3D %ux%ux%u format %u%s, byte order %u, at %08x, swizzle %03x\n", i, w, h, d, fmt, tiled ? " tiled" : "", endian, base, swz);
    return t;
}
