#include "frontend.h"
#include "menu/renderer.hpp"
#include "startup/splash.hpp"
#include <windows.h>
#include <gdiplus.h>
#include <gl/GL.h>
#include <cstdio>
#include <cstring>
#include <vector>
#include <stdexcept>

namespace {
constexpr int width = 640, height = 480;

// Render into a top-down Windows bitmap. The kit presents its pixels in the game's existing window.
struct Surface {
    HDC dc = CreateCompatibleDC(nullptr);
    HBITMAP bitmap = nullptr;
    HGDIOBJ previous = nullptr;
    HGLRC gl = nullptr;
    HGLRC oldGL = wglGetCurrentContext();
    HDC oldDC = wglGetCurrentDC();
    unsigned *pixels = nullptr;
    ULONG_PTR gdi = 0;
    bool initialized = false;
    void (*music)(const void *, unsigned) = nullptr;
    void open() {
        BITMAPINFO info{};
        info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        info.bmiHeader.biWidth = width;
        info.bmiHeader.biHeight = -height;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, reinterpret_cast<void **>(&pixels), nullptr, 0);
        if (!dc || !bitmap)
            throw std::runtime_error("Could not create menu bitmap");
        previous = SelectObject(dc, bitmap);
        PIXELFORMATDESCRIPTOR pf{};
        pf.nSize = sizeof pf;
        pf.nVersion = 1;
        pf.dwFlags = PFD_DRAW_TO_BITMAP | PFD_SUPPORT_OPENGL | PFD_SUPPORT_GDI;
        pf.iPixelType = PFD_TYPE_RGBA;
        pf.cColorBits = 32;
        pf.cDepthBits = 24;
        int format = ChoosePixelFormat(dc, &pf);
        if (!format || !SetPixelFormat(dc, format, &pf) || !(gl = wglCreateContext(dc)) ||
            !wglMakeCurrent(dc, gl))
            throw std::runtime_error("Could not create off-screen menu graphics context");
        Gdiplus::GdiplusStartupInput init;
        if (Gdiplus::GdiplusStartup(&gdi, &init, nullptr) != Gdiplus::Ok)
            throw std::runtime_error("Could not start GDI+");
        if (!(initialized = dc_menu::initRenderer()))
            throw std::runtime_error("Could not load menu graphics");
    }
    void stopMusic() {
        if (music) {
            music(nullptr, 0);
            music = nullptr;
        }
    }
    ~Surface() {
        stopMusic();
        if (initialized)
            dc_menu::releaseRenderer();
        if (gl) {
            wglMakeCurrent(oldDC, oldGL);
            wglDeleteContext(gl);
        }
        if (gdi)
            Gdiplus::GdiplusShutdown(gdi);
        if (previous)
            SelectObject(dc, previous);
        if (bitmap)
            DeleteObject(bitmap);
        if (dc)
            DeleteDC(dc);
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
extern "C" int dc_frontend_run(const DcFrontendHost *host, char *reason, unsigned capacity) {
    try {
        Surface surface;
        surface.open();
        Controls controls;
        std::vector<unsigned> menuPixels(width * height);
        bool intro = true;
        if (host->music) {
            unsigned bytes = 0;
            const void *wav = dreamcast::startupWave(bytes);
            if (wav) {
                surface.music = host->music;
                surface.music(wav, bytes);
            }
        }
        const auto start = GetTickCount64();
        for (;;) {
            auto frame = GetTickCount64();
            unsigned ms = unsigned(frame - start);
            double now = (frame - start) * .001;
            DcMenuInput p{};
            host->poll(&p);
            if (intro) {
                Gdiplus::Graphics g(surface.dc);
                intro = dreamcast::draw(g, 0, 0, width, height, ms) && !(p.buttons & (DC_CONFIRM | DC_BACK)) &&
                        !p.mouse_pressed;
                g.Flush(Gdiplus::FlushIntentionSync);
                GdiFlush();
                controls.last = p.buttons;
                host->present(surface.pixels);
                if (!intro) {
                    surface.stopMusic();
                    controls.scene.selectedAt = now;
                }
            } else {
                if (controls.tick(p, now, host->disc_ready != 0))
                    return 1;
                dc_menu::render(controls.scene, width, height, now);
                glFinish();
                // Windows software OpenGL writes bottom row first even on a top-down DIB.
                for (int row = 0; row < height; ++row)
                    std::memcpy(menuPixels.data() + row * width, surface.pixels + (height - row - 1) * width,
                                width * sizeof(unsigned));
                host->present(menuPixels.data());
            }
        }
    } catch (const std::exception &e) {
        std::snprintf(reason, capacity, "%s", e.what());
        return 0;
    }
}
