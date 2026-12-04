# Console frontends

Both consoles keep their startup animation in `startup/`, their interactive menus in `menu/`, and the scripts that prepare local assets in `capture/`. Clone the full repository to build them with the shared port code.

| Console | How it was made |
| --- | --- |
| [Dreamcast](dreamcast/) | C++ draws the spiral, moving dot and lettering measured from the original Dreamcast boot. The 3D menu uses models, textures and selection animations extracted from the BIOS, with additional layers prepared from Flycast captures. |
| [Saturn](saturn/) | C renders the PAL startup and CD player from decoded firmware assets. The HD logo, cockpit and controls were rebuilt in Blender. |

**Editable Saturn models** · [Startup logo](saturn/startup/authoring/SaturnLogo.blend) · [CD player HUD](saturn/menu/authoring/SaturnHUD.blend) · [HUD generation scripts](saturn/menu/authoring/)
