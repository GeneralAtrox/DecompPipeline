# Saturn CD Player

The Windows player opens with the PAL startup and an empty CD tray. The native renderer animates the startup model, flies the ship and draws the cockpit. The PAL build uses the original decoded artwork and startup sample. It runs from a single executable.

## Source layout

| Folder | Contents |
| --- | --- |
| [startup](startup/) | Startup animation, audio synthesis, HD logo materials and editable Blender logo. |
| [menu](menu/) | HUD, ship, controls, audio transport, settings, HD artwork and Blender authoring files. |
| [capture](capture/) | Offline PAL model, texture and stereo cue exporters. |

Open the [logo model](startup/authoring/SaturnLogo.blend) or [HUD model](menu/authoring/SaturnHUD.blend) to inspect the geometry. The logo uses the evaluated geometry of the NiseSegaSaturnU lettering. All 30 lettering objects are editable meshes. Open the HUD in Blender 5.3 or later. The [HUD generator](menu/authoring/render_hud_blender.py) also rebuilds it from the PAL firmware and renders the three runtime layers.

```powershell
blender -b -P "console frontends/saturn/menu/authoring/render_hud_blender.py" -- "C:/firmware/mpr-17933.bin" "build/saturn-art"
```

The root holds the shared canvas, artwork loader and cue playback. The standalone Windows host is in `tools/`.

## Standalone build

Use Visual Studio, the Windows SDK, CMake and a Python interpreter matching the architecture of your Beetle Saturn core. Supply a local copy of the European MPR-17933 firmware.

```powershell
cmake -S "console frontends/saturn" -B build/saturn-player -DSATURN_PAL_BIOS="C:/firmware/mpr-17933.bin" -DSATURN_PAL_CORE="C:/cores/mednafen_saturn_libretro.dll"
cmake --build build/saturn-player --config Release
./build/saturn-player/Release/SaturnCDPlayer.exe
```

During preparation the core initializes the original mesh hierarchy and motion parameters. The extractor reads this model before its first visible update. Textures, palettes, camera tables, ship paths and the startup sample are decoded directly from the firmware. The executable contains the compressed assets and runs independently of the firmware and core. The startup sound is mixed in stereo using the original effect coefficients and delay taps. To reuse a prepared model, set `SATURN_PAL_MESH`. For an older model with only hide/show sounds, also set `SATURN_PANEL_SOUNDS` to its companion `PanelSounds.zlib`. A build without firmware reads the prepared `SaturnPAL.dat` from beside the executable.

Select **Open Disc** (upper left), press **Ctrl+O**, or drop a CUE sheet onto the window. You can also pass its path on the command line, optionally with `--disc`. The player reads 2352-byte raw BIN/CUE audio and mixed-mode discs and skips data tracks. A/C or Enter skips the startup. `--skip-intro` opens the player immediately.

## Startup logo resolution

The original mode draws at 330 × 256. Press **F2** during the startup to switch live to 1320 × 1024, or select **High-resolution startup logo** in the window title bar’s right-click menu. The player remembers this choice. To override it for one launch, use `--hd-logo` or `--original-logo`.

In high-resolution mode the player projects the 226 moving mesh pieces onto the larger drawing surface. It uses the original textures and flare. The supplied HD artwork is included by default. To override the remodeled planet and wordmark, set `SATURN_HD_LOGO` to the transparent 1320 × 1024 Blender render when building with the PAL assets. Set `SATURN_HD_METAL` to the matching 1280 × 448 brushed metal tile to include its fine grooves. You can also put `SaturnLogoHD.png` and `SaturnMetalHD.png` beside the executable. Without the optional render, HD mode enlarges the original finished artwork. Both modes follow the same animation and sound timing.

## CD player resolution

Press **F3** or select **High-resolution CD player** from the window title bar’s right-click menu. This switches the live menu between 330 × 256 and 1320 × 1024 and remembers the choice independently of the startup logo. Use `--hd-menu` or `--original-menu` to override it for one launch. The HD player projects the ship and both meters at the larger size, filters the rotating sky and ship textures, and smooths the contours of the original cockpit and menu graphics.

## Controls

Use the D-pad, left stick, arrow keys or mouse to select a control. A/C, Enter or left-click activates it. B, Escape or right-click goes back. Play/Pause, Z or Space toggles music in the standalone player. Tap Previous or Next to change tracks. Hold either control to search.

Click the bottom-right globe or select it with A/C to switch control panels. The nine controls follow the PAL positions, sizes and draw order for 62 fields. Each direction plays its own stereo cue. In HD the modeled marbles and raised symbols follow the same motion, and the HUD labels are typeset at the menu resolution.

On the standalone keyboard, X cycles repeat and Y stops playback. L/R skip on release or search while held. On an Xbox controller the triggers map to Saturn X/Y and the shoulder buttons skip/search.

The two meters bob at different rates when a disc is stopped. During playback each meter rotates on three axes. Its shape follows the last five readings from its audio channel, and its colour follows the peak of the last four. The native renderer uses the PAL meter mesh and palette. **Hide Controls** (upper right) pulses, the two cockpit sections slide apart, and the nine buttons drop in their PAL order. The return reverses the motion. The asset preparation step plays the confirmation and panel sequences directly through the original sound driver to produce the two stereo cues. Click or press A/B to bring it back. Hiding the panel leaves playback running.

Advanced Controls include ten-second intro scanning, repeat, shuffle, program order, A–B looping, pitch, vocal mute and surround. Scan is off on startup. In Program Sequence, select a track with Left/Right, add with A/C, remove the last entry with B and finish with Start (Space). In Pitch and Surround, Left/Right adjusts the level, B resets it and Start exits. A/C toggles vocal mute in Pitch. Right-click exits these dialogs.

System Settings includes a clock editor, six interface languages, button labels, stereo/mono and interface sounds. The standalone preferences are saved in `%LOCALAPPDATA%/Saturn CD Player/settings.ini`. The clock offset applies to the player. Memory Manager lists saves in internal memory and the memory cartridge. It supports copying saves between devices, deleting individual saves, and clearing a device. Overwriting, deleting, and clearing require confirmation. The standalone player keeps its native backup files beside settings.ini. The integrated menu uses the game’s backup files and cartridge setting.

## Embed in a Saturn port

Build the port with `--saturn-frontend`. Enable the startup with `--saturn-intro` and the player with `--saturn-menu`. Use `--saturn-intro-hd` to launch the port with the high-resolution intro. Use `--saturn-menu-hd` for the high-resolution CD player. Older command lines that supply capture paths are accepted. The embedded frontend uses the port's window, volume and settings. Start Application hands a game disc over to its port.

Place the generated `SaturnPAL.dat` beside the integrated game's executable to enable the PAL assets. The standalone executable embeds the same pack.

The finished logo, flash and font have been compared against PAL reference output. The settled logo matches at native resolution. The moving polygons, ship lighting, selection animation, cube motion and settings screens still differ. The startup stereo mix has measurable timing and level differences. Current asset packs include the original PAL navigation and confirmation cues. The hide and return sounds come from the PAL instrument bank when built with a current prepared model. Older packs retain the synthesized cues.
