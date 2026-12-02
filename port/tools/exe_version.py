"""The game's exe's version resource: FileDescription and ProductName set to the game's full name, which Task Manager, the
taskbar and the volume mixer show for the exe (without one they show the file's name, "game"; the user, 2026-11-25).

Nearest existing: none in the kit (no exe had a resource); base/host_app_name.cpp names the running window and audio
session, this the file itself. A build writes the .rc with rc_text and compiles it with rc in its Visual Studio
environment (build_saturn.py); the Dreamcast's CMake build, build_gc.py and build_native.py are work orders.

  exe_version.py NAME OUT.rc     writes the .rc (for a build that runs rc itself)
"""
import pathlib
import re
import sys


def game_name(gen_dir, define):
    """The game's name from a generated header's #define (SAT_GAME_NAME in sat_game.h), or None."""
    for h in sorted(pathlib.Path(gen_dir).glob("*.h")):
        m = re.search(r'#define\s+' + define + r'\s+"((?:[^"\\]|\\.)*)"', h.read_text(encoding="utf-8", errors="replace"))
        if m:
            return bytes(m.group(1), "utf-8").decode("unicode_escape")
    return None


def rc_text(name, exe_name="game.exe"):
    q = name.replace('"', '""')
    return f"""#pragma code_page(65001)
#include <winver.h>
1 VERSIONINFO
FILEVERSION 1,0,0,0
PRODUCTVERSION 1,0,0,0
FILEOS VOS_NT_WINDOWS32
FILETYPE VFT_APP
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904b0"
    BEGIN
      VALUE "FileDescription", "{q}"
      VALUE "ProductName", "{q}"
      VALUE "InternalName", "{pathlib.Path(exe_name).stem}"
      VALUE "OriginalFilename", "{exe_name}"
      VALUE "FileVersion", "1.0.0.0"
      VALUE "ProductVersion", "1.0.0.0"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
"""


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    pathlib.Path(sys.argv[2]).write_text(rc_text(sys.argv[1]), encoding="utf-8")
