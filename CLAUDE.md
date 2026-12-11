# Standing rules for every session and agent working on DecompPipeline

How the pipeline works (layout, judge, tools, docs map): read `AGENTS.md` first.

## Nothing appears on the user's desktop

The user's rule (2026-10-30), in full at the top of the games folder's `CLAUDE.md`: on the main laptop, never open a visible
window or take focus, and never restart something the user has open. Run checks and replays with `--headless` (or the kit's no-window run
when it exists); a run that needs a real window goes on laptop2 or MAGNUS. Never let a run read the user's real input.

## Ports support any aspect ratio

The user's rule (2026-10-31), in full in `docs/RUNTIME_TARGET.md`, "Any aspect ratio": "all projects should support widescreen and not be hardlocked to 4:3. It should support any aspect ratio." In play runs the game world fills the window at any shape, on by default with the original 4:3 selectable. Nothing is stretched or cropped, gameplay results don't change, and the fps target (60 now) holds at every shape. Checks and goldens stay at the original shape.

## Ports let every controller button be used

The user's rule (2026-10-31), in full in `docs/RUNTIME_TARGET.md`, "Modern controllers": "we should support more buttons. Older consoles had much more primitive game pads." LB, RB, stick clicks, Back, Guide and the right stick can each take any of the game's actions, set on the game's own key screen or a kit Controls screen, and saved apart from the game's save. New buttons start unassigned, so original play and checks don't change.

## Ports share one base

The user's rules (2026-10-31): "We should ensure all projects have a consistent titlebar menu" and "We should have a consistent project base for all projects to use, so we dont have to reset this up". Every port stands on one console-free base: window, menu bar, settings, Copy agent prompt (copy icon, Help entry, F9), session recording and replay, game log, crash handling, controllers, aspect options, presenting and the launcher's path. Menus, order, names and shortcuts are the same on every console; a console-only entry comes through a per-console hook. A console kit supplies only its machine: no kit makes its own window, reads pads itself, opens its own log or builds its own menu.

## Ports target 60 fps at 2560x1600 for now, without emulated hardware in the play path

The user's rule (2026-10-31), moved to 60 fps on 2026-11-24 ("Lets stick with 60fps instead for future titles for now", "60fps covers existing games too"), in full in `docs/RUNTIME_TARGET.md`. On the user's laptop at 2560x1600, through the launcher: 99% of frames made (game tick plus draw, ready to show) within 16.67 ms, with loading screens the only exception; the verdict comes only from that laptop. 144 fps (6.67 ms) is the later aim, not the bar. It applies to every port and every new project, and new gameplay and native feature work on a game pauses while that game is below 60; raw C, the nativiser and translators carry on. The route is raw C, then the nativiser (automatic, game-agnostic, a generated third codebase, switchable, full optimisation allowed, judged on what the caller can see), then cherry-picked native rewrites; readable C is made on demand, not a required stage (`docs/NATIVISER.md`). Emulated hardware is for bring-up and as the answer key for tests; it does not stay in a game's default play path. Replace it only by recording its behaviour, proving the replacement with zero differences side by side, switching per game with the old model still selectable, and only then modernising, one switched change at a time. Raw C is still judged exactly; native code matches the behaviour, proven on the whole game by replays and side-by-side runs, and is free to change anything behind that boundary for maximum performance. Checks and the judge keep their flags and fixed clock. Report performance against this target, and keep the emulated-layers table in that document current.

## No redundant work

Waste has been fixed several times in this pipeline and keeps coming back (see `docs/LESSONS.md`). So every session and agent checks, every time, that what it builds or runs isn't redundant and doesn't waste time.

**Before creating anything new** (a tool, script, pipeline stage, process step, proof script, workspace, folder, branch or job):
1. Search what already exists:
   - `tools/`, `core/`, `docs/` and the scripts in `docs/proofs/*/`.
   - Every branch and worktree (`git branch -a`, `git worktree list`). Use `git log --all -S<keyword>` to find code that existed once.
   - Any other work folders or plan files your brief names.
2. If something already does it, or nearly does it, reuse or extend that. Never write a parallel version.
3. If something new really is needed, say what it does, the nearest existing thing and why that doesn't fit, and the time it saves.

**Before running any heavy job** (Ghidra prepare, rejudge, mutation audit, re-check or long build):
4. Say what it computes. Check that no existing result, running job or planned later step already covers it.
   - If a result already exists for the same inputs (commit or oracle stamp, workspace, function list and flags), reuse it.
   - A planned later step that covers it means, for example, a re-check that re-prepares everything anyway.
5. Check that no other session, agent or machine is already running it.
6. Never re-run something that failed or timed out with the same limits and expect a different result.

**The one exception:** a deliberate cross-check is allowed only when it's named as one, e.g. "both machines give byte-identical results".

**How it's checked:**
- **Heavy jobs go through the job registry:** `py -3.12 tools/jobreg.py run --why "<what it computes>" -- <command>`, run on the machine doing the work: inside the ssh call, `ssh laptop2 "py -3.12 tools/jobreg.py run ... -- <command>"`, never around it. It refuses a copy of a running job and a re-run of one that failed or timed out with the same limits, and it points to a finished job's result instead of running it again. Ask first with `jobreg.py check -- <command>`; see what ran with `jobreg.py list`. A named cross-check is `--cross-check "<what it cross-checks>"`; an input the key can't see (laptop2's workspace was re-copied, a network fault was fixed) is `--changed "<what>"`. Both are logged.
- **A hook watches every Bash and PowerShell command** (`.claude/settings.json`) and tells you when a heavy job starts outside the registry. It warns for now; it may later refuse.
- **New files in `tools/` and `core/` need a docstring with a line** `Nearest existing: <tool or module> - <why it doesn't fit>`. `tools/merge_check.py` refuses a merge without it. A new `docs/proofs/*/` script without that line gets a warning.
- **`tools/scorecard.py` reports per day:** jobs run, reuses and refusals (with the hours saved), cross-checks, and heavy jobs started outside the registry.

## Work straight on the main branch — no stray branches or worktrees

This is a single-developer repo: do not create branches or worktrees for normal work.

- **Commit straight to the active main branch** (`join4` / `master`). If something breaks, fix it forward or `git revert` it — do not leave feature branches behind.
- **Only create a temporary worktree** (`.work/<short-name>`) when two agents are editing the same repository at the same time and would otherwise collide.
- **Clean up immediately when done:** remove any temporary worktree (`git worktree remove`) and delete its local branch (`git branch -d`) as soon as its change lands.
- **Cleanup & soft guardrail:** run `py -3.12 tools/wt_tidy.py` to list merged/stale worktrees (`--apply` safely removes only clean, already-merged ones). A warn-only hook (`.claude/settings.json`) reminds agents on branch/worktree creation without blocking work.

## Playability & Coordinator Workflow
- **Playability Milestone Ladder (M1–M5):** never claim a game "shows a picture" or "reaches menu" from vblank or scene counts alone:
  - **M1 Boot:** >=100 vblanks, no crash/hang.
  - **M2 First Picture:** non-black pixel % > 0 + saved PNG screenshot inspected visually.
  - **M3 Menu:** default formatted VMU mounted + scripted Start/A press produces measurable frame-diff + saved PNG.
  - **M4 In-Game:** reaches live gameplay + saved PNG + stub-hit summary.
  - **M5 Playable:** 60 fps target + audio + owner smoke test.
- **Two-tier landing gate:** use a **Fast Gate (~5–8 min)** for iterative playability/runtime landings (ASan + short 500–1,000 frame smoke replays + `merge_check.py`; do **not** run a 45-min `Route:` check per commit). Run the **Full Gate** (full 0-diff replays + 1 end-to-end `Route:`) nightly or before pushing to `public/master`. **Push rule, enforced by the tool:** after a PASS run `py -3.12 tools/landing_gate.py --check-push <gated base sha>` (the gate prints it); if `private/join4` moved past the gated base it allows the push without a new gate only when everything changed touches strictly `docs/`, `tools/GameMonitor/` or `tools/AutoOnboard/`, and refuses (exit 1, "re-gate") on anything else (`core/`, `targets/`, `port/`, `tools/landing_gate.py`, `tools/asan_run.py`, ...).
- **Focus & cadence:** drive **1–2 games** all the way to **M4 In-Game** before widening; use report-on-exit helpers instead of 30-min polling loops.
- **Shared trunk (`join4`):** never assume `.work/join4/wt` has only one writer — always `git fetch` and merge/rebase before pushing.
- **Live cloud spend:** check live `ec2 describe-instances` (not 12h-lagged Cost Explorer) before launching servers or assuming none are running.
- **Real game folders off-limits to helpers:** helpers work in `.work/` sandboxes only, never `Integrations/<Console>/<Game>` directly. Pass `DP_HELPER_SANDBOX=1` to helper subagents so `autoonboard.py` enforces this in code; never delete shared `.work/tmp`.
