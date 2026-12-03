/* Device selection shared by the window presenter and hosts that only consume CPU frames. */
#pragma once
#include <d3d11.h>

enum PortD3DMode { PORT_D3D_HARDWARE, PORT_D3D_WARP, PORT_D3D_OFFSCREEN };

static inline HRESULT port_open_d3d11(IDXGIAdapter *adapter, enum PortD3DMode mode, ID3D11Device **device,
                                      D3D_FEATURE_LEVEL *level, ID3D11DeviceContext **context)
{
    const D3D_FEATURE_LEVEL levels[] = { D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0 };
    D3D_DRIVER_TYPE type = mode == PORT_D3D_WARP ? D3D_DRIVER_TYPE_WARP :
                           adapter ? D3D_DRIVER_TYPE_UNKNOWN : D3D_DRIVER_TYPE_HARDWARE;
    HRESULT hr = D3D11CreateDevice(adapter, type, NULL, 0, levels, 2, D3D11_SDK_VERSION, device, level, context);
    if (FAILED(hr) && mode == PORT_D3D_OFFSCREEN)
        hr = D3D11CreateDevice(NULL, D3D_DRIVER_TYPE_WARP, NULL, 0, levels, 2, D3D11_SDK_VERSION, device, level, context);
    return hr;
}
