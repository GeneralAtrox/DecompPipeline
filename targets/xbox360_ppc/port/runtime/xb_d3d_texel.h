/* Texel unpacking and fetch-constant swizzles shared by the reference, fast and volume decoders. */
typedef struct { u32 sh[4], mk[4], kc[4]; int ident; } XbSwz;

static void swz_init(XbSwz *t, u32 swz)
{
    u32 m;
    for (m = 0; m < 4; m++) {   /* 0..3 a component, 5 one, else zero: (c >> sh & mk) | kc */
        u32 sel = (swz >> (3 * m)) & 7;
        t->sh[m] = sel < 4 ? 8 * sel : 0;
        t->mk[m] = sel < 4 ? 255u : 0;
        t->kc[m] = sel == 5 ? 255u : 0;
    }
    t->ident = (swz & 0xfffu) == 0x688u;
}

static __forceinline u32 swz_apply(const XbSwz *t, u32 c)
{
    if (t->ident) return c;
    return (((c >> t->sh[0]) & t->mk[0]) | t->kc[0]) | ((((c >> t->sh[1]) & t->mk[1]) | t->kc[1]) << 8)
         | ((((c >> t->sh[2]) & t->mk[2]) | t->kc[2]) << 16) | ((((c >> t->sh[3]) & t->mk[3]) | t->kc[3]) << 24);
}

/* gpu_word of a raw little-endian word, the order e a constant */
static __forceinline u32 gw(u32 raw, const u32 e)
{
    return e == 0 ? raw : e == 1 ? (_byteswap_ulong(raw) >> 16) | (_byteswap_ulong(raw) << 16) : e == 3 ? (raw >> 16) | (raw << 16) : _byteswap_ulong(raw);
}

static __forceinline u32 raw_at(u32 a) { return *(const u32 *)(tc_base + a); }

/* One non-block texel at address at, as decode_image_ref's c[0]. Byte k of gpu_word(at & ~3) is the memory byte at ^ xm (xm 0, 1, 3, 2 for orders
 * 0, 1, 2, 3), so a byte or a halfword is read where it lies, with no word read and shift */
static __forceinline u32 texel_word(u32 bpb, u32 at, const u32 e)
{
    const u32 xm = e == 0 ? 0u : e == 1 ? 1u : e == 2 ? 3u : 2u;
    if (bpb == 1) return (u32)tc_base[at ^ xm];
    if (bpb == 2) {
        u32 v = *(const unsigned short *)(tc_base + (at ^ (xm & 2u)));
        return xm & 1u ? ((v & 255u) << 8) | (v >> 8) : v;
    }
    return gw(raw_at(at), e);
}

static __forceinline u32 texel_c(u32 fmt, u32 bpb, u32 at, const u32 e)
{
    u32 v = texel_word(bpb, at, e);
    if (bpb == 1) return v * 0x01010101u;
    if (bpb == 2)
        return fmt == 4 ? rgb565(v) | 0xff000000u
             : fmt == 3 ? ((v & 31) * 255 / 31) | (((v >> 5) & 31) * 255 / 31) << 8 | (((v >> 10) & 31) * 255 / 31) << 16 | (v >> 15 ? 0xff000000u : 0)
             : fmt == 15 ? (v & 15) * 17 | ((v >> 4) & 15) * 17 << 8 | ((v >> 8) & 15) * 17 << 16 | (v >> 12) * 17 << 24
             : (v & 255) | ((v >> 8) & 255) << 8 | 0xff000000u;
    return fmt == 7 ? ((v & 1023) >> 2) | (((v >> 10) & 1023) >> 2) << 8 | (((v >> 20) & 1023) >> 2) << 16 | (v >> 30) * 85 << 24 : v;
}

/* Decode at the native component width, before the host filters. Swizzle constants have no sign mode. */
static void texel_float(float out[4], u32 word, u32 widths, u32 swz, u32 signed_lanes)
{
    u32 shift[4], offset = 0;
    for (unsigned i = 0; i < 4; ++i) {
        shift[i] = offset;
        offset += (widths >> (i * 4u)) & 15u;
    }
    for (unsigned i = 0; i < 4; ++i) {
        u32 sel = (swz >> (i * 3u)) & 7u;
        if (sel >= 4) {
            out[i] = sel == 5 ? 1.0f : 0.0f;
            continue;
        }
        u32 width = (widths >> (sel * 4u)) & 15u, sign = 1u << (width - 1u), mask = 2u * sign - 1u;
        u32 raw = (word >> shift[sel]) & mask;
        if (signed_lanes & (1u << i)) {
            int value = (int)(raw ^ sign) - (int)sign;
            out[i] = value == -(int)sign ? -1.0f
                   : sign == 1u ? 0.0f : (float)value / (float)(sign - 1u);
        } else out[i] = (float)raw / (float)mask;
    }
}

static void texel_signed(float out[4], u32 fmt, u32 bpb, u32 at, u32 endian, u32 swz, u32 signed_lanes)
{
    u32 v = texel_word(bpb, at, endian), widths = 0x8888u;
    switch (fmt) {
    case 2: v *= 0x01010101u; break;
    case 3: widths = 0x1555u; break;
    case 4: v = (v >> 11) | (v & 0x7e0u) | ((v & 31u) << 11) | (1u << 16); widths = 0x1565u; break;
    case 7: widths = 0x2aaau; break;
    case 10: v |= 0xff000000u; break;
    case 15: widths = 0x4444u; break;
    }
    texel_float(out, v, widths, swz, signed_lanes);
}

static u64 texture_view_key(u32 key, u32 fmt, u32 endian, u32 swz, u32 signed_lanes)
{
    return signed_lanes ? key | XB_FETCH_SIGNED | ((u64)(swz | signed_lanes << 12 | endian << 16 | fmt << 18) << 33) : key;
}

