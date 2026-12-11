/* Texture readback, frame dumps and draw diagnostics. */
/* XB_DIAG_REGION=frame:x0,y0,x1,y1 (bring-up): in that frame, each draw that changes the part of render target 0 between those thousandths of its width
 * and height is logged with its shaders, render states and textures (the fetch constant, decoded or a resolve's host copy, and the alpha the host holds
 * for it) and the pixels it changed. The part after the draw goes to XB_DIAG_REGION_DIR as region_<draw>.bmp at half size, for the first 64 such draws */
static struct { int on; unsigned frame, x0, y0, x1, y1, draw0, last, saved, said_tex; ID3D11Texture2D *st; unsigned sw, sh; DXGI_FORMAT sf; unsigned char *before; } s_reg;
static unsigned char half_byte(unsigned h);

/* Texels in the requested box: 8 bytes for RGBA16F, 4 for RGBA8 or (with fmt) R32F. */
static unsigned char *tex_read(ID3D11Texture2D *tex, int whole, unsigned *pw, unsigned *ph, int *half, DXGI_FORMAT *fmt)
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_BOX b;
    D3D11_MAPPED_SUBRESOURCE m;
    ID3D11Texture2D *st = 0;
    unsigned char *out = 0;
    unsigned y, bpp;
    ID3D11Texture2D_GetDesc(tex, &d);
    if (fmt) *fmt = d.Format;
    if (d.SampleDesc.Count != 1 || (d.Format != DXGI_FORMAT_R16G16B16A16_FLOAT && d.Format != DXGI_FORMAT_R8G8B8A8_UNORM && !(fmt && d.Format == DXGI_FORMAT_R32_FLOAT))) return 0;
    bpp = d.Format == DXGI_FORMAT_R16G16B16A16_FLOAT ? 8 : 4;
    *half = bpp == 8;
    b.left = whole ? 0 : s_reg.x0 * d.Width / 1000, b.right = whole ? d.Width : s_reg.x1 * d.Width / 1000;
    b.top = whole ? 0 : s_reg.y0 * d.Height / 1000, b.bottom = whole ? d.Height : s_reg.y1 * d.Height / 1000;
    b.front = 0, b.back = 1;
    if (b.right > d.Width) b.right = d.Width;
    if (b.bottom > d.Height) b.bottom = d.Height;
    if (b.right <= b.left || b.bottom <= b.top) return 0;
    *pw = b.right - b.left, *ph = b.bottom - b.top;
    if (whole || !s_reg.st || s_reg.sw != *pw || s_reg.sh != *ph || s_reg.sf != d.Format) {
        DXGI_FORMAT staging_fmt = d.Format;
        d.Width = *pw, d.Height = *ph, d.MipLevels = 1, d.ArraySize = 1, d.Usage = D3D11_USAGE_STAGING, d.BindFlags = 0, d.CPUAccessFlags = D3D11_CPU_ACCESS_READ, d.MiscFlags = 0;
        if (FAILED(ID3D11Device_CreateTexture2D(s_dev, &d, 0, &st))) return 0;
        if (!whole) {
            if (s_reg.st) ID3D11Texture2D_Release(s_reg.st);
            s_reg.st = st, s_reg.sw = *pw, s_reg.sh = *ph, s_reg.sf = staging_fmt;
        }
    } else st = s_reg.st;
    ID3D11DeviceContext_CopySubresourceRegion(s_ctx, (ID3D11Resource *)st, 0, 0, 0, 0, (ID3D11Resource *)tex, 0, &b);
    if (SUCCEEDED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m))) {
        out = (unsigned char *)malloc((size_t)*pw * *ph * bpp);
        if (out)
            for (y = 0; y < *ph; y++) memcpy(out + (size_t)y * *pw * bpp, (unsigned char *)m.pData + (size_t)y * m.RowPitch, (size_t)*pw * bpp);
        ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)st, 0);
    }
    if (whole) ID3D11Texture2D_Release(st);
    return out;
}

static unsigned px_chan(const unsigned char *p, size_t k, unsigned c, int half)
{
    return half ? half_byte(((const unsigned short *)p)[k * 4 + c]) : p[k * 4 + c];
}

#ifdef XB_GPU_REPLAY
/* A whole texture as RGBA8 (xb_replay_pixels): RGBA16F channels as bytes the way the screen shows them (px_chan), packed in place */
static unsigned char *tex_read_rgba8(ID3D11Texture2D *tex, unsigned *w, unsigned *h)
{
    int half;
    size_t k;
    unsigned char *p = tex_read(tex, 1, w, h, &half, NULL);
    for (k = 0; p && half && k < (size_t)*w * *h * 4; k++) p[k] = (unsigned char)px_chan(p, k / 4, (unsigned)(k % 4), 1);
    return p;
}
#endif

static void region_before(void)
{
    unsigned w, h;
    int half;
    if (!s_reg.on) {
        const char *e = getenv("XB_DIAG_REGION");
        s_reg.on = e && sscanf(e, "%u:%u,%u,%u,%u", &s_reg.frame, &s_reg.x0, &s_reg.y0, &s_reg.x1, &s_reg.y1) == 5 && s_reg.x1 > s_reg.x0 && s_reg.y1 > s_reg.y0 ? 1 : -1;
    }
    free(s_reg.before), s_reg.before = 0;
    if (s_reg.on < 0 || xb_frame_number() != s_reg.frame) return;
    if (s_reg.last != s_reg.frame + 1) s_reg.last = s_reg.frame + 1, s_reg.draw0 = s_draws;   /* the frame's first draw */
    if (s_target[0] && s_target[0]->tex) s_reg.before = tex_read(s_target[0]->tex, 0, &w, &h, &half, 0);
}

static void region_after(unsigned prim, unsigned nverts)
{
    unsigned char *a;
    unsigned w, h, i, c, bpp;
    int half;
    size_t k, n, changed = 0;
    double sum[4] = {0, 0, 0, 0};
    if (!s_reg.before || !s_target[0] || !s_target[0]->tex) return;
    a = tex_read(s_target[0]->tex, 0, &w, &h, &half, 0);
    if (!a) return;
    n = (size_t)w * h, bpp = half ? 8 : 4;
    for (k = 0; k < n; k++)
        if (memcmp(a + k * bpp, s_reg.before + k * bpp, bpp)) {
            changed++;
            for (c = 0; c < 4; c++) sum[c] += px_chan(a, k, c, half);
        }
    if (changed) {
        char rs[1800], sl[2400];
        int at = 0, as = 0;
        rs[0] = sl[0] = 0;
        for (i = 0; i < XB_RS_COUNT * 4u; i += 4)
            if (xb_rs(i)) at += sprintf_s(rs + at, sizeof rs - at, " %u:%x", i, xb_rs(i));
        for (i = 0; i < 16; i++) {
            char al[80];
            al[0] = 0;
            if (!s_tex[i] || !s_tex[i]->tex) continue;
            if (s_reg.said_tex < 48) {   /* the alpha the host holds for that texture, all of it read back */
                unsigned tw, th;
                int t_half;
                unsigned char *t = tex_read(s_tex[i]->tex, 1, &tw, &th, &t_half, 0);
                if (t) {
                    size_t q, tn = (size_t)tw * th, a0 = 0, a1 = 0;
                    for (q = 0; q < tn; q++) {
                        unsigned v = px_chan(t, q, 3, t_half);
                        a0 += v == 0, a1 += v == 255;
                    }
                    sprintf_s(al, sizeof al, ", host alpha 0 in %.0f%% 255 in %.0f%%", 100.0 * a0 / tn, 100.0 * a1 / tn);
                    free(t);
                    s_reg.said_tex++;
                }
            }
            as += sprintf_s(sl + as, sizeof sl - as, " [%u %ux%u %s format %u swizzle %03x order %u at %08x%s]", i, s_tex[i]->w, s_tex[i]->h,
                            xb_slot_fetch[i][3] == 2 ? "resolved" : "decoded", xb_slot_fetch[i][0] & 63, (xb_slot_fetch[i][2] >> 1) & 0xfff,
                            (xb_slot_fetch[i][0] >> 6) & 3, xb_slot_fetch[i][0] & ~0xfffu, al);
        }
        port_log("diag region draw %u of frame %u: vs %08x ps %08x prim %u verts %u; %u of %ux%u pixels changed, their mean rgba %.0f %.0f %.0f %.0f; target 0 %ux%u bias %d; textures%s | render states%s\n",
                 s_draws - s_reg.draw0, s_reg.frame, s_vs_addr, s_ps_addr, prim, nverts, (unsigned)changed, w, h, sum[0] / changed, sum[1] / changed, sum[2] / changed,
                 sum[3] / changed, s_target[0]->w, s_target[0]->h, s_target_bias[0], sl, rs);
        if (s_reg.saved < 64 && getenv("XB_DIAG_REGION_DIR")) {   /* the part after the draw, half size, 24-bit BMP */
            char path[300];
            FILE *f = 0;
            unsigned ow = w / 2, oh = h / 2, row = (ow * 3 + 3) & ~3u, y2, x2;
            unsigned long sz = 54 + (unsigned long)row * oh;
            unsigned char hdr[54], *line = (unsigned char *)calloc(1, row + 4);
            sprintf_s(path, sizeof path, "%s/region_%04u.bmp", getenv("XB_DIAG_REGION_DIR"), s_draws - s_reg.draw0);
            if (line && ow && oh) f = fopen(path, "wb");
            if (f) {
                memset(hdr, 0, sizeof hdr);
                hdr[0] = 'B', hdr[1] = 'M', hdr[10] = 54, hdr[14] = 40, hdr[26] = 1, hdr[28] = 24;
                memcpy(hdr + 2, &sz, 4), memcpy(hdr + 18, &ow, 4), memcpy(hdr + 22, &oh, 4);
                fwrite(hdr, 1, 54, f);
                for (y2 = oh; y2-- > 0;) {
                    for (x2 = 0; x2 < ow; x2++) {
                        k = (size_t)(2 * y2) * w + 2 * x2;
                        line[x2 * 3] = (unsigned char)px_chan(a, k, 2, half), line[x2 * 3 + 1] = (unsigned char)px_chan(a, k, 1, half), line[x2 * 3 + 2] = (unsigned char)px_chan(a, k, 0, half);
                    }
                    fwrite(line, 1, row, f);
                }
                fclose(f);
                s_reg.saved++;
            }
            free(line);
        }
    }
    free(a);
}

/* XB_DIAG_PS=key[,key...][@every] (bring-up): a draw with one of those pixel shaders logs its pixel constants c0..c7 and, for texture slots 0..3, the
 * host texture's format and each channel's mean, least and most over all of it, with NaN and infinity counts: what a post pass reads. The first 3 of
 * each key, then one frame in every `every` (default 100), at most 64 lines. @m<n> instead logs each draw in the n frames from the scene marker's latest
 * start (XB_MARK, xb_d3d.c). After each logged draw its render target 0 is read back the same way (ps_output_diag) */
static float half_float(unsigned h)
{
    unsigned e = (h >> 10) & 31, m = h & 1023;
    float f = e == 31 ? (m ? NAN : INFINITY) : e ? ldexpf((float)(m | 1024), (int)e - 25) : ldexpf((float)m, -24);
    return h & 0x8000 ? -f : f;
}

static int s_ps_diag_out;   /* the draw ps_inputs_diag logged: its target 0 is read back after it (ps_output_diag) */

static void ps_inputs_diag(void)
{
    static int on = -1, lines;
    static u32 keys[8];
    static unsigned nkeys, every = 100, seen[8], win;
    unsigned i, k, c;
    if (on < 0) {
        const char *e = getenv("XB_DIAG_PS"), *p = e;
        on = 0;
        while (p && *p && nkeys < 8) {
            keys[nkeys++] = (u32)strtoul(p, (char **)&p, 16);
            if (*p == '@' && p[1] == 'm') win = (unsigned)atoi(p + 2), p += strlen(p);   /* @m<n>: n frames from each scene marker start */
            else if (*p == '@') every = (unsigned)atoi(p + 1), p += strlen(p);
            if (*p == ',') p++;
        }
        on = nkeys > 0;
    }
    if (!on || lines >= 64) return;
    for (k = 0; k < nkeys && keys[k] != s_ps_addr; k++) {}
    if (k == nkeys) return;
    if (win) {
        unsigned mk = xb_mark_frame(), f = xb_frame_number();
        if (mk == ~0u || f < mk || f >= mk + win) return;
    } else if (seen[k]++ >= 3 && xb_frame_number() % (every ? every : 1)) return;
    lines++;
    s_ps_diag_out = 1;
    port_log("diag ps %08x frame %u (vs %08x), target 0 %ux%u bias %d; pixel constants:", s_ps_addr, xb_frame_number(), s_vs_addr, s_target[0] ? s_target[0]->w : 0,
             s_target[0] ? s_target[0]->h : 0, s_target_bias[0]);
    {   /* XB_DIAG_PS_C=lo-hi: the pixel constants logged, default c0..c7 (Too Human's post pass fea9caac reads its UserVectorInputs at c32..c47) */
        static unsigned clo = ~0u, chi;
        if (clo == ~0u) {
            const char *e = getenv("XB_DIAG_PS_C");
            clo = 0, chi = 7;
            if (e && *e) { char *q; clo = (unsigned)strtoul(e, &q, 10); chi = *q == '-' ? (unsigned)strtoul(q + 1, 0, 10) : clo; if (chi > 255) chi = 255; if (clo > chi) clo = chi; }
        }
        for (i = clo; i <= chi; i++) port_log(" c%u %g %g %g %g;", i, s_const[1][i * 4], s_const[1][i * 4 + 1], s_const[1][i * 4 + 2], s_const[1][i * 4 + 3]);
    }
    port_log("\n");
    for (i = 0; i < 4; i++) {
        unsigned tw, th;
        int half;
        unsigned char *t;
        size_t q, n, nan = 0, inf = 0;
        double sum[4] = {0, 0, 0, 0};
        float lo[4] = {1e30f, 1e30f, 1e30f, 1e30f}, hi[4] = {-1e30f, -1e30f, -1e30f, -1e30f};
        if (!s_tex[i] || !s_tex[i]->tex) continue;
        port_log("   slot %u fetch word 0 %08x (clamp x %u y %u z %u) word 3 filter mag %u min %u word 5 border %u; sampler states: address u %u v %u, filter mag %u min %u; address from %s\n", i,
                 xb_slot_fetch_w05[i][0], (xb_slot_fetch_w05[i][0] >> 10) & 7u, (xb_slot_fetch_w05[i][0] >> 13) & 7u, (xb_slot_fetch_w05[i][0] >> 16) & 7u,
                 (xb_slot_fetch[i][2] >> 19) & 3u, (xb_slot_fetch[i][2] >> 21) & 3u, xb_slot_fetch_w05[i][1] & 3u,
                 xb_ss(i, 0), xb_ss(i, 4), xb_ss(i, 16), xb_ss(i, 20), xb_slot_fetch_w05[i][2] && fetch_clamp_on() ? "the fetch constant" : "the sampler states");
        t = tex_read(s_tex[i]->tex, 1, &tw, &th, &half, 0);
        if (!t) { port_log("   slot %u %ux%u: not read back (host format not 8-bit or 16-bit float)\n", i, s_tex[i]->w, s_tex[i]->h); continue; }
        n = (size_t)tw * th;
        for (q = 0; q < n; q++)
            for (c = 0; c < 4; c++) {
                float v = half ? half_float(((const unsigned short *)t)[q * 4 + c]) : t[q * 4 + c] / 255.0f;
                if (v != v) { nan++; continue; }
                if (v > 65504.0f || v < -65504.0f) { inf++; continue; }
                sum[c] += v;
                if (v < lo[c]) lo[c] = v;
                if (v > hi[c]) hi[c] = v;
            }
        port_log("   slot %u %ux%u %s format %u at %08x, host %s: mean %.4g %.4g %.4g %.4g, least %.4g %.4g %.4g %.4g, most %.4g %.4g %.4g %.4g, NaN %u, infinite %u\n",
                 i, tw, th, xb_slot_fetch[i][3] == 2 ? "resolved" : "decoded", xb_slot_fetch[i][0] & 63, xb_slot_fetch[i][0] & ~0xfffu, half ? "16-bit float" : "8-bit",
                 sum[0] / n, sum[1] / n, sum[2] / n, sum[3] / n, lo[0], lo[1], lo[2], lo[3], hi[0], hi[1], hi[2], hi[3], (unsigned)nan, (unsigned)inf);
        if (n <= 256 && !half) {   /* a lookup (Too Human's 256x1 UserTextures): every texel, rgba bytes as the host holds them, and the slot's gamma channels */
            port_log("   slot %u texels (gamma channels %x):", i, i < 16 ? xb_tex_gamma[i] : 0u);
            for (q = 0; q < n; q++) port_log(" %02x%02x%02x%02x", t[q * 4], t[q * 4 + 1], t[q * 4 + 2], t[q * 4 + 3]);
            port_log("\n");
        }
        free(t);
    }
}

/* After a draw ps_inputs_diag logged: its render target 0, read back whole, each channel's mean, least and most with NaN and infinity counts */
static void ps_output_diag(void)
{
    unsigned tw = 0, th = 0, c;
    int half = 0;
    size_t q, n, nan = 0, inf = 0;
    double sum[4] = {0, 0, 0, 0};
    float lo[4] = {1e30f, 1e30f, 1e30f, 1e30f}, hi[4] = {-1e30f, -1e30f, -1e30f, -1e30f};
    unsigned char *t = s_target[0] && s_target[0]->tex ? tex_read(s_target[0]->tex, 1, &tw, &th, &half, 0) : 0;
    if (!t) { port_log("   output: target 0 not read back\n"); return; }
    n = (size_t)tw * th;
    for (q = 0; q < n; q++)
        for (c = 0; c < 4; c++) {
            float v = half ? half_float(((const unsigned short *)t)[q * 4 + c]) : t[q * 4 + c] / 255.0f;
            if (v != v) { nan++; continue; }
            if (v > 65504.0f || v < -65504.0f) { inf++; continue; }
            sum[c] += v;
            if (v < lo[c]) lo[c] = v;
            if (v > hi[c]) hi[c] = v;
        }
    port_log("   output: target 0 %ux%u: mean %.4g %.4g %.4g %.4g, least %.4g %.4g %.4g %.4g, most %.4g %.4g %.4g %.4g, NaN %u, infinite %u\n", tw, th,
             sum[0] / n, sum[1] / n, sum[2] / n, sum[3] / n, lo[0], lo[1], lo[2], lo[3], hi[0], hi[1], hi[2], hi[3], (unsigned)nan, (unsigned)inf);
    free(t);
}

/* A 16-bit float colour as a byte for a dump, clamped to 0..1 as the screen shows it */
static unsigned char half_byte(unsigned h)
{
    unsigned e = (h >> 10) & 31, m = h & 1023;
    float f;
    if (h & 0x8000) return 0;
    if (e == 31) return 255;
    f = e ? ldexpf((float)(m | 1024), (int)e - 25) : ldexpf((float)m, -24);
    return f >= 1.0f ? 255 : (unsigned char)(f * 255.0f + 0.5f);
}

/* Read the texel of an RGBA8 resolve for a CPU consumer. The native copy may
 * hold it as half floats so that other resolves can preserve greater range. */
int xb_gpu_read_pixel(XbHostTex *texture, u32 *rgba)
{
    unsigned width, height;
    size_t pixel;
    int half;
    unsigned char *data = tex_read(texture->tex, 1, &width, &height, &half, NULL);
    if (!data) return 0;
    pixel = (size_t)(height / 2) * width + width / 2;
    *rgba = px_chan(data, pixel, 0, half) | (px_chan(data, pixel, 1, half) << 8) |
            (px_chan(data, pixel, 2, half) << 16) | (px_chan(data, pixel, 3, half) << 24);
    free(data);
    return 1;
}

/* Writes a texture as a 24-bit BMP (a readback, so a test run can show the picture without a window). 8-bit RGBA or 16-bit float RGBA. */
static int dump_tex(ID3D11Texture2D *tex, const char *path)
{
    D3D11_TEXTURE2D_DESC d;
    ID3D11Texture2D *st = 0;
    D3D11_MAPPED_SUBRESOURCE m;
    FILE *f;
    unsigned y, x, row;
    unsigned char hdr[54], *line;
    unsigned long sz;
    int done = 0;
    ID3D11Texture2D_GetDesc(tex, &d);
    d.Usage = D3D11_USAGE_STAGING;
    d.BindFlags = 0;
    d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (FAILED(ID3D11Device_CreateTexture2D(s_dev, &d, 0, &st))) return 0;
    ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)st, (ID3D11Resource *)tex);
    if (FAILED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m))) {
        ID3D11Texture2D_Release(st);
        return 0;
    }
    row = (d.Width * 3 + 3) & ~3u;
    line = (unsigned char *)calloc(1, row);
    f = fopen(path, "wb");
    if (f && line) {
        sz = 54 + row * d.Height;
        memset(hdr, 0, sizeof hdr);
        hdr[0] = 'B'; hdr[1] = 'M';
        memcpy(hdr + 2, &sz, 4);
        hdr[10] = 54; hdr[14] = 40;
        memcpy(hdr + 18, &d.Width, 4);
        memcpy(hdr + 22, &d.Height, 4);
        hdr[26] = 1; hdr[28] = 24;
        fwrite(hdr, 1, 54, f);
        for (y = d.Height; y-- > 0;) {
            const unsigned char *px = (const unsigned char *)m.pData + y * m.RowPitch;
            const unsigned short *hp = (const unsigned short *)px;
            for (x = 0; x < d.Width; x++)   /* RGBA texture to BGR file */
                if (d.Format == DXGI_FORMAT_R16G16B16A16_FLOAT) {
                    line[x * 3] = half_byte(hp[x * 4 + 2]);
                    line[x * 3 + 1] = half_byte(hp[x * 4 + 1]);
                    line[x * 3 + 2] = half_byte(hp[x * 4]);
                } else {
                    line[x * 3] = px[x * 4 + 2];
                    line[x * 3 + 1] = px[x * 4 + 1];
                    line[x * 3 + 2] = px[x * 4];
                }
            fwrite(line, 1, row, f);
        }
        done = 1;
    }
    if (f) fclose(f);
    free(line);
    ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)st, 0);
    ID3D11Texture2D_Release(st);
    return done;
}

void xb_gpu_dump(XbHostTex *t, const char *path)
{
    if (t && t->tex) dump_tex(t->tex, path);
}

int xb_gpu_capture(const char *path) { return g_gfx.frame ? dump_tex(g_gfx.frame, path) : 0; }

XbHostTex *xb_gpu_main_target(void) { return s_target[0]; }
unsigned xb_gpu_draw_count(int frame) { return frame ? s_draws_last : s_draws; }   /* frame: the draws of the frame being shown */
unsigned xb_gpu_frame_count(void) { return s_frames; }
