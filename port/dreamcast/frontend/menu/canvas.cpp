#include "canvas.hpp"
#include "menu_vs.h"
#include "menu_ps.h"
#include <algorithm>
#include <cstring>
#include <stdexcept>

namespace dc_menu {
namespace {
void check(HRESULT result, const char *operation) {
    if (FAILED(result))
        throw std::runtime_error(operation);
}
D3D11_TEXTURE2D_DESC imageDesc(unsigned w, unsigned h, DXGI_FORMAT format, unsigned bind) {
    D3D11_TEXTURE2D_DESC d{};
    d.Width = w;
    d.Height = h;
    d.MipLevels = d.ArraySize = d.SampleDesc.Count = 1;
    d.Format = format;
    d.BindFlags = bind;
    return d;
}
} // namespace
Canvas::Canvas(ID3D11Device *device) : dev(device) {
    if (!dev) throw std::runtime_error("The menu needs a Direct3D device");
    dev->GetImmediateContext(&immediate);
    check(dev->CreateDeferredContext(0, &commands), "Cannot create menu drawing context");
    auto d =
        imageDesc(640, 480, DXGI_FORMAT_B8G8R8A8_UNORM, D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE);
    check(dev->CreateTexture2D(&d, nullptr, &target), "Cannot create menu target");
    check(dev->CreateRenderTargetView(target.Get(), nullptr, &rtv), "Cannot create menu target view");
    d.Format = DXGI_FORMAT_D24_UNORM_S8_UINT;
    d.BindFlags = D3D11_BIND_DEPTH_STENCIL;
    Ptr<ID3D11Texture2D> depthTexture;
    check(dev->CreateTexture2D(&d, nullptr, &depthTexture), "Cannot create menu depth buffer");
    check(dev->CreateDepthStencilView(depthTexture.Get(), nullptr, &dsv), "Cannot create menu depth view");
    check(dev->CreateVertexShader(menu_vs, sizeof menu_vs, nullptr, &vs), "Cannot create menu vertex shader");
    check(dev->CreatePixelShader(menu_ps, sizeof menu_ps, nullptr, &ps), "Cannot create menu pixel shader");
    const D3D11_INPUT_ELEMENT_DESC elements[]{
        {"POSITION", 0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, 0, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 16, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"COLOR", 0, DXGI_FORMAT_R8G8B8A8_UNORM, 0, 28, D3D11_INPUT_PER_VERTEX_DATA, 0}};
    static_assert(sizeof(DrawVertex) == 32);
    check(dev->CreateInputLayout(elements, 3, menu_vs, sizeof menu_vs, &layout),
          "Cannot create menu vertex layout");
    for (unsigned i = 0; i < 2; ++i) {
        D3D11_SAMPLER_DESC s{};
        s.Filter = i ? D3D11_FILTER_MIN_MAG_LINEAR_MIP_POINT : D3D11_FILTER_MIN_MAG_MIP_POINT;
        s.AddressU = s.AddressV = s.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        s.ComparisonFunc = D3D11_COMPARISON_ALWAYS;
        s.MaxLOD = D3D11_FLOAT32_MAX;
        check(dev->CreateSamplerState(&s, &samplers[i]), "Cannot create menu sampler");
        D3D11_BLEND_DESC b{};
        auto &rt = b.RenderTarget[0];
        rt.BlendEnable = TRUE;
        rt.SrcBlend = D3D11_BLEND_SRC_ALPHA;
        rt.DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
        rt.BlendOp = D3D11_BLEND_OP_ADD;
        rt.SrcBlendAlpha = D3D11_BLEND_ONE;
        rt.DestBlendAlpha = D3D11_BLEND_INV_SRC_ALPHA;
        rt.BlendOpAlpha = D3D11_BLEND_OP_ADD;
        rt.RenderTargetWriteMask = i ? 0 : D3D11_COLOR_WRITE_ENABLE_ALL;
        check(dev->CreateBlendState(&b, &blend[i]), "Cannot create menu blend state");
    }
    for (unsigned i = 0; i < 3; ++i) {
        D3D11_DEPTH_STENCIL_DESC z{};
        z.DepthEnable = i != 0;
        z.DepthWriteMask = i == 1 ? D3D11_DEPTH_WRITE_MASK_ALL : D3D11_DEPTH_WRITE_MASK_ZERO;
        z.DepthFunc = i == 2 ? D3D11_COMPARISON_EQUAL : D3D11_COMPARISON_LESS;
        check(dev->CreateDepthStencilState(&z, &depth[i]), "Cannot create menu depth state");
    }
    D3D11_RASTERIZER_DESC r{};
    r.FillMode = D3D11_FILL_SOLID;
    r.CullMode = D3D11_CULL_NONE;
    r.DepthClipEnable = TRUE;
    r.ScissorEnable = TRUE;
    check(dev->CreateRasterizerState(&r, &raster), "Cannot create menu rasterizer");
    texture(&white, 1, 1);
}
unsigned Canvas::texture(const void *pixels, unsigned w, unsigned h, bool linear) {
    auto d = imageDesc(w, h, DXGI_FORMAT_R8G8B8A8_UNORM, D3D11_BIND_SHADER_RESOURCE);
    d.Usage = D3D11_USAGE_IMMUTABLE;
    D3D11_SUBRESOURCE_DATA data{pixels, w * 4, 0};
    Ptr<ID3D11Texture2D> art;
    Texture t{{}, linear};
    check(dev->CreateTexture2D(&d, &data, &art), "Cannot upload menu artwork");
    check(dev->CreateShaderResourceView(art.Get(), nullptr, &t.view), "Cannot create menu texture view");
    textures.push_back(std::move(t));
    return unsigned(textures.size() - 1);
}
void Canvas::append(unsigned texture, Pass pass, unsigned count) {
    if (batches.empty() || batches.back().texture != texture || batches.back().pass != pass ||
        std::memcmp(&clip, &batches.back().clip, sizeof clip) != 0)
        batches.push_back({unsigned(vertices.size()), 0, texture, pass, clip});
    batches.back().count += count;
}
void Canvas::triangle(DrawVertex a, DrawVertex b, DrawVertex c, unsigned tex, Pass pass) {
    append(tex, pass, 3);
    vertices.insert(vertices.end(), {a, b, c});
}
void Canvas::quad(float x, float y, float w, float h, Colour tint, unsigned tex, float u, float v, float du,
                  float dv) {
    DrawVertex a{x, y, 0, 1, u, v, 1, tint}, b{x + w, y, 0, 1, u + du, v, 1, tint};
    DrawVertex c{x + w, y + h, 0, 1, u + du, v + dv, 1, tint}, d{x, y + h, 0, 1, u, v + dv, 1, tint};
    append(tex, Pass::Flat, 6);
    vertices.insert(vertices.end(), {a, b, c, a, c, d});
}
void Canvas::finish() {
    if (vertices.empty())
        return;
    if (vertices.size() > capacity) {
        capacity = std::max(unsigned(vertices.size()) * 2, 4096u);
        D3D11_BUFFER_DESC b{};
        b.ByteWidth = capacity * sizeof(DrawVertex);
        b.Usage = D3D11_USAGE_DYNAMIC;
        b.BindFlags = D3D11_BIND_VERTEX_BUFFER;
        b.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
        buffer.Reset();
        check(dev->CreateBuffer(&b, nullptr, &buffer), "Cannot create menu vertices");
    }
    auto ctx = commands.Get();
    D3D11_MAPPED_SUBRESOURCE dest{};
    check(ctx->Map(buffer.Get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &dest), "Cannot upload menu vertices");
    std::memcpy(dest.pData, vertices.data(), vertices.size() * sizeof(DrawVertex));
    ctx->Unmap(buffer.Get(), 0);
    UINT stride = sizeof(DrawVertex), offset = 0;
    ctx->IASetVertexBuffers(0, 1, buffer.GetAddressOf(), &stride, &offset);
    ctx->IASetInputLayout(layout.Get());
    ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ctx->VSSetShader(vs.Get(), nullptr, 0);
    ctx->PSSetShader(ps.Get(), nullptr, 0);
    D3D11_VIEWPORT viewport{0, 0, 640, 480, 0, 1};
    ctx->RSSetViewports(1, &viewport);
    ctx->RSSetState(raster.Get());
    ctx->OMSetRenderTargets(1, rtv.GetAddressOf(), dsv.Get());
    ctx->ClearDepthStencilView(dsv.Get(), D3D11_CLEAR_DEPTH, 1, 0);
    for (const Batch &batch : batches) {
        const auto &tex = textures[batch.texture];
        ctx->PSSetShaderResources(0, 1, tex.view.GetAddressOf());
        ctx->PSSetSamplers(0, 1, samplers[tex.linear].GetAddressOf());
        ctx->OMSetBlendState(blend[batch.pass == Pass::Depth].Get(), nullptr, ~0u);
        ctx->OMSetDepthStencilState(depth[unsigned(batch.pass)].Get(), 0);
        ctx->RSSetScissorRects(1, &batch.clip);
        ctx->Draw(batch.count, batch.start);
    }
    Ptr<ID3D11CommandList> list;
    check(ctx->FinishCommandList(FALSE, &list), "Cannot finish menu drawing");
    // Leave the host's shaders, viewport and targets exactly as the presenter expects.
    immediate->ExecuteCommandList(list.Get(), TRUE);
    batches.clear();
    vertices.clear();
}
const std::vector<unsigned> &Canvas::readback() {
    if (!staging) {
        auto d = imageDesc(640, 480, DXGI_FORMAT_B8G8R8A8_UNORM, 0);
        d.Usage = D3D11_USAGE_STAGING;
        d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        check(dev->CreateTexture2D(&d, nullptr, &staging), "Cannot create menu readback");
        cpuPixels.resize(640 * 480);
    }
    immediate->CopyResource(staging.Get(), target.Get());
    D3D11_MAPPED_SUBRESOURCE src{};
    check(immediate->Map(staging.Get(), 0, D3D11_MAP_READ, 0, &src), "Cannot read menu frame");
    for (unsigned y = 0; y < 480; ++y)
        std::memcpy(cpuPixels.data() + y * 640, static_cast<const char *>(src.pData) + y * src.RowPitch,
                    640 * 4);
    immediate->Unmap(staging.Get(), 0);
    return cpuPixels;
}
} // namespace dc_menu
