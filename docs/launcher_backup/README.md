# Launcher backup

A copy of the launcher scripts, taken on 2026-11-02, because `C:\Projects\DreamCast\play` has no GitHub remote. It's a backup only: the running copy stays at `C:\Projects\DreamCast\play`, and nothing here is run or kept in step. It names machines and paths, so it stays out of the public line.

| Here | Running copy |
|---|---|
| `launch.py`, `saturn_local.py` | `C:\Projects\DreamCast\play\` |
| `live\live_push.py`, `live\gitssh.py` | `C:\Projects\DreamCast\play\live\` |
| `play.gitignore` | `C:\Projects\DreamCast\play\.gitignore` |
| `Lodoss`, `PowerStone2`, `Spawn`, `ToyCommander` `\Start Game.bat` | each game's folder in `C:\Projects\DreamCast` (`Spawn In the Demon's Hand` for Spawn) |
| `Robopit\Start Game.bat` | `C:\Projects\SegaSaturn\Robopit\` |
| `MegaMan10\Start Game.bat` | `C:\Projects\Xbox360\MegaMan10Port\` |

To restore, copy a file back to the path in the table, naming `play.gitignore` `.gitignore`. `launch.py` is the working file as it was running, including changes not committed in play's own repository.
