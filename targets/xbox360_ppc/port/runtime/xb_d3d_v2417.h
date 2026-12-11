/* xb_d3d.c, the per-draw conversion of a draw with a 2417 declaration (Full Auto; one translation unit with it). vtx_convert_old's 2417 branch asks,
 * for every element of every vertex, what the declaration means: its format through fetch_components' switch (a 16-bit float through ldexpf, an
 * 8-bit one through a division), and for another stream or a particle mesh's divisor, the stream's fetch constant from the device and whether that
 * one element is committed memory (stream_element, guest_readable). In Full Auto's race that was about 8.6 million vertices a frame window, and
 * fetch_components, vtx_convert_old and stream_element were a third of the render thread (2026-12-09). Here each element is planned once a draw:
 * its format, selects and source; another stream's base read once, with every element the draw reaches found committed in one ask. Half floats and
 * the 8-bit formats come from the tables vtx_convert_fast fills (half_value's and fetch_components' own expressions), every other format by the same
 * expression as fetch_components, so every row is the same bytes (XB_VTX_CHECK=1 compares them with vtx_convert_old). 0: the draw has something the
 * plan does not cover (no fetch constant, an element not committed, a format with no case), and the caller uses vtx_convert_old, which logs or stops */
#ifdef XB_D3D_HEADERS_2417
#pragma optimize("t", on)
typedef struct { u32 src, fmt, t, base, step, off; u32 sel[4]; } V7Plan;   /* src: 0 absent, 1 stream 0 at p, 2 by vertex number, 3 quotient, 4 remainder,
                                                                             * 5 stream 0 where the gather would copy it from */

static __forceinline float rd_f32(u32 at) { u32 x = rd32(at); float f; memcpy(&f, &x, 4); return f; }

static __forceinline void v7_decode(const V7Plan *e, u32 at, float c[4])   /* fetch_components for a planned format */
{
    u32 i, x;
    c[0] = c[1] = c[2] = 0.0f;
    c[3] = 1.0f;
    switch (e->fmt) {
    case 36: c[0] = rd_f32(at); return;
    case 37: c[0] = rd_f32(at), c[1] = rd_f32(at + 4); return;
    case 57: c[0] = rd_f32(at), c[1] = rd_f32(at + 4), c[2] = rd_f32(at + 8); return;
    case 38: c[0] = rd_f32(at), c[1] = rd_f32(at + 4), c[2] = rd_f32(at + 8), c[3] = rd_f32(at + 12); return;
    case 31: x = rd32(at); c[0] = s_vx_half[x & 0xffffu], c[1] = s_vx_half[x >> 16]; return;
    case 32:
        x = rd32(at); c[0] = s_vx_half[x & 0xffffu], c[1] = s_vx_half[x >> 16];
        x = rd32(at + 4); c[2] = s_vx_half[x & 0xffffu], c[3] = s_vx_half[x >> 16];
        return;
    case 25: case 26:
        for (i = 0; i < (e->fmt == 25 ? 2u : 4u); i++) {
            x = rd32(at + 4 * (i >> 1)) >> (16 * (i & 1)) & 0xffffu;
            c[i] = (e->t & 1u) ? (float)(short)x : (float)x;
            if (!(e->t & 2u)) c[i] = (e->t & 1u) ? (c[i] < -32767.0f ? -1.0f : c[i] / 32767.0f) : c[i] / 65535.0f;
        }
        return;
    case 7: case 16: case 17: {   /* 2_10_10_10, 10_11_11, and 11_11_10 */
        static const unsigned widths[3][4] = {{10, 10, 10, 2}, {11, 11, 10, 0}, {10, 11, 11, 0}};
        const unsigned *width = widths[e->fmt == 7 ? 0 : e->fmt - 15];
        x = rd32(at);
        for (i = 0; i < 4 && width[i]; i++) {
            u32 sign = 1u << (width[i] - 1), mask = 2u * sign - 1u, v = x & mask;
            c[i] = (e->t & 1u) ? (float)((int)(v ^ sign) - (int)sign) : (float)v;
            if (!(e->t & 2u)) c[i] = (e->t & 1u) ? fmaxf(-1.0f, c[i] / (float)(sign - 1u)) : c[i] / (float)mask;
            x >>= width[i];
        }
        return;
    }
    default:   /* 6 */
        x = rd32(at);
        for (i = 0; i < 4; i++) c[i] = s_vx_byte[e->t][(x >> (8 * i)) & 255u];
        return;
    }
}

/* The lowest and highest vertex number of the draw, once */
static void v7_span(unsigned n, u32 *lo, u32 *hi)
{
    unsigned i;
    if (!s_vindex) { *lo = s_vfirst, *hi = s_vfirst + (n - 1u); return; }
    if (s_lazy.vok && s_lazy.vhi >= s_lazy.vlo) { *lo = s_lazy.vlo, *hi = s_lazy.vhi; return; }
    *lo = ~0u, *hi = 0;
    for (i = 0; i < n; i++) {
        if (s_vindex[i] < *lo) *lo = s_vindex[i];
        if (s_vindex[i] > *hi) *hi = s_vindex[i];
    }
}

static int vtx_convert_2417(const XbDecl *d, unsigned n, unsigned nat, u32 p, u32 stride, float *v)
{
    const XbShader *vs = xb_shader_find(s_vs_container);
    u32 divisor = vs ? vs->fetch_divisor : 0, quotient = vs ? vs->fetch_quotient : 0, lo = 0, hi = 0;
    V7Plan q[32];
    unsigned i, k, m, have_span = 0, direct = s_lazy.n != 0 && s_vindex && s_lazy.stride == stride;
    if (nat > 32 || !n) return 0;
    InitOnceExecuteOnce(&s_vx_once, vx_tables, 0, 0);
    for (k = 0; k < nat; k++) {
        V7Plan *e = &q[k];
        u32 type = d->el[k].type, stream = d->el[k].stream, swz = type >> 10, elo, ehi;
        unsigned long long a0, a1;
        e->off = d->el[k].offset;
        if (type == 0xffu) { e->src = 0; continue; }   /* an absent declaration semantic reads (0,0,0,1) */
        if (stream >= sizeof s_stream / sizeof s_stream[0]) return 0;   /* the old loop stops with its message */
        e->fmt = type & 0x3fu, e->t = (type >> 8) & 3u;
        switch (e->fmt) {
        case 36: case 37: case 38: case 57: case 31: case 32: case 25: case 26: case 7: case 16: case 17: case 6: break;
        default: return 0;   /* no case: the old loop stops with its message */
        }
        for (m = 0; m < 4; m++, swz >>= 3) {
            u32 sel = swz & 7u;
            if (sel < 4 && (type & 0xc0u) == 0x40u) sel ^= 1u;   /* the 2417 patcher's halfword order */
            e->sel[m] = sel;
        }
        if (!divisor && !stream) {
            static const unsigned char bytes[64] = {[6] = 4, [7] = 4, [16] = 4, [17] = 4, [25] = 4, [26] = 8, [31] = 4, [32] = 8, [36] = 4, [37] = 8, [38] = 16, [57] = 12};
            if (!p) return 0;   /* the old loop reads an element at 0 as absent */
            e->src = 1;
            if (e->off + bytes[e->fmt] > stride) direct = 0;   /* reads into the next gathered vertex: only the gathered block has those bytes */
            continue;
        }
        e->base = s_fetch_dev ? rd32(s_fetch_dev + 8u * (0xefu - stream)) & 0x1ffffffcu : 0;
        if (!e->base) return 0;   /* no fetch constant: the old loop, which logs it */
        e->base |= 0x20000000u, e->step = ((s_stream[stream].stride / 4u) & 255u) * 4u;
        if (!have_span) have_span = 1, v7_span(n, &lo, &hi);
        if (lo > hi) return 0;
        if (!divisor) e->src = 2, elo = lo, ehi = hi;
        else if (quotient & (1u << k)) e->src = 3, elo = lo / divisor, ehi = hi / divisor;
        else {
            e->src = 4;
            if (hi - lo + 1u >= divisor || lo / divisor != hi / divisor) elo = 0, ehi = divisor - 1u;
            else elo = lo % divisor, ehi = hi % divisor;
        }
        a0 = (unsigned long long)e->base + (unsigned long long)elo * e->step + e->off, a1 = (unsigned long long)e->base + (unsigned long long)ehi * e->step + e->off + 16u;
        if (a1 > 0x100000000ull || a1 - a0 > 0x4000000u || !guest_readable((u32)a0, (u32)(a1 - a0))) return 0;   /* one element not committed: the old loop logs it */
    }
    if (direct) {   /* an indexed draw's stream 0 read where the gather would copy it from (the same bytes), so the copy is skipped */
        for (k = 0; k < nat; k++)
            if (q[k].src == 1) q[k].src = 5, q[k].base = s_lazy.vb, q[k].step = stride;
    } else if (s_lazy.n) lazy_gather();   /* stream 0 is read from the gathered block, as the old loop does */
    for (k = 0; k < nat; k++) {
        const V7Plan *e = &q[k];
        float *o = v + (size_t)k * 4, f[4];
        if (e->src == 0) {
            for (i = 0; i < n; i++, o += (size_t)nat * 4) o[0] = o[1] = o[2] = 0.0f, o[3] = 1.0f;
            continue;
        }
        for (i = 0; i < n; i++, o += (size_t)nat * 4) {
            u32 vn = s_vindex ? s_vindex[i] : s_vfirst + i, at;
            switch (e->src) {
            case 1: at = p + i * stride + e->off; break;
            case 2: case 5: at = e->base + vn * e->step + e->off; break;
            case 3: at = e->base + (vn / divisor) * e->step + e->off; break;
            default: at = e->base + (vn % divisor) * e->step + e->off; break;
            }
            v7_decode(e, at, f);
            for (m = 0; m < 4; m++) o[m] = e->sel[m] < 4 ? f[e->sel[m]] : e->sel[m] == 5 ? 1.0f : 0.0f;
        }
    }
    return 1;
}

/* A 2417 draw's cache key with its other streams in it. vcache_key_fast hashes stream 0 (its bytes at the draw, or the indices and the vertices they
 * reach), the layout, the stride and the shader; a declaration that reads another stream was not kept at all (Full Auto's race: about 10 million of
 * its 12 million vertices a frame window, every one converted and uploaded again, 2026-12-09). Here each other stream adds its number, fetch constant
 * base and element size, and every byte of the vertices the draw reaches in it (lowest to highest vertex number, the furthest element and 16 bytes),
 * then the stream of every element and the vertex numbers themselves (as vcache_key_fast hashes them for an indexed fetch): every byte
 * vtx_convert_2417 reads. 0 (not kept, converted as before): a stream with no fetch constant or not committed, XB_VTX_OLD, a span over 16 MB */
static unsigned long long v7_key(unsigned long long h, const XbDecl *d, unsigned n, unsigned nat)
{
    u32 seen = 0, lo = 0, hi = 0, k, j, i;
    unsigned long long ix;
    int have_span = 0;
    for (k = 0; k < nat; k++) {
        u32 s = d->el[k].stream, base, step, maxoff = 0;
        unsigned long long a0, len;
        if (!s || d->el[k].type == 0xffu || (s < 32 && (seen >> s & 1u))) continue;
        if (vtx_old() || s >= sizeof s_stream / sizeof s_stream[0]) return 0;
        seen |= 1u << s;
        base = s_fetch_dev ? rd32(s_fetch_dev + 8u * (0xefu - s)) & 0x1ffffffcu : 0;
        if (!base) return 0;
        base |= 0x20000000u, step = ((s_stream[s].stride / 4u) & 255u) * 4u;
        for (j = k; j < nat; j++)
            if (d->el[j].stream == s && d->el[j].type != 0xffu && d->el[j].offset > maxoff) maxoff = d->el[j].offset;
        if (!have_span) {
            have_span = 1, v7_span(n, &lo, &hi);
            if (lo > hi) return 0;
        }
        a0 = (unsigned long long)base + (unsigned long long)lo * step, len = (unsigned long long)(hi - lo) * step + maxoff + 16u;
        if (a0 + len > 0x100000000ull || len > 0x1000000u || !guest_readable((u32)a0, (u32)len)) return 0;
        h = vc_mix(vc_mix(vc_mix(h, (unsigned long long)s << 32 | base), (unsigned long long)lo << 32 | step), vc_bytes((u32)a0, (u32)len));
    }
    if (!seen) return h;
    for (k = 0; k < nat; k++) h = vc_mix(h, (unsigned long long)d->el[k].stream << 32 | k);
    if (!s_vindex) ix = vc_mix(vc_mix(0x5d0f1a2b3c4d5e6full, s_vfirst), n);
    else if (s_lazy.vok && s_lazy.hash) ix = vc_mix(vc_mix(0x6e1f2a3b4c5d6e7full, s_lazy.hash), s_lazy.base);
    else
        for (ix = 0x84222325cbf29ce4ull, i = 0; i < n; i++) ix = vc_mix(ix, s_vindex[i]);
    return vc_mix(h, ix) | 1u;
}

/* The key of a particle mesh's draw (a shader with a fetch divisor), which was never kept: every element read from its stream's fetch constant at
 * the vertex number's quotient or remainder (vtx_convert_2417 src 3 and 4). Its own key, from nothing vcache_key_fast hashes: the layout, the
 * divisor and quotient mask, the shader, each element's base, size and every byte of the elements the draw reaches, then the vertex numbers. 0 as
 * v7_key */
static unsigned long long v7_key_div(const XbDecl *d, unsigned n, unsigned nat, u32 divisor, u32 quotient)
{
    unsigned long long h = 0x9e3779b97f4a7c15ull, ix;
    u32 lo, hi, k, i;
    if (vtx_old() || !n || nat > 32) return 0;
    v7_span(n, &lo, &hi);
    if (lo > hi) return 0;
    h = vc_mix(vc_mix(vc_mix(h, (unsigned long long)n << 32 | nat), (unsigned long long)divisor << 32 | quotient), s_vs_container);
    for (k = 0; k < nat; k++) {
        u32 s = d->el[k].stream, type = d->el[k].type, base, step, elo, ehi;
        unsigned long long a0, len;
        h = vc_mix(h, (unsigned long long)d->el[k].offset << 32 | type), h = vc_mix(h, s);
        if (type == 0xffu) continue;
        if (s >= sizeof s_stream / sizeof s_stream[0]) return 0;
        base = s_fetch_dev ? rd32(s_fetch_dev + 8u * (0xefu - s)) & 0x1ffffffcu : 0;
        if (!base) return 0;
        base |= 0x20000000u, step = ((s_stream[s].stride / 4u) & 255u) * 4u;
        if (quotient & (1u << k)) elo = lo / divisor, ehi = hi / divisor;
        else if (hi - lo + 1u >= divisor || lo / divisor != hi / divisor) elo = 0, ehi = divisor - 1u;
        else elo = lo % divisor, ehi = hi % divisor;
        a0 = (unsigned long long)base + (unsigned long long)elo * step + d->el[k].offset, len = (unsigned long long)(ehi - elo) * step + 16u;
        if (a0 + len > 0x100000000ull || len > 0x1000000u || !guest_readable((u32)a0, (u32)len)) return 0;
        h = vc_mix(vc_mix(h, (unsigned long long)base << 32 | step), vc_mix(vc_bytes((u32)a0, (u32)len), elo));
    }
    if (!s_vindex) ix = vc_mix(vc_mix(0x5d0f1a2b3c4d5e6full, s_vfirst), n);
    else if (s_lazy.vok && s_lazy.hash) ix = vc_mix(vc_mix(0x6e1f2a3b4c5d6e7full, s_lazy.hash), s_lazy.base);
    else
        for (ix = 0x84222325cbf29ce4ull, i = 0; i < n; i++) ix = vc_mix(ix, s_vindex[i]);
    return vc_mix(h, ix) | 1u;
}
#pragma optimize("", on)
#else
#define vtx_convert_2417(d, n, nat, p, stride, v) 0
#define v7_key(h, d, n, nat) (h)
#endif
