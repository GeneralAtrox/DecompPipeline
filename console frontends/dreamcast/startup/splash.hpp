#pragma once
#include <windows.h>
#include <gdiplus.h>
#include <vector>

namespace dreamcast {
class Startup {
    // Keep GDI+ alive until both drawing objects have been destroyed.
    struct Session {
        ULONG_PTR token{};
        Session();
        ~Session();
    } session;
    std::vector<unsigned> pixels;
    Gdiplus::Bitmap surface;
    Gdiplus::Graphics graphics;
    unsigned previous = ~0u;

  public:
    Startup();
    Startup(const Startup&) = delete;
    Startup& operator=(const Startup&) = delete;
    bool draw(unsigned elapsedMs);
    const unsigned* frame() const { return pixels.data(); }
};
const void* frontendWave(const wchar_t* name, unsigned& bytes);
} // namespace dreamcast
