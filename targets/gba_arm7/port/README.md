# GBA ARM7 port

This kit runs translated GBA code against the GBA bus and renders a 240×160
frame through the shared Windows port host. The host handles controller
bindings, Tab fast-forward, Game Speed, and audio output. The kit detects
SRAM, 64 KiB Flash, 128 KiB Flash, and EEPROM from the cartridge library
marker. DMA3 command length distinguishes the two EEPROM capacities.
Saves are keyed by the cartridge's four-byte game code under the host's
save directory.

From the DecompPipeline root, translate a cartridge image and link the result.
Pass extra entry points to the translator for indirect targets it cannot
discover, such as a guest IRQ handler.

~~~powershell
py -3.12 targets/gba_arm7/translator/gba_translate.py game.gba --out game_arm.c
py -3.12 targets/gba_arm7/port/tools/gba_port_build.py --exe build/gba_port.exe --write-launcher --rom game.gba game_arm.c
build/gba_port.exe --rom game.gba --headless --warp --fixed-clock 1 --frames 1 --fcap-pack build/pack:1 --audio-dump build/audio.wav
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

The mGBA oracle compares the capture pack's final PNG with a 240×160
screenshot from the same emulator frame. Supply an existing mGBA screenshot
or pass `--rom` and `--step run:N` to capture one with the headless
mGBA-based `gba-walk` helper on PATH.

~~~powershell
py -3.12 targets/gba_arm7/port/tools/gba_mgba_oracle.py --probe laptop2
py -3.12 targets/gba_arm7/port/tools/gba_mgba_oracle.py build/pack mgba.png
~~~

The GPIO RTC uses the host clock, including the base's deterministic
`--fixed-clock` calendar in headless replays. The APU mixes PSG and Direct
Sound at 32,768 Hz and can capture WAV without opening an audio device.
The translator ABI advances time at bus and dispatch boundaries. BIOS calls
are high-level implementations, with hardware vectors in the runtime check.
