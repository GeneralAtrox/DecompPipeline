#pragma once
#include <cstdint>
#include <vector>

namespace dreamcast {
class Startup {
    std::vector<std::uint32_t> storage, pixels;
    const std::uint32_t *times;
    const std::uint16_t *maps, *rows, *tiles;
    unsigned frames, duration, previous = ~0u;
    void unpack(unsigned frame);

  public:
    Startup();
    bool draw(unsigned elapsedMs);
    const unsigned *frame() const { return pixels.data(); }
};
const void *startupWave(unsigned &bytes);
} // namespace dreamcast
