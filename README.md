# DecompPipeline

Turns a game's machine code into C that behaves exactly like the original, one function at a time, and builds that
C into a native port.

- **Translator first.** Each CPU's translator writes C for every function. A judge runs the original code in an
  emulator and the C on the same inputs, and gives one verdict: PASS or FAIL. Locked-down agents only fix what fails.
  No particular agent program is needed: without one, each fix is a job folder any agent or person can take.
- **Targets:** Dreamcast SH-4, Saturn SH-2, GameCube PowerPC, Xbox 360 PowerPC (`targets/`).
- **Port kit:** `port/` builds a game's C as a native program ([port/README.md](port/README.md)).
- [Console frontends](console%20frontends/) contains the Dreamcast and Saturn startup animations and interactive menus.
- **No game data here.** Each game is its own workspace folder.

This repository is run by agents. Everything they need, and the full reference, is in **[AGENTS.md](AGENTS.md)**.
A new game, from disc to port: [docs/NEW_GAME.md](docs/NEW_GAME.md). Progress at a glance: run `Dashboard.bat`
([docs/DASHBOARD.md](docs/DASHBOARD.md)).
Optimisation lessons that apply to other projects too: [docs/OPTIMISATION_PLAYBOOK.md](docs/OPTIMISATION_PLAYBOOK.md).

Needs Python 3.12, a JDK that matches the Ghidra release (21 for Ghidra 12.1.x; see docs/NEW_GAME.md step 0), Ghidra 12 and Visual Studio 2022 (C++). `python -m pip install -r requirements.txt`; machine
paths go in a git-ignored `config.local.json`.
