/* Image readback for xb_gpu_fcap.h. */

typedef struct {
    double min, max, mean, pct_zero, pct_over_1;
    size_t nan_inf;
    DXGI_FORMAT host_fmt;
    int readback, png;
} FcapResolveStats;

static float fcap_resolve_sample(const unsigned char *pixels, size_t pixel, unsigned channel, DXGI_FORMAT fmt)
{
    if (fmt == DXGI_FORMAT_R32_FLOAT) return ((const float *)pixels)[pixel];
    if (fmt == DXGI_FORMAT_R16G16B16A16_FLOAT) return half_float(((const unsigned short *)pixels)[pixel * 4 + channel]);
    return pixels[pixel * 4 + channel] / 255.0f;
}

static unsigned char fcap_resolve_byte(double value)
{
    if (!isfinite(value) || value <= 0) return 0;
    if (value >= 1) return 255;
    return (unsigned char)(value * 255.0 + 0.5);
}

static FcapResolveStats fcap_resolve_image(XbHostTex *dst, int guest_fmt, const char *name)
{
    FcapResolveStats stats = {0};
    unsigned w, h, ow, oh, x, y, step, channels, c;
    int half, gray, hdr;
    size_t pixel, count, finite = 0, zero = 0, over = 0;
    double sum = 0;
    unsigned char *rgba, *pixels = tex_read(dst->tex, 1, &w, &h, &half, &stats.host_fmt);
    if (!pixels) return stats;
    stats.readback = 1;
    gray = stats.host_fmt == DXGI_FORMAT_R32_FLOAT || guest_fmt == 36;   /* A guest R32_FLOAT resolve can use an RGBA16F backing texture. */
    hdr = half && guest_fmt != 6;   /* RGBA8 guest resolves can be backed by RGBA16F. */
    channels = gray ? 1 : 3;
    count = (size_t)w * h;
    /* Measure every depth or RGB sample before mapping it to a PNG. Percentages use all samples. */
    for (pixel = 0; pixel < count; pixel++)
        for (c = 0; c < channels; c++) {
            double value = fcap_resolve_sample(pixels, pixel, c, stats.host_fmt);
            if (!isfinite(value)) {
                stats.nan_inf++;
                continue;
            }
            if (!finite || value < stats.min) stats.min = value;
            if (!finite || value > stats.max) stats.max = value;
            finite++;
            sum += value;
            zero += value == 0;
            over += value > 1;
        }
    if (finite) stats.mean = sum / finite;
    stats.pct_zero = 100.0 * zero / (count * channels);
    stats.pct_over_1 = 100.0 * over / (count * channels);

    step = (w + 639) / 640;
    ow = (w + step - 1) / step, oh = (h + step - 1) / step;
    rgba = (unsigned char *)malloc((size_t)ow * oh * 4);
    if (rgba) {
        for (y = 0; y < oh; y++)
            for (x = 0; x < ow; x++) {
                unsigned char *out = rgba + ((size_t)y * ow + x) * 4;
                pixel = (size_t)y * step * w + (size_t)x * step;
                if (gray) {
                    double value = fcap_resolve_sample(pixels, pixel, 0, stats.host_fmt);
                    if (stats.max > stats.min) value = (value - stats.min) / (stats.max - stats.min);
                    out[0] = out[1] = out[2] = fcap_resolve_byte(value);
                    out[3] = 255;
                } else if (!half) {
                    memcpy(out, pixels + pixel * 4, 4);
                } else {
                    for (c = 0; c < 4; c++) {
                        double value = fcap_resolve_sample(pixels, pixel, c, stats.host_fmt);
                        if (hdr && c < 3 && isfinite(value) && value > 0) value /= 1.0 + value;
                        out[c] = fcap_resolve_byte(value);
                    }
                }
            }
        stats.png = fcap_png(name, ow, oh, rgba, ow * 4);
        free(rgba);
    }
    free(pixels);
    return stats;
}

/* A host texture as a PNG at most 640 wide (each n-th texel), colour clamped as the screen shows it; *alpha_mean the mean alpha 0..1. 1 if written */
static int fcap_tex_png(XbHostTex *t, const char *name, double *alpha_mean)
{
    unsigned w, h, ow, oh, x, y, step;
    int half;
    unsigned char *p, *o;
    double asum = 0;
    *alpha_mean = -1;
    if (!t || !t->tex) return 0;
    p = tex_read(t->tex, 1, &w, &h, &half, 0);
    if (!p) return 0;
    step = (w + 639) / 640;
    ow = w / step, oh = h / step;
    o = (unsigned char *)malloc((size_t)ow * oh * 4);
    if (!o) {
        free(p);
        return 0;
    }
    for (y = 0; y < oh; y++)
        for (x = 0; x < ow; x++) {
            size_t k = (size_t)y * step * w + (size_t)x * step;
            unsigned c;
            for (c = 0; c < 4; c++) o[((size_t)y * ow + x) * 4 + c] = (unsigned char)px_chan(p, k, c, half);
            asum += o[((size_t)y * ow + x) * 4 + 3];
        }
    *alpha_mean = ow && oh ? asum / 255.0 / ((double)ow * oh) : -1;
    x = (unsigned)fcap_png(name, ow, oh, o, ow * 4);
    free(o), free(p);
    return (int)x;
}

/* A chosen draw's bound texture (XB_FCAP_DRAWS / XB_FCAP_PS): the host copy's level 0 read back whole, any format, its bytes hashed (FNV-1a 64) and
 * its mean colour 0..1 (8-bit and 16-bit float texels; BC1 to BC3 by each block's two end colours; otherwise -1) */
static void fcap_tex_stats(XbHostTex *t, unsigned long long *hash, double mean[4])
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_MAPPED_SUBRESOURCE m;
    ID3D11Texture2D *st = 0;
    unsigned long long h = 1469598103934665603ull;
    double sum[4] = {0, 0, 0, 0}, cnt = 0;
    unsigned y, x, rows, rowbytes, bc = 0, c;
    *hash = 0, mean[0] = mean[1] = mean[2] = mean[3] = -1;
    if (!t || !t->tex) return;
    ID3D11Texture2D_GetDesc(t->tex, &d);
    if (d.SampleDesc.Count != 1) return;
    switch (d.Format) {
    case DXGI_FORMAT_BC1_UNORM: case DXGI_FORMAT_BC1_UNORM_SRGB: bc = 8; break;
    case DXGI_FORMAT_BC2_UNORM: case DXGI_FORMAT_BC2_UNORM_SRGB: case DXGI_FORMAT_BC3_UNORM: case DXGI_FORMAT_BC3_UNORM_SRGB: bc = 16; break;
    default: break;
    }
    rows = bc ? (d.Height + 3) / 4 : d.Height;
    rowbytes = bc ? (d.Width + 3) / 4 * bc : d.Format == DXGI_FORMAT_R16G16B16A16_FLOAT ? d.Width * 8 : d.Width * 4;
    d.MipLevels = 1, d.ArraySize = 1, d.Usage = D3D11_USAGE_STAGING, d.BindFlags = 0, d.CPUAccessFlags = D3D11_CPU_ACCESS_READ, d.MiscFlags = 0;
    if (FAILED(ID3D11Device_CreateTexture2D(s_dev, &d, 0, &st))) return;
    ID3D11DeviceContext_CopySubresourceRegion(s_ctx, (ID3D11Resource *)st, 0, 0, 0, 0, (ID3D11Resource *)t->tex, 0, 0);
    if (SUCCEEDED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m))) {
        if (rowbytes > m.RowPitch) rowbytes = m.RowPitch;
        for (y = 0; y < rows; y++) {
            const unsigned char *r = (const unsigned char *)m.pData + (size_t)y * m.RowPitch;
            for (x = 0; x < rowbytes; x++) h = (h ^ r[x]) * 1099511628211ull;
            if (bc)
                for (x = 0; x + bc <= rowbytes; x += bc) {
                    const unsigned char *b = r + x + (bc == 16 ? 8 : 0);
                    unsigned e;
                    for (e = 0; e < 2; e++) {
                        unsigned v = b[2 * e] | b[2 * e + 1] << 8;
                        sum[0] += ((v >> 11) & 31) / 31.0, sum[1] += ((v >> 5) & 63) / 63.0, sum[2] += (v & 31) / 31.0, sum[3] += 1, cnt++;
                    }
                }
            else if (d.Format == DXGI_FORMAT_R8G8B8A8_UNORM || d.Format == DXGI_FORMAT_R16G16B16A16_FLOAT)
                for (x = 0; x < d.Width; x++, cnt++)
                    for (c = 0; c < 4; c++) sum[c] += px_chan(r, x, c, d.Format == DXGI_FORMAT_R16G16B16A16_FLOAT) / 255.0;
        }
        ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)st, 0);
        *hash = h;
        if (cnt)
            for (c = 0; c < 4; c++) mean[c] = sum[c] / cnt;
    }
    ID3D11Texture2D_Release(st);
}
