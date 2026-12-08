# Original Xbox on a Linux server: the first-server checklist

Written 2026-12-05 from the work on branch `xbox-x86` (holds `join4` 11f71c15). Same shape as `docs/X360_LINUX_CHECKLIST.md`; it maps
to the questions G1-G6 in `.work/READINESS_QUESTIONS.md`. Nothing here starts a server: that needs the user's word. Placeholders `<host>`,
`<bucket>`, `<game>` are the Machines page's values; never write an account id, a bucket name or a key into a file.

Server: Ubuntu 24.04 x86-64, 4 cores, 16 GB RAM, 50 GB disc, with an instance profile that reads the bucket. Judge compiler: clang 19
(`core/ccdriver.py`). This console needs no key and, for every stage up to the summary, no Ghidra: Ghidra only adds the second answer key.
Cross-check done on Windows: the runtime, the runner and 335 translated ATV3 functions (30 with x87, 51 with SSE) compile and link as a
Linux x86-64 ELF under zig's clang 21 at `-O1 -Wall -Wextra -Werror` (`.work/xboxx86/l/xc.py`); the judge gives the same verdicts with
MSVC and with clang 19 on Windows (311 PASS of 311 judged, output byte-identical). Nothing has run on Linux.

## 0. What goes up beforehand (laptop to bucket; the laptop never calls AWS, so the user or a session with his sign-in does it)

| What | Where in the bucket | Size | Why |
|------|---------------------|------|-----|
| Predator: Concrete Jungle, `.7z` holding its XISO (its map is on the disc) | `xbox/<file>.7z` | 1.5 GB | the first game: G2-G5 against the laptop2 stand-in figures |
| ATV3 Lawless: `Default.xbe` and `Default.map` in one folder | `xbox/ATV3Lawless/` | 2 MB | a loose XBE with a map beside it |
| MechAssault, `.7z` or `.iso` | `xbox/<file>` | 3.4 GB | no map: census starts, and the neighbour-kit case (4831, served by 4627) |
| XDK kits: each build's `lib` folder | `xbox/xdk-kits/<build>/lib/` | about 0.3 GB a build; held: 4361, 4627, 5344, 5849 | symbols stage; the server fetches the build the XBE's library table names, else the nearest one listed |

Keys are case-sensitive: `lib` in lower case; file names inside may be any case (the matcher looks them up without regard to case).
Do not upload `config.local.json`. A game's map travels with it only when it lies beside the XBE or on the disc.

## 1. Set-up (G1)

`Machines > Set it up` on the new server (tools/AutoOnboard/machine_setup.sh): python3.12-venv with the kit's packages, clang-19, git,
7zip, curl, Temurin 21, Ghidra. Since 2026-12-05 the check has this console's probe in the 360's shape: clang and 7-Zip (either name)
required, `ghidra-x86` (the stock x86 language, for the second answer key) optional, and a line `XBOX kits=N`; "ready" needs the
`xbox_xdk_kits` folder to exist and be in the config (the queue's settings step, `onboard_machinecfg.send`, sets it at each Onboard).
Run so far only in check mode under Git Bash (`TOOL optional ghidra-x86`, `XBOX kits=0`) and `bash -n`: not on Linux.
A machine with no disc bucket gets the one kit a game needs from the laptop (`onboard_xdksend.py`): shown on the laptop2 stand-in.
Pass: the Machines page says ready. If not: `~/dp/.work/setup/install.log`.

## 2. Fetch, disc, extract, census, symbols (G2, G3)

`Machines > Add several games` lists the consoles of `gm_srvcons.QUEUE`; the row `Xbox` takes `.iso`, `.xbe` and `.7z` and the bucket's
`xbox/` keys. Tick the game, Add, Start the queue. By hand, for a look without the Game Monitor (one bounded script over ssh):
```
cd ~/dp/.work/gm && timeout 840 ~/dp/venv/bin/python tools/AutoOnboard/autoonboard.py --project ~/dp/games/Predator --here --dedicated \
  --console xbox --name "Predator" --disc ~/dp/games/Predator/<file>.7z --coverage --until symbols
```
Pass bars, from the laptop2 stand-in (2026-12-05, Predator from its 1.5 GB `.7z`, 4 cores or more):

| Stage | Expected | Stand-in time |
|-------|----------|---------------|
| disc | XDK build 5849, 8 libraries, 2.30 GB of files, 1 map on the disc | 75 s (the unpack) |
| extract | image written, kernel imports 154, 136 with a named stub | 3.5 s |
| census | 17,097 starts, all from `Predator.map`; 0 candidates; "checks hold" | 9.2 s |
| symbols | kit 5849 (exact); 2,577 library functions named, 241 ambiguous; against the map 2,571 agree, 5 disagree | 21.9 s |

A different start count or a kit other than "5849 (exact)" is a fail: read `.work/onboard/<stage>.json` first, then `<stage>.log`.
"no kit of XDK build N" in the symbols message means the fetch did not happen: check `DP_XBOX_XDK_KITS_FROM` in the job's environment
and the bucket's `xbox/xdk-kits/` listing. The `.7z` needs 2.2 times its size free while it unpacks.

## 3. Raw C on a sample (G4, G5)

```
cd ~/dp/.work/gm && DP_ONBOARD_SAMPLE=35 timeout 840 ~/dp/venv/bin/python tools/AutoOnboard/autoonboard.py --project ~/dp/games/Predator \
  --here --dedicated --console xbox --name "Predator" --coverage --from translate --until gaps
```
Pass G4 (builds and runs at all): no `build` failure in the ledger; verdicts counted. A build failure prints the clang line; first
suspects are a clang 19 warning zig's clang 21 did not raise (`-Werror`), or `-lm`.
Pass G5 (same verdicts as Windows): the stand-in's sample of 35 gave 33 PASS, 0 FAIL, 2 no C (both `fsin`), 0 could not test; 30 judged by
xbref and Ghidra, 3 x87 functions by xbref alone. The sample list is the same on any machine (every Nth function of the scope), so the
verdicts must be equal function by function: compare `decomp/state/wave_game_translate.tsv` with the stand-in's copy
(`.work/xboxx86/w/standin`). If one differs look first at SSE (`runtime/xb_sse.h` uses host floats under strict floating point: a flag
difference between clang on Linux and on Windows shows here), then at the fault path of the runner.
A planted fault (G6): `python targets/xbox_x86/tools/xb_plants.py WS P.json` then `python tools/mutation_check.py --project WS --planted
P.json --report`: at least one plant caught, none reported as a build failure.

## 4. After each step

Record the numbers in `READINESS_QUESTIONS.md` (YES/NO with the figures). Delete `.work/onboard/pkg`, the fetched archive and
`game-data/` the same hour; copy `.work/onboard/*.json` home; the 12-hour shutdown and idle switch-off already stop the server.

## What stays unproven until a Linux run (the list)

- The runner has never executed on glibc; clang 19 on Linux has not built the judge (zig's clang 21 cross-compiled it; Windows clang 19 ran it).
- Host-float SSE arithmetic and `fenv` behaviour under Linux clang against xbref (x87 is integer-only and does not depend on the host).
- Ghidra's answer key started without `cmd` (`tools/answer_key.py`, changed for Linux, never run there) and its stock x86 language on the server.
- The kit fetch from the bucket (`DP_XBOX_XDK_KITS_FROM`: `aws s3 sync` of one build, the nearest-build listing) and the bucket listing of `xbox/` keys.
- 7-Zip's name (`7z` or `7zz`) and the unpack of an XISO archive on Ubuntu; a case-sensitive disc holding `DEFAULT.XBE` under another case.
- `config.local.json` at mode 600 with `xbox_xdk_kits`; machine_setup.sh and its new `XBOX` probe on Ubuntu.
- Whole-game time and memory on a 4-core server. On the main laptop (24 threads) the four games took 7, 16, 13 and 85 minutes whole,
  xbref alone; the Ghidra key has only run on samples of about 335 functions a game (laptop2).
