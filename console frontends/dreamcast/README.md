# Dreamcast startup and system menu

A native Dreamcast port can show the orange startup animation, play its stereo jingle, and open the interactive 3D system menu in the game's window. The 3D menu draws on the port's Direct3D 11 device at the original 640Ã—480 resolution. The shared presenter scales the finished texture to the game window. Choose **Play** to start the loaded game. **File**, **Music**, and **Settings** open the recreated system screens. The menu's two virtual cards and settings last for the menu session. The Music screen represents an empty audio drive.

## Build and run

Use the normal Windows x86 port build with the prepared assets in a local folder. One folder can serve several game builds.

```text
local-assets/
  menu/     menu-art.bin, menu-surface.bin, cloud-motion.bin, submenu-art.bin, menu-*.wav
  startup/  startup.wav
```

From the DecompPipeline checkout, replace GAME with the folder containing game.json and ASSETS with the local folder shown above.

```powershell
python port/tools/build.py --game GAME --dreamcast-frontend ASSETS
& "GAME/build/x86/port.exe" --disc "PATH/TO/GAME.cue" --dreamcast-menu
```

Keep the generated dreamcast_frontend.dll beside port.exe. The option is off by default. Headless runs, scripted input, fixed-clock runs and replays go straight to the game. For direct CMake builds, enable PORT_DREAMCAST_FRONTEND and set DC_MENU_ASSETS and DC_STARTUP_ASSETS to the two input directories.

The startup renderer draws vector outlines and moves each letter and the dot using measurements from the original 1.01d boot. In `startup/logo.hpp`, `LogoStyle` controls the spiral colour and reveal duration. The original reveal takes 968 ms and the menu handoff is at 11,732 ms.

## Controls

Hover over an icon, label or submenu option to move the selection and start its focus animation. Left-click the target to activate it. Right-click goes back. A controller uses the D-pad or left stick to move, A to select and B to return. A keyboard uses the arrow keys, Enter and Backspace. Confirm or Back also skips the intro. The jingle and menu sounds use the port's volume and mute controls.

## Asset preparation

The capture scripts target the 1.01d BIOS with SHA-1 `8951d1bb219ab2ff8583033d2119c899cc81f18c`. The repository contains the renderer and exporters. Supply your own BIOS and Flycast workbench captures to regenerate the local assets. The built frontend reads the prepared resources from its DLL at runtime.

| Output | Local source and exporter in capture/ |
|---|---|
| menu-art.bin | Run extract_scene.py with the BIOS path and output path to recover the home models, textures and selection tracks. |
| menu-surface.bin | Run extract_surface.py with a menu draw capture, its render generation, the output path, a second clock capture and its displayed timestamp. Include vertices and texture bytes in both captures. |
| cloud-motion.bin | Run capture_cloud_motion.lua on the no-disc menu, then pass its cloud-strips.bin and the output path to extract_cloud_motion.py. |
| submenu-art.bin | Run extract_submenus.py with the BIOS, submenu draw-capture directory, output path and six locale prefixes in Japanese, English, German, French, Spanish, Italian order. The exporter names the individual screens it reads. |
| menu-*.wav | Run `extract_menu_audio.py OUT --move MOVE.sqlite --open OPEN.sqlite --back BACK.sqlite --empty EMPTY.sqlite`. Record one action per file with the AICA mixer and sample frames enabled, leaving silence on both sides. At Home, move focus, open File, return from File, and choose Play with an empty drive, respectively. Place the exported WAVs beside menu-art.bin and reconfigure the build to embed them. Older artwork-only folders still build with silent menu controls. |
| startup.wav | Run extract_boot.py with a synchronized startup scanout and stereo mixer SQLite capture and the startup output directory. Capture scanout dimensions and AICA mixer samples from before the first picture through the video reset. |

To regenerate the included startup outlines and motion, run `python capture/measure_logo.py boot-mixer.sqlite startup/boot_measurements.inc` from this folder. Use a complete 1.01d boot capture with RGB565 framebuffer bytes enabled. This offline step uses NumPy and OpenCV.

The asset exporters use Python on Windows, NumPy and Pillow. The startup playback and menu use the Windows SDK. The submenu artwork comes from captures. Frame-for-frame motion and transitions in the submenus remain unverified.
