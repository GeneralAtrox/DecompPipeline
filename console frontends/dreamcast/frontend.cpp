#include "frontend.h"
#include "d3d_device.h"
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
struct MenuAudio {
    void (*callback)(const void *, unsigned);
    void play(const wchar_t *name) const {
        if (!callback) return;
        unsigned bytes = 0;
        if (auto wav = dreamcast::frontendWave(name, bytes))
            callback(wav, bytes);
    }
    ~MenuAudio() {
        if (callback)
            callback(nullptr, 0);
    }
};
struct Controls {
    dc_menu::Scene scene;
    unsigned last = 0, direction = 0;
    int pressed = dc_menu::NoHit, x = -1, y = -1;
    double repeatAt = 0;
    bool tick(const DcMenuInput &p, double now, bool disc, const MenuAudio &audio) {
        using namespace dc_menu;
        unsigned down = p.buttons & ~last;
        last = p.buttons;
        int target = p.pointer_active ? pointerTarget(scene, width, height, p.mouse_x, p.mouse_y) : NoHit;
        if (!p.pointer_active) {
            pressed = NoHit;
            x = y = -1;
        } else {
            if ((x != p.mouse_x || y != p.mouse_y) && selectTarget(scene, target, now))
                audio.play(L"DC_MENU_MOVE");
            x = p.mouse_x;
            y = p.mouse_y;
        }
        if ((down & DC_BACK) || (p.pointer_active && (p.mouse_pressed & 2))) {
            pressed = NoHit;
            auto previousPage = scene.page;
            scene.input(Input::Back, now);
            if (scene.page != previousPage) audio.play(L"DC_MENU_BACK");
            return false;
        }
        bool confirm = (down & DC_CONFIRM) != 0;
        bool click = false;
        if (confirm) pressed = NoHit;
        else {
            if (p.pointer_active && (p.mouse_pressed & 1)) pressed = target;
            if (!(p.mouse_held & 1) && pressed != NoHit) {
                click = pressed == target;
                pressed = NoHit;
            }
        }
        if (confirm || click) {
            bool play = scene.page == Page::Home && (click ? target == int(Item::Play) : scene.focus == Item::Play);
            if (play && disc) return true;
            auto previousPage = scene.page;
            if (click) activateTarget(scene, target, now);
            else scene.input(Input::Confirm, now);
            if (play) audio.play(L"DC_MENU_EMPTY");
            else if (scene.page != previousPage)
                audio.play(scene.page == Page::Home ? L"DC_MENU_BACK" : L"DC_MENU_OPEN");
            return false;
        }
        unsigned dir = p.buttons & (DC_LEFT | DC_RIGHT | DC_UP | DC_DOWN);
        if (dir && (dir != direction || now >= repeatAt)) {
            pressed = NoHit;
            auto previousFocus = scene.focus;
            int previousCursor = scene.cursor;
            scene.input(dir & DC_LEFT    ? Input::Left
                        : dir & DC_RIGHT ? Input::Right
                        : dir & DC_UP    ? Input::Up
                                         : Input::Down,
                        now);
            if (scene.focus != previousFocus || scene.cursor != previousCursor) audio.play(L"DC_MENU_MOVE");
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
        MenuAudio audio{host->music};
        {
            dreamcast::Startup intro;
            audio.play(L"DREAMCAST_STARTUP");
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
        if (audio.callback) audio.callback(nullptr, 0);
        for (;;) {
            const double now = (GetTickCount64() - start) * .001;
            DcMenuInput input{};
            host->poll(&input);
            if (controls.tick(input, now, host->disc_ready != 0, audio)) {
                // Let the host finish the confirmation while it hands off to the game.
                if (audio.callback) audio.callback(nullptr, 0);
                audio.play(L"DC_MENU_OPEN");
                audio.callback = nullptr;
                return 1;
            }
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
