#pragma once
#include <d3d11.h>
#include <wrl/client.h>
#include <cstdint>
#include <vector>

namespace dc_menu {
using Colour = std::uint32_t;
constexpr Colour rgba(unsigned r, unsigned g, unsigned b, unsigned a = 255) {
    return (r & 255) | ((g & 255) << 8) | ((b & 255) << 16) | ((a & 255) << 24);
}
constexpr Colour white = 0xffffffff;
struct DrawVertex {
    float x, y, z = 0, w = 1, u = 0, v = 0, q = 1;
    Colour colour = white;
};
enum class Pass { Flat, Depth, Icon };
class Canvas {
    template <class T> using Ptr = Microsoft::WRL::ComPtr<T>;
    struct Texture {
        Ptr<ID3D11ShaderResourceView> view;
        bool linear;
    };
    struct Batch {
        unsigned start, count, texture;
        Pass pass;
        D3D11_RECT clip;
    };
    Ptr<ID3D11Device> dev;
    Ptr<ID3D11DeviceContext> immediate, commands;
    Ptr<ID3D11Texture2D> target, staging;
    Ptr<ID3D11RenderTargetView> rtv;
    Ptr<ID3D11DepthStencilView> dsv;
    Ptr<ID3D11VertexShader> vs;
    Ptr<ID3D11PixelShader> ps;
    Ptr<ID3D11InputLayout> layout;
    Ptr<ID3D11SamplerState> samplers[2];
    Ptr<ID3D11DepthStencilState> depth[3];
    Ptr<ID3D11BlendState> blend[2];
    Ptr<ID3D11RasterizerState> raster;
    Ptr<ID3D11Buffer> buffer;
    unsigned capacity = 0;
    std::vector<DrawVertex> vertices;
    std::vector<Batch> batches;
    std::vector<Texture> textures;
    void append(unsigned texture, Pass pass, unsigned count);

  public:
    D3D11_RECT clip{0, 0, 640, 480};
    explicit Canvas(ID3D11Device *device);
    unsigned texture(const void *rgbaData, unsigned w, unsigned h, bool linear = false);
    void triangle(DrawVertex a, DrawVertex b, DrawVertex c, unsigned texture = 0, Pass pass = Pass::Flat);
    void quad(float x, float y, float w, float h, Colour colour = white, unsigned texture = 0, float u = 0,
              float v = 0, float du = 1, float dv = 1);
    void finish();
    ID3D11Texture2D *frame() const { return target.Get(); }
    // Only for callers using the original CPU-frame callback.
    const std::vector<unsigned> &readback();

  private:
    std::vector<unsigned> cpuPixels;
};
} // namespace dc_menu
