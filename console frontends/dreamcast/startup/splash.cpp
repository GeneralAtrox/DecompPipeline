#include "splash.hpp"
#include "logo.hpp"
#include <windows.h>
#include <gdiplus.h>
#include <stdexcept>

extern "C" IMAGE_DOS_HEADER __ImageBase;
namespace dreamcast {
Startup::Session::Session() {
    Gdiplus::GdiplusStartupInput input;
    if (Gdiplus::GdiplusStartup(&token,&input,nullptr) != Gdiplus::Ok)
        throw std::runtime_error("Cannot initialise Dreamcast logo drawing");
}
Startup::Session::~Session() { Gdiplus::GdiplusShutdown(token); }

Startup::Startup() : pixels(640 * 480),
    surface(640,480,640*4,PixelFormat32bppRGB,reinterpret_cast<BYTE*>(pixels.data())),
    graphics(&surface) {
    if (graphics.GetLastStatus() != Gdiplus::Ok)
        throw std::runtime_error("Cannot draw Dreamcast startup surface");
}

bool Startup::draw(unsigned ms) {
    // Reuse the host's pixel buffer while the picture holds still.
    unsigned sample = startupSample(ms);
    if (sample != previous) {
        drawLogo(graphics,0,0,640,480,sample);
        graphics.Flush(Gdiplus::FlushIntentionSync);
        previous = sample;
    }
    return ms < startupDurationMs();
}

const void* frontendWave(const wchar_t* name, unsigned& bytes) {
    HINSTANCE module = reinterpret_cast<HINSTANCE>(&__ImageBase);
    auto res = FindResourceW(module,name,L"WAVE");
    bytes = res ? SizeofResource(module,res) : 0;
    return res ? LockResource(LoadResource(module,res)) : nullptr;
}
} // namespace dreamcast
