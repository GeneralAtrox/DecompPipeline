#include "splash.hpp"
#include <windows.h>
#include <compressapi.h>

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>

extern "C" IMAGE_DOS_HEADER __ImageBase;
namespace dreamcast {
namespace {
constexpr int width = 640, height = 476, tileWidth = 8, tileHeight = 4;
constexpr int columns = width / tileWidth, bands = height / tileHeight;
HINSTANCE module() { return reinterpret_cast<HINSTANCE>(&__ImageBase); }

} // namespace
Startup::Startup() : pixels(640 * 480, 0xff000000u) {
    HRSRC res = FindResourceW(module(), L"DREAMCAST_BOOT", MAKEINTRESOURCEW(10));
    auto data = static_cast<const BYTE *>(LockResource(LoadResource(module(), res)));
    DWORD size = SizeofResource(module(), res), bytes = 0;
    if (!data || size <= 4)
        throw std::runtime_error("Missing Dreamcast boot artwork");
    std::memcpy(&bytes, data, 4);
    if (bytes < 16 || bytes > 32 * 1024 * 1024)
        throw std::runtime_error("Invalid boot resource");
    storage.resize((bytes + 3) / 4);
    DECOMPRESSOR_HANDLE decoder;
    if (!CreateDecompressor(COMPRESS_ALGORITHM_LZMS, nullptr, &decoder))
        throw std::runtime_error("Cannot initialise boot artwork");
    SIZE_T written = 0;
    BOOL ok = Decompress(decoder, data + 4, size - 4, storage.data(), bytes, &written);
    CloseDecompressor(decoder);
    if (!ok || written != bytes)
        throw std::runtime_error("Invalid compressed boot artwork");
    auto header = storage.data();
    duration = header[0];
    frames = header[1];
    const size_t rowCount = header[2], tileCount = header[3];
    if (!frames ||
        16ull + frames * (4ull + bands * 2) + rowCount * columns * 2 + tileCount * tileWidth * tileHeight * 2 !=
            bytes)
        throw std::runtime_error("Invalid boot frame table");
    times = header + 4;
    maps = reinterpret_cast<const std::uint16_t *>(times + frames);
    rows = maps + size_t(frames) * bands;
    tiles = rows + rowCount * columns;
}

void Startup::unpack(unsigned frame) {
    const WORD *map = maps + frame * bands;
    for (int band = 0; band < bands; ++band) {
        const WORD *row = rows + map[band] * columns;
        for (int x = 0; x < columns; ++x) {
            const WORD *tile = tiles + row[x] * tileWidth * tileHeight;
            for (int y = 0; y < tileHeight; ++y) {
                auto dest = pixels.data() + (2 + band * tileHeight + y) * width + x * tileWidth;
                for (int k = 0; k < tileWidth; ++k) {
                    DWORD p = *tile++;
                    dest[k] = 0xff000000 | ((p & 0xf800) << 8) | ((p & 0x07e0) << 5) | ((p & 31) << 3);
                }
            }
        }
    }
}

const void *startupWave(unsigned &bytes) {
    auto res = FindResourceW(module(), L"DREAMCAST_STARTUP", L"WAVE");
    bytes = SizeofResource(module(), res);
    return res ? LockResource(LoadResource(module(), res)) : nullptr;
}

bool Startup::draw(unsigned ms) {
    auto next = std::upper_bound(times, times + frames, ms);
    const auto frame = next == times ? 0u : unsigned(next - times - 1);
    if (frame != previous) {
        unpack(frame);
        previous = frame;
    }
    return ms < duration;
}
} // namespace dreamcast
