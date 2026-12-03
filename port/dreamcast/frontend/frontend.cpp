#include "frontend.h"
#include "../../base/d3d_device.h"
#include "menu/canvas.hpp"
#include "menu/renderer.hpp"
#include "startup/splash.hpp"
#include <windows.h>
#include <cstdio>
#include <stdexcept>

namespace {
constexpr int width = 640, height = 480;

struct MenuResources {
    ~MenuResources() { dc_menu::releaseRenderer(); }
};
struct Music {
    void (*callback)(const void *, unsigned);
    ~Music() {
        if (callback)
            callback(nullptr, 0);
    }
};
struct Controls {
    dc_menu::Scene scene;
    unsigned last = 0, direction = 0;
    int pressed = dc_menu::NoHit, x = -1, y = -1;
    double repeatAt = 0;
    bool tick(const DcMenuInput &p, double now, bool disc) {
        using namespace dc_menu;
        unsigned down = p.buttons & ~last;
        last = p.buttons;
        int target = p.pointer_active ? pointerTarget(scene, width, height, p.mouse_x, p.mouse_y) : NoHit;
        if (!p.pointer_active) {
            pressed = NoHit;
            x = y = -1;
        } else {
            if (x != p.mouse_x || y != p.mouse_y)
                selectTarget(scene, target, now);
            x = p.mouse_x;
            y = p.mouse_y;
        }
        if ((down & DC_BACK) || (p.pointer_active && (p.mouse_pressed & 2))) {
            pressed = NoHit;
            scene.input(Input::Back, now);
            return false;
        }
        if (down & DC_CONFIRM) {
            pressed = NoHit;
            if (disc && scene.page == Page::Home && scene.focus == Item::Play)
                return true;
            scene.input(Input::Confirm, now);
            return false;
        }
        if (p.pointer_active && (p.mouse_pressed & 1))
            pressed = target;
        if (!(p.mouse_held & 1) && pressed != NoHit) {
            int released = pressed;
            pressed = NoHit;
            if (released == target) {
                if (disc && scene.page == Page::Home && target == int(Item::Play))
                    return true;
                activateTarget(scene, target, now);
                return false;
            }
        }
        unsigned dir = p.buttons & (DC_LEFT | DC_RIGHT | DC_UP | DC_DOWN);
        if (dir && (dir != direction || now >= repeatAt)) {
            pressed = NoHit;
            scene.input(dir & DC_LEFT    ? Input::Left
                        : dir & DC_RIGHT ? Input::Right
                        : dir & DC_UP    ? Input::Up
                                         : Input::Down,
                        now);
            repeatAt = now + (dir != direction ? .34 : .14);
        }
        direction = dir;
        return false;
    }
};
} // namespace
extern "C" int dc_frontend_run_gpu(const DcFrontendHost *host, ID3D11Device *device, DcPresentTexture present,
                                   char *reason, unsigned capacity) {
    try {
        dc_menu::Canvas gpu(device);
        MenuResources resources;
        if (!dc_menu::initRenderer(gpu))
            throw std::runtime_error("Could not load menu graphics");
        Controls controls;
        ULONGLONG start;
        {
            dreamcast::Startup intro;
            Music music{host->music};
            if (music.callback) {
                unsigned bytes = 0;
                if (auto wav = dreamcast::startupWave(bytes))
                    music.callback(wav, bytes);
            }
            start = GetTickCount64();
            for (;;) {
                const auto ms = unsigned(GetTickCount64() - start);
                DcMenuInput input{};
                host->poll(&input);
                const bool playing = intro.draw(ms);
                host->present(intro.frame());
                controls.last = input.buttons;
                if (!playing || (input.buttons & (DC_CONFIRM | DC_BACK)) || input.mouse_pressed) {
                    controls.scene.selectedAt = ms * .001;
                    break;
                }
            }
        }
        for (;;) {
            const double now = (GetTickCount64() - start) * .001;
            DcMenuInput input{};
            host->poll(&input);
            if (controls.tick(input, now, host->disc_ready != 0))
                return 1;
            dc_menu::render(gpu, controls.scene, now);
            if (present)
                present(gpu.frame());
            else
                host->present(gpu.readback().data());
        }
    } catch (const std::exception &e) {
        std::snprintf(reason, capacity, "%s", e.what());
        return 0;
    }
}
extern "C" int dc_frontend_run(const DcFrontendHost *host, char *reason, unsigned capacity) {
    Microsoft::WRL::ComPtr<ID3D11Device> device;
    if (FAILED(port_open_d3d11(nullptr, PORT_D3D_OFFSCREEN, &device, nullptr, nullptr))) {
        std::snprintf(reason, capacity, "Cannot create an offscreen menu device");
        return 0;
    }
    return dc_frontend_run_gpu(host, device.Get(), nullptr, reason, capacity);
}
