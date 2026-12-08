# Xbox 360 on a Linux server: the first-server checklist

Written 2026-12-05 from a read of the 360 route (branch `x360-linux-audit`, cut from `join4`). It maps to readiness questions C3, C4 and D1-D5
in `.work/READINESS_QUESTIONS.md`. Nothing here starts a server: that needs the user's word. Placeholders `<host>`, `<bucket>`, `<game>` are
the Machines page's values; never write the account id, the bucket name or a key into a file.

Server: Ubuntu 24.04 x86-64, 4 cores, 16 GB RAM, 100 GB disc, with an instance profile that reads the bucket (as the Dreamcast servers do).
Judge compiler: clang 19 (`core/ccdriver.py`). Cross-check on Windows before this list: the runtime and 14 translated Too Human functions compile
and link as Linux ELF under zig's clang with glibc headers at `-Wall -Wextra -Werror` (`.work/x360linuxaudit/xc.py`); nothing has run on Linux.

## 0. What goes up beforehand (laptop to bucket; the laptop never calls AWS, so the user or a session with his sign-in does it)

| What | Where in the bucket | Size | Why |
|------|---------------------|------|-----|
| Too Human, loose `.iso` | `xbox360/TooHuman/Too Human (Japan, Europe)/<name>.iso` | 7.8 GB | T3's one game (C3, C4, D3, D4) |
| The six archives already uploading: Full Auto 6.2, Kameo 6.8, Soulcalibur IV 6.6, Viva Pinata 5.8, Renegade Ops 1.8, Puzzle Quest 2 0.4 GB | `xbox360/<file>.7z` | 27.6 GB | later games; each `.7z` holds one `.iso` (XBLA ones: an extension-less STFS package) |
| XDK kit: Too Human links build **6995** only: `6995/lib/xbox/*.lib` | `xbox360/xdk-kits/6995/lib/xbox/` | 1.3 GB | symbols stage names library functions |
| Other games' kits | same layout | 0.65-1.8 GB per build | Not known until each XEX's library table is read: run symbols once with no kit; its message says `no kit of XDK build N`. Upload only those builds' `lib/xbox`. Seven games: about 4-9 GB |
| Symbol sets | not uploaded | | a server project with no `reference/` folder simply has no symbol sets (fixed 2026-12-05) |

Kit folder names may be any case (`Lib/Xbox`, `XAPOBase.lib`): the matcher now finds them on Linux (xdkfp.ci).
Do not upload the retail key (the Game Monitor sends it, step 2). Do not upload `config.local.json`.
The kit of a build is fetched by the server itself, when a queued game's library table names it: `aws s3 sync s3://<bucket>/xbox360/xdk-kits/<build>/lib/xbox/`
into `~/dp/kits/<build>/lib/xbox` (onboard_xdklib.fetch_kit; the queue's job carries the place as DP_XDK_KITS_FROM). Keys are case-sensitive: `lib/xbox` in lower case.

## 1. Set-up (D1)

`Machines > Set it up` on the new server (tools/AutoOnboard/machine_setup.sh). It installs python3.12-venv + numpy/Pillow/networkx/psutil/pycparser/
zstandard, clang-19, git, unzip, 7zip, curl, Temurin 21, Ghidra 12.1.2, and writes `~/dp/config.local.json` (mode 600) with
`ghidra_home java_home cc sevenzip xdk_kits` (`xdk_kits` = `~/dp/kits`, made empty). Since 2026-12-05 the check also has the 360 extras as tools of its
own, so "ready" means they are there: `ghidra-ppc` (the stock PowerPC:BE:64:64-32addr language), `libcrypto` (OpenSSL: the fast XEX decrypt), `7-zip`
under either name (`7z` or `7zz`); a machine with a disc bucket also needs `aws-cli`. The check prints `X360 key=yes|no kits=N` (never a value).
Pass: the Machines page says the machine is ready; `ssh <host> 'bash -c "grep -c . ~/dp/.work/setup/install.log"'` only if it does not.
If it fails: `~/dp/.work/setup/install.log`. Not yet run on Linux: this script's new probes were only syntax-checked and run in check mode under Git Bash.

## 2. The retail key and the kit folder (nothing prints a key)

No hand step since 2026-12-05. At each Onboard of an Xbox 360 game the Game Monitor's queue (gm_srvjob.prepare, after the kit sync) calls
`onboard_machinecfg.send`: this laptop's `xex_retail_key` goes inside the script text on ssh's standard input to the server's python, which merges it into
`~/dp/.work/gm/config.local.json` and `~/dp/config.local.json` (both mode 600) and sets `xdk_kits` when the machine has none. The key is never an argument,
never printed and never logged; the call answers true/false per key. If it cannot be sent, the catalog inputs are made on the laptop and sent instead
(`--inputs`, t2-proof), which needs the disc unpacked on the laptop.
Check, printing no value: `ssh <host> 'python3 -c "import json,os;f=os.path.expanduser(\"~/dp/config.local.json\");c=json.load(open(f));print({k:bool(c.get(k)) for k in (\"xex_retail_key\",\"xdk_kits\",\"cc\")}, oct(os.stat(f).st_mode)[-3:])"'`
Pass: all True and `600`. Stand-in proof on laptop2 (Windows), 2026-12-05: see READINESS_QUESTIONS.md D2; the mode-600 part can only be shown on Linux.

## 3. Fetch and disc stage (D2)

Since 2026-12-05 the Game Monitor's queue takes Xbox 360 games: `Machines > Add several games` lists the consoles of one table
(tools/GameMonitor/app/gm_srvcons.py QUEUE: Dreamcast and Xbox 360), with the `.7z` archives lying in `Integrations\Xbox360` and the `xbox360/` keys of
the bucket's last listing. A 360 `.7z` is never unpacked on the laptop: with a disc bucket the server fetches and unpacks it, without one it is sent as it
is and the disc stage unpacks it. Tick the game, Add, Start the queue. The by-hand route below is only for a look without the Game Monitor.
```
ssh <host> 'mkdir -p ~/dp/games/TooHuman && aws s3 cp "s3://<bucket>/xbox360/TooHuman/Too Human (Japan, Europe)/<name>.iso" ~/dp/games/TooHuman/ --only-show-errors; ls -l ~/dp/games/TooHuman'
```
No `reference/` folder is needed: a project outside `Integrations` with none has no symbol sets, and the XDK library names still apply. Pass: the file's size equals the laptop's 7,835,492,352-class size; for a `.7z`
archive: `--disc <file>.7z` and the disc stage unpacks it to `.work/onboard/pkg` (needs 2.2x the archive free).
Then one job script over ssh, bounded (the whole 360 census takes up to 9,000 s; keep each wait under 50 minutes):
```
cd ~/dp/.work/gm && timeout 3000 ~/dp/venv/bin/python tools/AutoOnboard/autoonboard.py --project ~/dp/games/TooHuman --here --dedicated --console xbox360 \
  --name "Too Human" --disc ~/dp/games/TooHuman/<name>.iso --coverage --until disc
```
Pass: `disc` ok, verdict `.work/onboard/disc.json` says "opens with this machine's keys" (the key line never shows it). If not: `.work/onboard/disc.json` message first.

Measured on the Windows stand-in (laptop2, 2026-12-05, branch x360-queue-proof): Kameo, a disc game kept as an .iso inside a 6.29 GiB .7z, queued from the
Game Monitor with no hand step. Sent from the laptop in 86 s with the kit; disc stage 3 min 21 s (unpack and the LZX-packed XEX), extract 21 s, census 3 min 39 s
(14,673 functions), symbols 28 s with the kit of build 2099 held: 4,206 library functions named. Peak in the game's folder 13.95 GiB = 2.2 times the archive,
the archive itself included (so about 1.2 times the archive free once it is there). Raw C on a 12-function sample: 11 PASS, 1 could not test.

## 4. Census: D3, D4 (the long single-core stages)

Same command with `--until census` (resumes at extract; extract = catalog inputs, single core; census = Ghidra over about 94,000 functions then the decode
audit). Run it with `/usr/bin/time -v` and a one-line sampler (`free -m`, `df -m ~` every 60 s into `~/dp/.work/tmp/peak.txt`).
Pass D3: `catalog` within 1% of the MAGNUS count (about 94,000; x360setup's `decode audit ... gate G2 passes`). Pass D4: peak RSS and disc each under 80%
(of 16 GB and 100 GB). If it fails first read `.work/onboard/census.json`, then `decomp/state/ghidra_decode_audit.log`. Ghidra's heap is its default
(2 GB, analyzeHeadless): an `OutOfMemoryError` in that log means set `MAXMEM` in `support/launch.properties` and note it here.

## 5. Judge on Linux: D5, C4, C3

D5 (builds and runs at all): `symbols` then a 50-function translate and judge:
```
cd ~/dp/.work/gm && DP_ONBOARD_SAMPLE=50 timeout 2700 ~/dp/venv/bin/python tools/AutoOnboard/autoonboard.py --project ~/dp/games/TooHuman --here --dedicated \
  --console xbox360 --name "Too Human" --coverage --from symbols --until translate
```
Pass D5: no `build` failure in the ledger; verdicts counted (PASS plus honest FAIL). A build failure prints the clang line: first suspects are a clang 19 warning
the Windows clang run never raised (`-Werror`; glibc headers) or a missing `-lm`. C4: judge the 300 translated Too Human functions of the MAGNUS run
directly with `.work/x360linux/judge_direct.py` (stdin) and compare with the MAGNUS verdict file of 2026-12-04 (jobB1 output). Pass: 300 of 300 equal, and the
two known FAIL keep their failing-vector counts. C3: `.work/x360linux/plant.py` on one passing function: the planted wrong `r3` must give FAIL, the original PASS.
If C4 differs: look first at floating point (the `fma` path: `fesetround` + `fetestexcept` in tc_ppc.c:323; a CPU without FMA3 is a known cause) and at
the signal-based fault path (`CRASH` lines).

## 6. After each step

Record the numbers in `READINESS_QUESTIONS.md` (YES/NO with the figures). Delete `.work/onboard/pkg`, the fetched archive and any frames the same hour;
copy `.work/onboard/*.json` home; the 12-hour shutdown and idle switch-off already stop the server.

## What stays unproven until a Linux run (the list)

signal handling in `tcrt_plat_call` (stack overflow code, `siglongjmp` and MXCSR restore); glibc `fma` / `fesetround` rounding agreement; zig's clang is not clang 19;
`libcrypto` present; Ghidra 12.1.2 PowerPC import of a 20 MB image on 2 GB heap; pure-Python LZX speed on a server; 7-Zip name (`7z` vs `7zz`); the
a retail XEX that needs the key (which of the seven do).
Added 2026-12-05 (proven only on a Windows stand-in, or not at all): machine_setup.sh's new probes and step 6 on Ubuntu (ghidra-ppc, libcrypto, 7z/7zz, xdk_kits, mode 600); the key landing in both files with mode 600 on a server; the bucket listing and fetch of an `xbox360/` archive by the server's role (gm_bucket.listing per console, gm_bucketrun FETCH); the kit fetch (`aws s3 sync` of one build, then libmatch finding `lib/xbox` on a case-sensitive disk).
