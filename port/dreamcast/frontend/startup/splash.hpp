#pragma once

namespace Gdiplus { class Graphics; }

namespace dreamcast {
// Draw at the elapsed millisecond. Returns true while another visual frame is due.
bool draw(Gdiplus::Graphics& target, int x, int y, int width, int height, unsigned elapsedMs);
// The host plays the recording through its normal volume and mute controls.
const void* startupWave(unsigned& bytes);
}
