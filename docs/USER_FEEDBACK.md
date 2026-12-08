# User feedback: DecompPipeline kit

Every request or report from the user about the kit, quoted and dated, with where it went. Append new ones at the end.

## 2026-12-03: the game window acts as a container

> "I tried opening Dynamite cop and it closed straight away. Phangrade itself should not crash, it should act as a
> container and the game crashes inside it"

What happened: Dynamite Cop's onboarding build (its entry function is still a stub) returned at once, after 0 vertical
blanks, and the window closed about 0.3 s after it opened, without a word. The log said why; the window did not.

Done on branch `game-container`: in an interactive windowed run, any end the player did not ask for (the entry function
returning, a stub or check stopping the game, a start-up that cannot read the disc or open the device, a crash) keeps the
window open on the base's stopped screen, with one plain sentence, the technical reason for agents, and Copy agent prompt,
Open the log, Try again and Close (mouse, keyboard and controller). `port/base/host_stopped*.cpp`; `port/CONTRACT.md`
"Exit codes" has the rule. Checks, replays and headless runs are unchanged.

## 2026-12-03: a new game failed while Dynamite Cop was running

> "I tried a new game while Cop is going and it had a failure"

What happened: ESPN International Track & Field (Dreamcast) was onboarded from the Game Monitor. Disc, extract, project and
machine passed; the census stopped after 7 s with "& was unexpected at this time." The "&" in the game's folder name
(`Integrations\DreamCast\ESPN International Track & Field`) is a cmd.exe command separator inside Ghidra's batch files.

Then, from the user: "Can we ensure it doesnt go wrong from symbols being in the name" and "We should check for non english
characters as welll, potential i onboard a japanese game".

Done on branch `safe-names`: `tools/AutoOnboard/onboard_safename.py` makes the folder name from the display name by an allow-list
(A-Z a-z 0-9 space ( ) ' - . _ ; "&" "+" "@" become and / plus / at; accents are folded; anything else becomes a space; Windows reserved
names are refused). A Japanese or other non-Latin typed name falls back to the disc's own header title, else its product number,
and the page is told which and why; a name that is taken stops with a sentence. The display name stays as typed everywhere it is
written, but is left out of .bat files (they get the safe form). Every stage after disc and extract stops before it starts, with a
plain sentence naming the folder to rename to, when the project path holds any other character (`onboard_safename.guard`, called
from `onboard_stages.run_tool`); child tools now run with PYTHONUTF8 so a non-ASCII path in their output cannot stop them. The
unpacker and the wizard's "find the disc" brief use the same rule. Known gap: port.exe reads --disc as narrow text
(`port/base/host_main.cpp` main/argv), so a disc path with Japanese characters can fail to open on a non-Japanese Windows.

Also on `safe-names`: the Game Monitor shows a game by the name the onboarding tool recorded (`.work/onboard/project.json`), not by its
folder name, and builds a new game's id from it (`gm_data.load`, `gm_wizard.game_for_start`), so a folder written "...Track and
Field" still shows as "ESPN International Track & Field" under its old id. All 23 games keep their ids and names.

## 2026-12-03: Japanese disc names

> "Fix the Japanese disc path gap too"

Done on branch `jp-disc`: a disc whose path or track names hold Japanese (or any non-ASCII) characters works from onboarding to
the game opening its disc, on an English Windows, without renaming. port.exe takes its command line wide and carries paths as
UTF-8; every Windows file call in the base and the Dreamcast, Saturn and Xbox 360 kits opens through `port/base/path_utf8.h`
(UTF-8 made wide); the C library reads UTF-8 paths (`port/CONTRACT.md` "What a game may rely on", 8). A .cue or .gdi saved in
Shift-JIS or the machine's code page is read in that code page, both in port.exe (`port_sheet_path`) and in the Python tools
(`tools/disc_sheet.py`). Game Monitor, onboarding and job-registry children run with UTF-8 output, ssh/scp output is read as
UTF-8, and a Start Game.bat holding a non-ASCII disc path is written as UTF-8 with `chcp 65001`.

## 2026-12-03: Add a machine (the AWS server)

> "can i use Game Monitor CLI with my new SSH key (this shouldnt be submitted, it should be a way to set that up easily)"
> "I can start a game, and game monitor would have to move the game files needed"
> "Ideally we only do this AWS server for new content so we dont transfer many new files, only tools"
> "Add the AWS support, then auto setup the machine for me"

Done on branch `add-machine`: machines are data (`tools/GameMonitor/app/gm_hosts.py`). Main laptop, laptop2 and MAGNUS keep their ids,
ssh names, kit folders, hold file and BIOS notes as before; a machine added on the Machines page ("Add a machine": a name, the ssh
nickname, and its kit and games folders under More options) is kept in the Game Monitor's data folder (`machines.json`), and only its
nickname: the key and address stay in his own ssh settings, which the app never reads or writes. Each added machine shows one line
(ready, needs setup, can't reach) with Check this machine and Set it up (`tools/AutoOnboard/machine_setup.py --check / --install`, a
tracked run that survives a reload); agents use `py -3.12 tools/GameMonitor/app/gm_hostjobs.py list|add|check|setup|remove`. A ready
added machine is offered under "Runs on" for a new game: Onboard there sends the disc image set and the kit (the existing remote route),
and later steps run in the game's folder there. A game whose files are on another machine says how much a move would send and moves
nothing by itself. Not yet: an added machine in "Also use" (Raw C shared over machines).

## 2026-12-03: A rented server shuts itself down

> (through the coordinator) Auto-stop and idle shutdown for the AWS server, so it does not cost money while nothing runs.
> "Where do i setup the shutdown after idle for 10 mins"

Done on branch `add-machine`, on the Machines page card of a machine he added as "a rented cloud server (costs money while on)":
- "Shut this machine down when a run finishes" (`stop_when_done` in `machines.json`, `tools/GameMonitor/app/gm_autostop.py`): when a
  step there ends (pass, fail or Stop), its results are back, no other run or helper share is going there and no chain or automatic
  route will start the next step there, the app sends one bounded `shutdown /s /t 60` over ssh and the page says the machine was
  shut down to save cost and to start it in the AWS console before the next run. A chain shuts it down only after its last step.
  "Keep it on this time" beside Runs on skips it for one run. Never offered for the Main laptop, laptop2 or MAGNUS (asserted).
- "Shut this machine down when idle for [10] minutes" (`idle_stop_minutes`, 5 to 120, default 10): its own tick, applied with
  `machine_setup.py --host <nickname> --idle-stop <minutes>` (or `off`); the card shows what the machine said at its last check
  ("Shuts down after 10 idle minutes" / "Stays on until you stop it"). Agents: `gm_hostjobs.py idle <name> 10|off`.
A switched-off machine shows "can't reach: it may be switched off, or its address changed", not as an error.

## 2026-12-03: New games blocked while another game is onboarding

> "There is no way for me to onboard Giga Wing, when a game is in progress, i cannot choose another machine either, so new games are blocked while processing a game"

Seen while ESPN International Track & Field's Onboard ran on the Main laptop: the wizard offered only the Main laptop (busy) and laptop2
("not set up there yet"), and MAGNUS was not listed. The causes: Onboard's picks listed only the console's usual build machine and the
Main laptop, and a machine other than this laptop needed the game's folder there recorded in its LOCATIONS.md, which a new game cannot
have yet. Done on branch `add-machine`:
- Start when free (`tools/GameMonitor/app/gm_wait.py`): a step pressed while its machine is busy with another game shows "Start when
  <machine> is free"; pressing it adds the game (from the wizard) and opens its page, which says "Waiting for <machine> (busy with
  <game>)", with Don't wait. It starts by itself through the same start path as a press, in the order pressed, and the wait survives
  a restart of the Game Monitor (kept in its data folder). The same works for every step of an existing game.
- A new game's Onboard lists every machine: laptop2, MAGNUS and any ready added machine can take it (the folder is made there under
  that machine's projects folder, and the disc set and kit are sent by the existing remote route), each machine not offered with one
  true reason (on hold, no BIOS for this console, busy, not ticked, needs setup). MAGNUS has no Dreamcast or Saturn BIOS, so it says so.
- After Onboard ran on another machine, the game's later steps run there and the step says where its files are.
## 2026-12-03: Raw C showed red for a boot that is Step 3's; a running step's tile showed its last result

> "It should also show green if its successfully finished now. It sounds like this supposed to happen" (Dynamite Cop, Step 2 Raw C red: "It stopped on a problem: boot: built, build.py exit 0, 0 vertical blanks ... first error: steps: gen 14.2 s, ninja 0.9 s ...")
>
> "Track & Field has "Went wrong" on the onboard button when im currently processing it"

Done on branch `rawc-green`: when the translate stages finished and only the boot attempt after them failed, Step 2 reads done with a plain
result (matched of scope from translate.json) and Step 3 reads failed with a plain reason (technical line only under For agents); the Raw C
chain ends done and the automatic route does not start the same boot again. Build timings and an empty "first error:" never reach a
sentence (`gm_chain.plain_why`). A step with a run going shows "running" (or "waiting" behind another game) on its tile and in the
Overview table, never its last result (`gm_states._live`, `liveOf`).
## 2026-12-03: AWS support and one-command machine setup

> "Add the AWS support, then auto setup the machine for me"

Done on branch `aws-setup`: `tools/AutoOnboard/machine_setup.py --host <ssh alias> --check | --install` (Windows machines only) checks
or installs what the raw C route needs on any machine reached by an ssh alias, at MAGNUS's versions, from the vendors' own sites
with a published SHA-256 or Authenticode check, as a detached job that survives a dropped ssh session. First machine set up: the
AWS Windows server (`ssh aws`).

## 2026-12-03: files on the rented server

The user, about to use a rented AWS server with a 64 GB disk (about 40 GB free, room for one Dreamcast game): "Then when i start a new game, will the game files on the server get cleaned up first".
Today nothing cleans a remote machine and nothing checks free space before a step starts there.
Done on branch `machine-space`: a step that would not fit on a remote machine does not start (one plain sentence naming the game using the room, and a link to its
Bring back and clear); the Machines page lists the games on each machine with their size and where their results are; Bring back and clear packs what later steps
need into one archive, copies it, checks it by SHA-256 and every file, unpacks it here and only then, on his press, deletes the game's folder on the machine
(`tools/AutoOnboard/onboard_space.py`, `onboard_bring.py`, `gm_space.py`).

## 2026-12-03: A notice when AWS takes a Spot server back

> "Are we able to get a notice sent to GameMonitor to know to clear up?" ... "Lets add that."

Done on branch `spot-watch`: `machine_setup.py --host <alias> --spot-watch on|off` installs a small watcher on a rented server
(`tools/AutoOnboard/spot_watch.ps1`, a scheduled task) that reads AWS's two-minute Spot notice, writes a note, and asks kit jobs to stop
cleanly (`tools/spot_stop.py`, read by `translate_backlog.py`). Game Monitor reads the note on its normal polling and on Check this machine
(`gm_spot.py`): the run shows as interrupted, not failed, with a Continue button, and the Machines card shows when AWS took the server.
The tick box is off by default.

## 2026-12-03: Send Dreamcast work to the server in a constant flow

> "I think what i want to do most, is being able to send Dreamcast work to the server in a constant fashion rather than do 1 big project."

Done on branch `dc-flow` (not merged): a machine he added can carry its AWS server id, region, sign-in profile and price per hour (no keys);
Start server and Stop server on its Machines card (the server starts only on his press; asserted), its new address used for ssh without
touching ~/.ssh/config; a queue per machine (Add to this server's queue, Start the queue: each game Onboard, Raw C, bring back and clear,
then the next; the server stopped when the queue empties); Onboard and Raw C on an added machine run detached there and are polled, so a
dropped connection only delays the page; the running cost, today's cost and the credit he types (`gm_cloud.py`, `gm_cloudcost.py`,
`gm_srvjob.py`, `gm_srvqueue.py`, `web/cloud.js`). Unproven on the real server until he starts it.

## 2026-12-07: the Game Monitor checks the kit when it opens

The user asked for the app to check, when it opens and before a step starts, that the kit's files a step needs are all there and
import, so a step never fails half way on a missing file. His exact words were not recorded where this agent could read them (the
coordinator holds them).
Done on branch `gm-selfcheck` (merged into `join4`): `autoonboard.py --console all --selfcheck` (`tools/AutoOnboard/onboard_selfcheck.py`)
checks every import of every step's files; the app runs it when it opens and just before a step (`gm_selfcheck.py`, cached per kit
state), restores a kit file git holds and the folder lost, and otherwise replaces the step's button with one plain sentence and the
one action; `tools/merge_check.py` refuses a tree whose steps do not resolve.

## 2026-12-07: the Game Monitor updates itself

> "It would be useful if Game Monitor detects a change to its source and hotreloads for me, so i dont have to close it"

Done on branch `gm-selfupdate` (not merged): when the branch the app follows (`join4`) moves ahead of the app folder and nothing the
app started is running here, the app fast-forwards itself, runs the self-check, restarts its server on the same port and the page
comes back by itself on the same page and game. While a step runs it shows "Update ready, applying when this step finishes". A bad
update goes back to the previous version and says so with a copyable agent prompt; a hand-changed file or the app's own commits stop
it with a plain sentence. The side bar shows the version and when it was applied, with a switch for automatic updates (off: Update
now). Agents deliver an update by moving `join4` only (`docs/TOOLS.md`, AGENTS.md "Game Monitor"). `gm_update.py`, `gm_upsup.py`,
`web/update.js`.

## 2026-12-07: Dynamite Cop's boot reported an old run after a failed build

Reported from the Game Monitor's Boot to main menu (fix prompt): "8 function(s) with no C called ... 0 vertical blanks". The build
had failed on one of 5,684 compiles, with no compiler error: sccache's client could not reach its busy server and tried to start a
second one on the same port (os error 10048). The boot stage then read the previous day's port.log and showed its 8 STUB lines as
this run's. Fixed: the build compiles once more when only the cache's client failed (`port/tools/compiler_cache.py`
client_fault, Cache.again), and the boot stage reads a run's log only when this try wrote it, else says the build failed
(`onboard_dc_bootsplit.ran_now`, `onboard_dc_boot.py`).

## 2026-12-07: Dynamite Cop's boot calls 10 functions that were never prepared

Reported from the Game Monitor's Boot to main menu (fix prompt): "10 function(s) with no C called". The catalog grew to 5,932
functions after the translate stage's pass over 5,741 (2026-12-03), and nothing prepared the 197 new ones, so they had no harness
and no C; MAGNUS had run past them only because they were prepared by hand. Fixed: the boot stage first prepares catalog functions
with no harness and no refusal (`onboard_dc_rejudge.prepare_new`, bounded 30 min, resumable), and the port-form judge then
translates them with the rest.
