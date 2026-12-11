/* The kernel's Xc* crypto exports the titles reach: SHA-1 (XcSHAInit/Update/Final) and HMAC-SHA1 (XcHMAC). XAPI's save
 * signatures (XCalculateSignature*) hash through these, so they give the real digests. The SHA context is the title's
 * own buffer (XC_SERVICE_SHA_CONTEXT_SIZE, 116 bytes): five state words, the byte count (64-bit), 64 bytes pending.
 *
 * Nearest existing: none in the kits; FIPS 180-4's SHA-1 and RFC 2104's HMAC, written here. */
#include <string.h>
#include "xbp.h"
#include "base.h"

typedef struct Sha {
    u32 h[5];
    u64 n;
    u8 buf[64];
} Sha;

static u32 rol(u32 x, u32 k) { return x << k | x >> (32u - k); }

static void block(Sha *s, const u8 *p)
{
    u32 w[80], a = s->h[0], b = s->h[1], c = s->h[2], d = s->h[3], e = s->h[4];
    for (u32 i = 0; i < 16u; i++) w[i] = (u32)p[4 * i] << 24 | (u32)p[4 * i + 1] << 16 | (u32)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (u32 i = 16; i < 80u; i++) w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    for (u32 i = 0; i < 80u; i++) {
        u32 f, k, t;
        if (i < 20u) f = (b & c) | (~b & d), k = 0x5A827999u;
        else if (i < 40u) f = b ^ c ^ d, k = 0x6ED9EBA1u;
        else if (i < 60u) f = (b & c) | (b & d) | (c & d), k = 0x8F1BBCDCu;
        else f = b ^ c ^ d, k = 0xCA62C1D6u;
        t = rol(a, 5) + f + e + k + w[i];
        e = d, d = c, c = rol(b, 30), b = a, a = t;
    }
    s->h[0] += a, s->h[1] += b, s->h[2] += c, s->h[3] += d, s->h[4] += e;
}

static void sha_init(Sha *s)
{
    static const u32 h0[5] = {0x67452301u, 0xEFCDAB89u, 0x98BADCFEu, 0x10325476u, 0xC3D2E1F0u};
    memset(s, 0, sizeof *s);
    memcpy(s->h, h0, sizeof h0);
}

static void sha_update(Sha *s, const u8 *p, u32 n)
{
    while (n) {
        u32 at = (u32)(s->n & 63u), take = 64u - at < n ? 64u - at : n;
        memcpy(s->buf + at, p, take);
        s->n += take, p += take, n -= take;
        if (((u32)s->n & 63u) == 0) block(s, s->buf);
    }
}

static void sha_final(Sha *s, u8 out[20])
{
    u64 bits = s->n * 8u;
    u8 pad[72] = {0x80}, len[8];
    u32 at = (u32)(s->n & 63u), np = at < 56u ? 56u - at : 120u - at;
    for (u32 i = 0; i < 8u; i++) len[i] = (u8)(bits >> (56u - 8u * i));
    sha_update(s, pad, np);
    sha_update(s, len, 8);
    for (u32 i = 0; i < 20u; i++) out[i] = (u8)(s->h[i / 4u] >> (24u - 8u * (i % 4u)));
}

/* the guest context <-> Sha (fixed little-endian layout: h[5], n, buf) */
static void load(u32 g, Sha *s)
{
    for (u32 i = 0; i < 5u; i++) s->h[i] = rd32(g + 4u * i);
    s->n = (u64)rd32(g + 20u) | (u64)rd32(g + 24u) << 32;
    for (u32 i = 0; i < 64u; i++) s->buf[i] = (u8)rd8(g + 28u + i);
}

static void store(u32 g, const Sha *s)
{
    for (u32 i = 0; i < 5u; i++) wr32(g + 4u * i, s->h[i]);
    wr32(g + 20u, (u32)s->n), wr32(g + 24u, (u32)(s->n >> 32));
    for (u32 i = 0; i < 64u; i++) wr8(g + 28u + i, s->buf[i]);
}

static void update_guest(Sha *s, u32 at, u32 n)
{
    u8 tmp[512];
    while (n) {
        u32 k = n < sizeof tmp ? n : (u32)sizeof tmp;
        for (u32 i = 0; i < k; i++) tmp[i] = (u8)rd8(at + i);
        sha_update(s, tmp, k);
        at += k, n -= k;
    }
}

static u32 k_sha_init(XbCpu *c) /* XcSHAInit(ctx) */
{
    Sha s;
    sha_init(&s);
    store(KARG(0), &s);
    return 0;
}

static u32 k_sha_update(XbCpu *c) /* XcSHAUpdate(ctx, input, length) */
{
    Sha s;
    load(KARG(0), &s);
    update_guest(&s, KARG(1), KARG(2));
    store(KARG(0), &s);
    return 0;
}

static u32 k_sha_final(XbCpu *c) /* XcSHAFinal(ctx, digest[20]) */
{
    Sha s;
    u8 d[20];
    load(KARG(0), &s);
    sha_final(&s, d);
    store(KARG(0), &s);
    for (u32 i = 0; i < 20u; i++) wr8(KARG(1) + i, d[i]);
    return 0;
}

/* XcHMAC(key, key_len, data, data_len, data2, data2_len, digest[20]): HMAC-SHA1 over data then data2; the kernel uses
 * at most 64 key bytes */
static u32 k_hmac(XbCpu *c)
{
    u8 k[64] = {0}, pad[64], inner[20], d[20];
    u32 kn = KARG(1) < 64u ? KARG(1) : 64u;
    Sha s;
    for (u32 i = 0; i < kn; i++) k[i] = (u8)rd8(KARG(0) + i);
    for (u32 i = 0; i < 64u; i++) pad[i] = k[i] ^ 0x36u;
    sha_init(&s);
    sha_update(&s, pad, 64);
    if (KARG(2)) update_guest(&s, KARG(2), KARG(3));
    if (KARG(4)) update_guest(&s, KARG(4), KARG(5));
    sha_final(&s, inner);
    for (u32 i = 0; i < 64u; i++) pad[i] = k[i] ^ 0x5Cu;
    sha_init(&s);
    sha_update(&s, pad, 64);
    sha_update(&s, inner, 20);
    sha_final(&s, d);
    for (u32 i = 0; i < 20u; i++) wr8(KARG(6) + i, d[i]);
    return 0;
}

void xbp_kxc_register(void)
{
    xbp_k_set(335, k_sha_init), xbp_k_set(336, k_sha_update), xbp_k_set(337, k_sha_final), xbp_k_set(340, k_hmac);
}
