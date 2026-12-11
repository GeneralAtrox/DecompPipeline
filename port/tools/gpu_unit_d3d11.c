/* Render a 64x64 full-screen triangle strip on D3D11 WARP and read it back as RGBA8.
 * Nearest existing: present_device.c - creates the port device and swap chain, not a standalone shader fixture.
 *
 * VS takes SV_VertexID (0..3), b0 holds --cb (empty or padded to 16 bytes), t0 holds --tex0
 * (tightly packed RGBA8), and s0 samples that texture. --state is a flat JSON object
 * with the optional keys in CONFIG below. Enum values are the D3D11 constants.
 * clear_rgba is 0xRRGGBBAA in decimal. rt_uint selects an integer target (uint4 PS output).
 * logic_op is 0 (off) or 1 + D3D11_LOGIC_OP and selects UINT. --out writes raw RGBA8 or PNG.
 */
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#pragma warning(push)
#pragma warning(disable: 4201) /* unnamed unions in the Direct3D SDK headers */
#include <d3d11_1.h>
#include <d3dcompiler.h>
#pragma warning(pop)
#include <wincodec.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#pragma comment(lib, "dxguid.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "windowscodecs.lib")
#define SIDE 64u
#define STRIDE (SIDE * 4u)
#define RELEASE(kind, p) do { if (p) kind##_Release(p); } while (0)
#define CHECK(expr) do { hr = (expr); if (FAILED(hr)) { \
    fprintf(stderr, "%s: 0x%08lx\n", #expr, (unsigned long)hr); goto done; } } while (0)

#define CONFIG(X) \
    X(tex_w, SIDE, 1, 16384) X(tex_h, SIDE, 1, 16384) X(targets, 1, 1, 8) X(out_target, 0, 0, 7) X(rt_uint, 0, 0, 1) \
    X(clear_rgba, 0, 0, UINT_MAX) X(blend_enable, 0, 0, 1) X(logic_op, 0, 0, 16) X(write_mask, 15, 0, 15) \
    X(src_rgb, D3D11_BLEND_ONE, 1, 19) X(dst_rgb, D3D11_BLEND_ZERO, 1, 19) X(op_rgb, D3D11_BLEND_OP_ADD, 1, 5) \
    X(src_a, D3D11_BLEND_ONE, 1, 19) X(dst_a, D3D11_BLEND_ZERO, 1, 19) X(op_a, D3D11_BLEND_OP_ADD, 1, 5) \
    X(filter, D3D11_FILTER_MIN_MAG_MIP_POINT, 0, 0x1ff) \
    X(wrap_u, D3D11_TEXTURE_ADDRESS_CLAMP, 1, 5) X(wrap_v, D3D11_TEXTURE_ADDRESS_CLAMP, 1, 5)
#define ENUM(key, val, low, high) key,
#define RULE(key, val, low, high) {#key, val, low, high},
enum { CONFIG(ENUM) STATE_COUNT };
static const struct { const char *name; UINT initial, min, max; } rules[] = { CONFIG(RULE) };
static unsigned char *read_file(const wchar_t *path, UINT *size)
{
    FILE *f = NULL;
    unsigned char *data = NULL;
    long len;
    if (_wfopen_s(&f, path, L"rb")) return NULL;
    if (!fseek(f, 0, SEEK_END) && (len = ftell(f)) >= 0 && len <= (64L << 20) && !fseek(f, 0, SEEK_SET)) {
        data = malloc((size_t)len + 1);
        if (data && fread(data, 1, (size_t)len, f) != (size_t)len) { free(data); data = NULL; }
        if (data) { data[len] = 0; *size = (UINT)len; }
    }
    fclose(f);
    if (!data) fwprintf(stderr, L"cannot read %ls\n", path);
    return data;
}

static const char *space(const char *p)
{
    while (isspace((unsigned char)*p)) p++;
    return p;
}

static int parse_state(const char *p, UINT state[STATE_COUNT])
{
    unsigned used = 0;
    for (int i = 0; i < STATE_COUNT; i++) state[i] = rules[i].initial;
    p = space(p);
    if (*p++ != '{') return 0;
    p = space(p);
    if (*p == '}') return !*space(p + 1);
    for (;;) {
        char *end;
        UINT64 value;
        int i;
        if (*p++ != '"') return 0;
        const char *key_end = strchr(p, '"');
        if (!key_end) return 0;
        for (i = 0; i < STATE_COUNT; i++)
            if (strlen(rules[i].name) == (size_t)(key_end - p) && !memcmp(rules[i].name, p, (size_t)(key_end - p))) break;
        if (i == STATE_COUNT || (used & (1u << i))) return 0;
        used |= 1u << i;
        p = space(key_end + 1);
        if (*p++ != ':') return 0;
        p = space(p);
        if (!strncmp(p, "true", 4)) { value = 1; p += 4; }
        else if (!strncmp(p, "false", 5)) { value = 0; p += 5; }
        else {
            if (!isdigit((unsigned char)*p) || (*p == '0' && isdigit((unsigned char)p[1]))) return 0;
            value = _strtoui64(p, &end, 10);
            p = end;
        }
        if (value < rules[i].min || value > rules[i].max) return 0;
        state[i] = (UINT)value;
        p = space(p);
        if (*p == '}') return !*space(p + 1);
        if (*p++ != ',') return 0;
        p = space(p);
    }
}

static HRESULT save_png(const wchar_t *path, BYTE pixels[STRIDE * SIDE])
{
    IWICImagingFactory *factory = NULL;
    IWICStream *stream = NULL;
    IWICBitmapEncoder *encoder = NULL;
    IWICBitmapFrameEncode *frame = NULL;
    WICPixelFormatGUID fmt = GUID_WICPixelFormat32bppBGRA;
    HRESULT hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (FAILED(hr)) return hr;
    CHECK(CoCreateInstance(&CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER, &IID_IWICImagingFactory, (void **)&factory));
    CHECK(IWICImagingFactory_CreateStream(factory, &stream));
    CHECK(IWICStream_InitializeFromFilename(stream, path, GENERIC_WRITE));
    CHECK(IWICImagingFactory_CreateEncoder(factory, &GUID_ContainerFormatPng, NULL, &encoder));
    CHECK(IWICBitmapEncoder_Initialize(encoder, (IStream *)stream, WICBitmapEncoderNoCache));
    CHECK(IWICBitmapEncoder_CreateNewFrame(encoder, &frame, NULL));
    CHECK(IWICBitmapFrameEncode_Initialize(frame, NULL));
    CHECK(IWICBitmapFrameEncode_SetSize(frame, SIDE, SIDE));
    CHECK(IWICBitmapFrameEncode_SetPixelFormat(frame, &fmt));
    if (!IsEqualGUID(&fmt, &GUID_WICPixelFormat32bppBGRA)) { hr = E_FAIL; goto done; }
    for (UINT i = 0; i < STRIDE * SIDE; i += 4) { BYTE r = pixels[i]; pixels[i] = pixels[i + 2]; pixels[i + 2] = r; }
    CHECK(IWICBitmapFrameEncode_WritePixels(frame, SIDE, STRIDE, STRIDE * SIDE, pixels));
    CHECK(IWICBitmapFrameEncode_Commit(frame));
    CHECK(IWICBitmapEncoder_Commit(encoder));
done:
    RELEASE(IWICBitmapFrameEncode, frame); RELEASE(IWICBitmapEncoder, encoder);
    RELEASE(IWICStream, stream); RELEASE(IWICImagingFactory, factory);
    CoUninitialize();
    return hr;
}
static HRESULT compile(const wchar_t *path, const wchar_t *entry, const char *profile, ID3DBlob **code)
{
    char name[256];
    ID3DBlob *errors = NULL;
    if (!WideCharToMultiByte(CP_UTF8, 0, entry, -1, name, sizeof name, NULL, NULL)) return E_INVALIDARG;
    HRESULT hr = D3DCompileFromFile(path, NULL, D3D_COMPILE_STANDARD_FILE_INCLUDE, name, profile,
                                    D3DCOMPILE_ENABLE_STRICTNESS, 0, code, &errors);
    if (errors) fwrite(ID3D10Blob_GetBufferPointer(errors), 1, ID3D10Blob_GetBufferSize(errors), stderr);
    RELEASE(ID3D10Blob, errors);
    return hr;
}
static HRESULT render(const wchar_t **arg, const UINT *s, const BYTE *tex, const BYTE *cb, UINT cb_size, BYTE *pixels)
{
    ID3D11Device *dev = NULL;
    ID3D11Device1 *dev1 = NULL;
    ID3D11DeviceContext *ctx = NULL;
    ID3DBlob *v = NULL, *p = NULL;
    ID3D11VertexShader *vs = NULL;
    ID3D11PixelShader *ps = NULL;
    ID3D11Texture2D *rt[8] = {0}, *stage = NULL, *texture = NULL;
    ID3D11RenderTargetView *views[8] = {0};
    ID3D11ShaderResourceView *srv = NULL;
    ID3D11SamplerState *sampler = NULL;
    ID3D11BlendState1 *blend = NULL;
    ID3D11Buffer *constants = NULL;
    D3D11_MAPPED_SUBRESOURCE map;
    D3D11_VIEWPORT vp = {0, 0, SIDE, SIDE, 0, 1};
    D3D11_TEXTURE2D_DESC td = {s[tex_w], s[tex_h], 1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, {1, 0},
                              D3D11_USAGE_IMMUTABLE, D3D11_BIND_SHADER_RESOURCE, 0, 0};
    D3D11_SUBRESOURCE_DATA src = {tex, s[tex_w] * 4u, 0}, init = {cb, 0, 0};
    D3D11_BUFFER_DESC bd = {cb_size, D3D11_USAGE_IMMUTABLE, D3D11_BIND_CONSTANT_BUFFER, 0, 0, 0};
    D3D11_SAMPLER_DESC sd = {(D3D11_FILTER)s[filter], (D3D11_TEXTURE_ADDRESS_MODE)s[wrap_u], (D3D11_TEXTURE_ADDRESS_MODE)s[wrap_v],
                             D3D11_TEXTURE_ADDRESS_CLAMP, 0, 1, D3D11_COMPARISON_NEVER, {0}, 0, D3D11_FLOAT32_MAX};
    D3D11_BLEND_DESC1 bs = {0};
    float clear[4];
    HRESULT hr;
    int uint_rt = s[rt_uint] || s[logic_op];
    D3D_FEATURE_LEVEL level = s[logic_op] ? D3D_FEATURE_LEVEL_11_1 : D3D_FEATURE_LEVEL_11_0;
    CHECK(D3D11CreateDevice(NULL, D3D_DRIVER_TYPE_WARP, NULL, 0, &level, 1, D3D11_SDK_VERSION, &dev, NULL, &ctx));
    CHECK(ID3D11Device_QueryInterface(dev, &IID_ID3D11Device1, (void **)&dev1));
    CHECK(compile(arg[0], arg[1], "vs_5_0", &v)); CHECK(compile(arg[0], arg[2], "ps_5_0", &p));
    CHECK(ID3D11Device_CreateVertexShader(dev, ID3D10Blob_GetBufferPointer(v), ID3D10Blob_GetBufferSize(v), NULL, &vs));
    CHECK(ID3D11Device_CreatePixelShader(dev, ID3D10Blob_GetBufferPointer(p), ID3D10Blob_GetBufferSize(p), NULL, &ps));
    CHECK(ID3D11Device_CreateTexture2D(dev, &td, &src, &texture));
    CHECK(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)texture, NULL, &srv));
    CHECK(ID3D11Device_CreateSamplerState(dev, &sd, &sampler));
    if (cb_size) CHECK(ID3D11Device_CreateBuffer(dev, &bd, &init, &constants));
    bs.RenderTarget[0] = (D3D11_RENDER_TARGET_BLEND_DESC1){s[blend_enable] != 0, s[logic_op] != 0,
        (D3D11_BLEND)s[src_rgb], (D3D11_BLEND)s[dst_rgb], (D3D11_BLEND_OP)s[op_rgb],
        (D3D11_BLEND)s[src_a], (D3D11_BLEND)s[dst_a], (D3D11_BLEND_OP)s[op_a],
        (D3D11_LOGIC_OP)(s[logic_op] ? s[logic_op] - 1u : 0), (UINT8)s[write_mask]};
    CHECK(ID3D11Device1_CreateBlendState1(dev1, &bs, &blend));
    for (UINT i = 0; i < 4; i++) clear[i] = (float)((s[clear_rgba] >> (24u - 8u * i)) & 255u) / (uint_rt ? 1.0f : 255.0f);
    td.Format = uint_rt ? DXGI_FORMAT_R8G8B8A8_UINT : DXGI_FORMAT_R8G8B8A8_UNORM;
    td.Width = SIDE; td.Height = SIDE; td.Usage = D3D11_USAGE_DEFAULT; td.BindFlags = D3D11_BIND_RENDER_TARGET;
    for (UINT i = 0; i < s[targets]; i++) {
        CHECK(ID3D11Device_CreateTexture2D(dev, &td, NULL, &rt[i]));
        CHECK(ID3D11Device_CreateRenderTargetView(dev, (ID3D11Resource *)rt[i], NULL, &views[i]));
        ID3D11DeviceContext_ClearRenderTargetView(ctx, views[i], clear);
    }
    ID3D11DeviceContext_OMSetRenderTargets(ctx, s[targets], views, NULL);
    ID3D11DeviceContext_OMSetBlendState(ctx, (ID3D11BlendState *)blend, NULL, UINT_MAX);
    ID3D11DeviceContext_RSSetViewports(ctx, 1, &vp);
    ID3D11DeviceContext_IASetPrimitiveTopology(ctx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
    ID3D11DeviceContext_VSSetShader(ctx, vs, NULL, 0);
    ID3D11DeviceContext_PSSetShader(ctx, ps, NULL, 0);
    ID3D11DeviceContext_VSSetConstantBuffers(ctx, 0, 1, &constants);
    ID3D11DeviceContext_PSSetConstantBuffers(ctx, 0, 1, &constants);
    ID3D11DeviceContext_VSSetShaderResources(ctx, 0, 1, &srv); ID3D11DeviceContext_VSSetSamplers(ctx, 0, 1, &sampler);
    ID3D11DeviceContext_PSSetShaderResources(ctx, 0, 1, &srv); ID3D11DeviceContext_PSSetSamplers(ctx, 0, 1, &sampler);
    ID3D11DeviceContext_Draw(ctx, 4, 0);
    ID3D11DeviceContext_OMSetRenderTargets(ctx, 0, NULL, NULL);
    td.Usage = D3D11_USAGE_STAGING; td.BindFlags = 0; td.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    CHECK(ID3D11Device_CreateTexture2D(dev, &td, NULL, &stage));
    ID3D11DeviceContext_CopyResource(ctx, (ID3D11Resource *)stage, (ID3D11Resource *)rt[s[out_target]]);
    CHECK(ID3D11DeviceContext_Map(ctx, (ID3D11Resource *)stage, 0, D3D11_MAP_READ, 0, &map));
    for (UINT y = 0; y < SIDE; y++) memcpy(pixels + y * STRIDE, (const BYTE *)map.pData + y * map.RowPitch, STRIDE);
    ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *)stage, 0);
done:
    for (UINT i = 0; i < s[targets]; i++) { RELEASE(ID3D11RenderTargetView, views[i]); RELEASE(ID3D11Texture2D, rt[i]); }
    RELEASE(ID3D11Texture2D, stage); RELEASE(ID3D11ShaderResourceView, srv); RELEASE(ID3D11Texture2D, texture);
    RELEASE(ID3D11BlendState1, blend); RELEASE(ID3D11SamplerState, sampler); RELEASE(ID3D11Buffer, constants);
    RELEASE(ID3D11VertexShader, vs); RELEASE(ID3D11PixelShader, ps); RELEASE(ID3D10Blob, v); RELEASE(ID3D10Blob, p);
    RELEASE(ID3D11DeviceContext, ctx); RELEASE(ID3D11Device1, dev1); RELEASE(ID3D11Device, dev);
    return hr;
}
int wmain(int argc, wchar_t **argv)
{
    const wchar_t *flags[] = {L"--hlsl", L"--vs", L"--ps", L"--state", L"--cb", L"--tex0", L"--out"};
    const wchar_t *arg[7] = {0}, *ext;
    UINT state[STATE_COUNT], size = 0, tex_size = 0, cb_size = 0;
    BYTE pixels[STRIDE * SIDE];
    if (argc != 15) goto usage;
    for (int i = 1; i < argc; i += 2) {
        unsigned slot = 0;
        while (slot < _countof(flags) && wcscmp(argv[i], flags[slot])) slot++;
        if (slot == _countof(flags) || arg[slot]) goto usage;
        arg[slot] = argv[i + 1];
    }
    BYTE *config = read_file(arg[3], &size), *cb = read_file(arg[4], &cb_size), *tex = read_file(arg[5], &tex_size);
    int ok = config && !memchr(config, 0, size) && parse_state((const char *)config, state) && cb && tex &&
             !(cb_size % 16u) && cb_size <= 65536u && state[out_target] < state[targets] &&
             tex_size == state[tex_w] * state[tex_h] * 4u;
    if (ok) ok = SUCCEEDED(render(arg, state, tex, cb, cb_size, pixels));
    else fputs("invalid state, constant buffer or texture input\n", stderr);
    free(config); free(cb); free(tex);
    if (!ok) return 1;
    ext = wcsrchr(arg[6], L'.');
    if (ext && !_wcsicmp(ext, L".png")) return FAILED(save_png(arg[6], pixels));
    FILE *out = NULL;
    if (_wfopen_s(&out, arg[6], L"wb")) return 1;
    ok = fwrite(pixels, 1, sizeof pixels, out) == sizeof pixels;
    return fclose(out) != 0 || !ok;
usage:
    fputs("usage: gpu_unit_d3d11 --hlsl FILE --vs ENTRY --ps ENTRY --state JSON --cb BIN --tex0 RGBA --out FILE\n", stderr);
    return 2;
}
