# GBA ARM7 port

This kit runs translated GBA code against the GBA bus and renders a 240×160
frame through the shared Windows port host. The host handles controller
bindings, Tab fast-forward, Game Speed, and audio output. The kit detects
SRAM, 64 KiB Flash, and 128 KiB Flash from the cartridge library marker.
Saves are keyed by the cartridge's four-byte game code under the host's
save directory.

From the DecompPipeline root, translate a cartridge image and link the result.
Pass extra entry points to the translator for indirect targets it cannot
discover, such as a guest IRQ handler.

~~~powershell
py -3.12 targets/gba_arm7/translator/gba_translate.py game.gba --out game_arm.c
py -3.12 targets/gba_arm7/port/tools/gba_port_build.py --exe build/gba_port.exe game_arm.c
build/gba_port.exe --rom game.gba --headless --warp --fixed-clock 1 --frames 1 --fcap-pack build/pack:1
~~~

The frame capture writes **gba_scanlines.bin**. It stores LCD registers and
effective affine references on all 160 lines, plus initial VRAM, palette RAM,
and OAM and replacement data for banks that change between lines. This
preserves the visible effects of HBlank DMA and other writes between scanlines.

~~~powershell
py -3.12 targets/gba_arm7/port/tools/gba_gpu_oracle.py --build --pack build/pack --exe build/gba_gpu_replay.exe --out build/replayed.rgba --heatmap build/diff.png
py -3.12 -W error -m unittest tests/test_gba_gpu_oracle.py
~~~

The replay player needs no window or GPU. It also accepts a raw pack path and an
output path directly. The oracle compares all four RGBA8 channels exactly and
reports the first differing pixel. Hardware behavior is based on [GBATEK](https://rust-console.github.io/gbatek-gbaonly/).

Verification covers scanline rendering and representative hardware operations.
The current translator ABI advances time at bus and dispatch boundaries.
CPU instruction timing, partially rendered scanlines, and cartridge
peripherals beyond SRAM and Flash are outside this model. Audio uses a basic
PSG mixer, and the BIOS interface implements the listed HLE entry points rather
than running a BIOS ROM.
