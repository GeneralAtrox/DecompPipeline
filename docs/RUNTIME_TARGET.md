# Runtime target: 60 fps at 2560x1600 for now, no emulated hardware in the play path

Updated 2026-11-24: 60 fps target, nativiser route, readable C on demand.

The user's rule (2026-10-31), for every port on every console, now and in future: emulated hardware does not match
the target at 2.5k. "Ideally we prove out how it needs to work, then swap it to a modern solution." The frame rate was
144 fps then. On 2026-11-24 the user moved the bar: "The 144fps frame rate appears to be a problem that is difficult
to solve. Lets stick with 60fps instead for future titles for now." And: "60fps covers existing games too". So the bar
is 60 fps, for existing and future games. 144 fps (6.67 ms) is the later aim, not the bar; the 144 material below is kept
because the measurement method is the same and the aim is still wanted.

The route to the bar is raw C, then the nativiser (automatic, game-agnostic, a generated third codebase), then
cherry-picked native rewrites of what is still expensive: see "The route to the target" below and `docs/NATIVISER.md`.

## The target

Measured on the user's laptop (2560x1600 panel, RTX 5080 Laptop GPU), through the launcher, on the game's heaviest section.

**The bar now (2026-11-24): 60 fps.** 99% of frames are made (game tick plus draw, ready to show) within 16.67 ms at
2560x1600 through the launcher on the user's laptop. Only a loading screen may be slower. Every port's game log records
the numbers. The verdict comes only from the user's laptop. MAGNUS and laptop2 are slower (the user, 2026-11-24, on MAGNUS:
"Its a much older spec laptop"): they compare builds side by side and find which functions are heavy, and never pass or
fail a game. A game that passes 60 is no longer held back by performance.

**The later aim: 144 fps.** The table and text below are that aim, and how to measure it. Until the user moves the
bar back, they are reported alongside the 60 fps verdict but a game is not failed for missing them. The same measurement
with 16.67 ms in place of 6.67 ms (and 60 slots in place of 144) gives the 60 fps verdict.

| Number (144 fps aim) | Aim |
|---|---|
| Shown frames | 144 a second, at the panel's full 2560x1600, game world filling the screen (see "Any aspect ratio"; the kit renders at output size) |
| Making a frame | 6.67 ms at the 99th percentile: the game tick and the draw, until the frame is ready to show (150 fps of headroom under the 144 cap) |
| Late frames | At most 1 in 1,000 shown frames misses its 144 slot (a gap between shown frames that spans n slots, to the nearest, is n - 1 late) |
| Not the test | Shown-frame spacing: under the 144 cap it can't go below 6.94 ms, so it says nothing about headroom |
| Below 144 fps | Only on a loading screen. Menus, movies, fights, scene changes and busy scenes are not exceptions, and sound never starves |

The user (2026-10-31): "The 99% frame should be 144fps. There is no valid reason why, except a loading screen, we
should be getting less." So the 99th percentile is measured with only loading screens left out, and a run with sustained drops elsewhere fails even if its percentile passes.

The 144 aim was "150 fps headroom" (the user's choice, 2026-11-05): 99% of frames are made within 6.67 ms, and at most 1 in
1,000 shown frames misses its 144 slot, at 2560x1600 through the launcher. The 60 fps bar is the same shape with
16.67 ms. The verdict is for the user's
laptop (`target_laptop`) only: only its launcher runs pass or fail a game. The user (2026-11-05): "Magnus might not be able to
do it and that is OK." MAGNUS and laptop2 figures compare builds side by side and never count as a fail. Every game log
ends with both figures and the verdict, which names the machine it ran on (`base/play_stats.c`, rule point 5 below). It leaves a loading screen out of both and counts it
apart: a gap that starts within half a second after 256 KB came from the disc within half a second (a music stream reads
far less). The Saturn kit has no disc hook yet, so its verdict leaves nothing out.

### Capped at 144 by default

The cap stays at 144 (it is a display setting, not the bar). The user's rule (2026-11-04), for every port: "By default, our projects should cap at 144fps. Then have an option for uncapped."

- **Play runs pass `--fps 144`** (`base/host_main.cpp`), before the saved settings. Display > Frame rate offers None
  (as many as the display takes), 60, 120, 144 and 240. The choice is saved (`fps`, 0 for None) and wins over the
  default. Scripted runs (a fixed clock, `--headless`) get no defaults, so checks and replays don't change.
- **The cap shows frames in slots 1/N s apart** (`runtime/frame_thread.c`), not 1/N s after the last one. A late frame
  is followed by one that much sooner, so the rate holds without a wake-up's delay added to every gap. The old way made
  the cap cost frame time (`docs/LESSONS.md`, "Ports and frame timing").
- **A missed slot is a late frame.** Under the cap no gap is shorter than a slot, so their spacing is not the test. The
  game log's `play verdict:` line counts the slots no new frame filled (a gap that spans n slots, to the nearest, is n - 1 late) against 1 in 1,000 shown frames: slots of 60 for the bar, which decides pass or fail, and slots of 144 for the aim, reported beside it. The cap stays 144 either way.
- **Every console takes it once it has in-between frames.** The menu entry is greyed on a kit without
  `PORT_CONSOLE_FPSCAP`: today the Saturn and Xbox 360 kits, whose `extra_set_fps` does nothing. They get the cap with
  their in-between frames.

## Which games, and what stops for it

Every native port: Spawn, Power Stone 2, Toy Commander, Robo Pit, Vigilante 8 when its port starts, and every new project.

The bar is 60 fps for all of them, existing and future (2026-11-24). The user accepts pausing native production while this
gets fixed. For a game below 60 fps:
- **Pauses:** new gameplay work, tweaks, new native features and playtest requests for that game.
- **Continues:** performance work, the front end's fixes, and a problem the user asks about directly. Work already in flight finishes.
- **Does not pause:** raw C, the nativiser and translators. They don't touch the play path until a port adopts them, and
  performance work needs them. Readable C is made on demand, not as a stage (see "The route to the target").

A game with no port yet starts with this budget, not with a plan to fix it later. A game that passes 60 fps no longer
pauses for performance; 144 fps is the later aim.

The game's simulation keeps its original tick (30 or 60 Hz): that is behaviour, and the judge and goldens depend on it.
The frames between ticks come from in-between frames (`runtime/frame_extra.c`, `--present interp`), which need the
game's draw function registered (`port_set_extra_draw`), or, for a game with none, the renderer's scene blending
(`--interp-scene on`, `pvr/pvr_blend.c`; see "Shown frames" at the end). A game showing only its ticks does not meet the target.

## Any aspect ratio

The user's rule (2026-10-31), alongside the frame rate, for every port and new project: "all projects should support
widescreen and not be hardlocked to 4:3. It should support any aspect ratio."

- **The game world fills the window, at any shape.** 16:10, 16:9, 21:9 and wider, and shapes narrower than 4:3. A wider
  window shows more to the sides, and a narrower one shows more above and below. The picture is never cropped to fit, and
  there is no cap at 16:9.
- **Nothing is stretched.** 2D art, text and menus keep their proportions. Art with more picture available extends to fill
  the window. Where the game has no more art, it stays centred and the report names that screen.
- **The player chooses, in the options.** The user (2026-10-31): "We should have options for aspect ratio. 4:3, 16:9 and
  21:9." Every port's options offer 4:3, 16:9, 21:9 and Fit window. The choice takes effect at once and stays saved. A fixed
  choice that doesn't match the window's shape shows at its own shape with bars, never stretched.
- **Fit window is the default.** Play runs follow the window's shape, which is how other shapes stay supported. It is a
  deliberate switched upgrade, so checks and goldens stay at the original shape.
- **Gameplay does not change.** Wider views may only change what is drawn. Anything the game decides from what is on
  screen (enemies waking, collision, AI, sound) keeps its original result, proven by replay with the wide view on and off.
  Objects the game culled at the original screen edge appear in the new space; none pop in or out at the edges.
- **The frame rate target holds at every shape.** More of the world means more to draw, so it is measured at the panel's
  full width and at the widest shape tested, on the same section.
- **Proof per game:** frames from replays at 4:3, 16:10, 16:9, 21:9, 32:9 and one narrower than 4:3, covering the front end,
  a movie and play. Each is checked by eye for missing objects, stretched art and wrong edges.

### Aspect-ratio proof per game

The scorecard's source for gate 6's "any aspect ratio, on by default" check (`tools/scorecard_runtime.py`). A console's
reference game is green only with a row here that lists all six shapes (4:3, 16:10, 16:9, 21:9, 32:9, narrower), says Yes
for default on and for gameplay identical, and names evidence paths in this checkout that exist (the proof script's output
and the frames checked by eye). A row that falls short is red, no row reads unmeasured.

| Game | Shapes proven | Default on | Gameplay identical (replay, wide on and off) | Evidence |
|---|---|---|---|---|
| Spawn | 4:3, 16:10, 16:9, 21:9, 32:9, narrower (3:4), across motion and a whole fight | Yes | Yes | `docs/aspect/spawn.md`, `docs/aspect/spawn_shapes.jpg` |

Where the kit stands (Dreamcast renderer; the Saturn kit below): the frame takes any shape. `--aspect
fit|4:3|16:9|21:9|W:H` (the Display > Aspect menu: Fit window, 4:3, 16:9, 21:9, applied at once and saved as `aspect`)
chooses it; a fixed shape that is not the window's shows at its own shape with bars, never stretched, and Fit window
(the default for a game with game.json `widescreen`) follows the window at any shape, no cap. `port_widescreen()` and
`port_tallscreen()` give the frame's width and height over the 640x480 screen's (each 1 or more, never both above 1): a
game widens its culling by them, horizontally and vertically (a narrower than 4:3 frame shows more above and below).
2D stays 4:3 in the middle, and a scene that draws nothing past the screen (a menu; 8 pixels of overscan allowed)
has the border colour around it rather than the background plane's, which its art hid on the console; an untextured full-screen triangle (a fade), or one textured with an 8x8 texture (a fill), covers the frame; scissors and clears,
frame-buffer reads (the game gets the 640x480 screen) and movies sit on the screen. A game without the key stays 4:3
until its card wraps its culling and sets it (a wider frame would show the holes the game's own culling leaves). The game.json of each game says whether it is set; the table above says which are proven. A still frame can't prove culling or a wrap: a part cut at the old edge only shows when something stands there, and a pop only between two frames, so a shape's proof scans motion (`port/tools/motion_check.py`, and a whole recorded fight compared with a wider test). Checks and goldens stay 4:3 unless `--aspect` is given (`tests/test_gfx_aspect.py` is the shape maths; PS2 at 4:3 is byte-identical to before in the front end's 52 dump frames, and TC's frame 10645 of replay 20261031-121005 too). In-between frames draw into the same target at every shape. `port_shape_chosen()` is 0 only in a check at its original 4:3 (no `--aspect`): a picture fix that should also change a picked 4:3, such as a background drawn larger, turns on with it.

The Saturn kit (`port/saturn/sat_wide.c`) composes the picture wider than the screen in play runs of a game with game.json `widescreen`: `true` for every picture, `"rbg0"` only for pictures with RBG0 on (BGON), a 3D floor; the log's `widescreen: composed` lines are that decision and its `widescreen: shown` lines the last lit picture's width, since Robo Pit keeps RBG0 on over an empty map through its black logos and movies (a 2D screen's planes hold the map's unused fill past the screen, so menus keep their width and bars). VDP1 draws into host framebuffers 1024 dots wide, twins of the guest's, with clip edges and erases that reach the screen's edges taken to the wide ones and the middle copied back for the game; VDP2 composes each plane, RBG0, the windows that reach an edge and the sprite layer at screen x minus the added width, except an NBG bitmap plane, which shows over the screen alone (RBG0 in bitmap mode, a 3D floor such as Dragon Force's battlefield, carries on) (past it the game parks art it is not showing, and a 512-dot bitmap wraps: Dragon Force's duel banner and command windows showed at both sides); the base's CPU presenter draws the screen at its 4:3 size with the sides beside it. game.json `wide_cull` widens SGL's window words as its readers are entered (SGL 3.0x: GBR 0x060ffc00); Robo Pit leaves it out, because a replay proves it changes the game (`docs/proofs/runtime/RUNS.md`, Robo Pit). High-resolution modes and frames narrower than 4:3 are not widened (bars). The composer works a line at a time (RBG0's coefficient once a line unless dKAx moves it, X and Y stepped as exact integers, the layers a window hides along the whole line dropped, the top two layers kept as they come): 4:3 byte-identical, about 2.4 times faster than master; the wide picture costs in proportion to its dots (1.20 at 16:10, 1.71 at 21:9 in one thread's cycles).
`port_read_whole_frame(1)` makes frame-buffer reads squeeze the whole frame into 640x480 instead of taking the screen
in its middle, for a game that draws what it read back over the whole frame (Toy Commander's pause picture).

## Modern controllers: every button can be used

The user's rule (2026-10-31), for every port and new project: "we should support more buttons. Older consoles had much more
primitive game pads." On an Xbox controller that means LB, RB, left and right stick click, Back and Guide.

- **Every button and the right stick can be assigned.** The kit reads everything the controller has, not only the original
  console's buttons. Any of them can take any action the game's controls offer. Back and Guide are included; Windows or
  other software can take Guide before the game sees it, so report it if it can't be read, and don't change OS settings.
- **Where the player sets it:** a game with its own key screen (Spawn's KEY CONFIGURATION) gets that screen extended, with
  the new rows named for the connected pad, in the game's own look. A game without one gets a Controls screen in the kit's
  host menu. Every entry is reachable with keyboard and controller, and takes effect at once.
- **It stays saved, apart from the game's save.** Extra assignments live in the port's settings, per player. The game's own
  save data keeps its original format, so saves stay valid.
- **The original layout doesn't change.** New buttons start unassigned unless the user decides otherwise, so a run that
  touches none of them plays as before. Replays and checks stay byte-identical, which is the proof. Recordings capture
  the extra buttons, so a replay reproduces them.
- **Proof per game:** scripted input (test runs read no real input) assigns each new button, presses it and shows the action
  happen in the game log, then shows the assignment after a restart.

Where the kit stands: `base/input_ex.c` reads LB, RB, the stick clicks, Back, Guide and the right stick, and names them for
the connected pad. `base/input_ex_assign.c` keeps what each player gave them, in the settings and in the recording, for a game
whose key screen offers the rows (Spawn's is the first; `port_hook_skip_call` lets a game's screen draw them in place of its
own). `base/pad_ex_page.c` is that screen's page, all but the drawing and the presses: the rows, their names, keep, cancel
and reset. `base/pad_stick.c` and game.json `"left_stick"` offer the left stick as movement, for a game that never reads the
analog stick. `base/pad_twin.c` and game.json `"twin_stick"` turn on the right stick in a game's fights, with the left
stick's sideways direction as the sidestep (Input > Controls > Twin-stick, on by default; Robo Pit is the first).
`base/pad_style.c` follows the pad in hand for a texture pack's controller pictures, with the Input menu's
Controller pictures to turn them off. A game supplies its choice words, its presses, where it draws and its own addresses.
A game without a key screen still needs the kit's Controls screen, which doesn't exist yet.

## What the rule says

1. **Emulated hardware is a reference, not the product.** A hardware model may be used to bring a game up, and stays in
   the kit as the answer key for tests. It does not stay in a game's default play path once the game's front end works.
2. **New work does not add to the play path's emulation.** A new kit feature or console kit says how it will meet the
   budget. A slow model added for bring-up gets a row in the table below in the same change.
3. **Every swap is proven, in this order.** It is a behaviour-preserving step first and an improvement second:
   - **Record:** the model's inputs and outputs at its boundary, on replays that cover the section's real use.
   - **Replace:** prefer translating the original code or generating faster code with the same behaviour. A hand-written
     replacement is the fallback, written from the recordings.
   - **Shadow:** a test build runs both on the same inputs and stops at the first difference. Zero differences across
     the reference sessions; planted faults are caught, which shows the comparison works.
   - **Switch per game** (`game.json`), with the model still selectable.
   - **Then modernise:** each deliberate change (threads, deeper buffers, resampling, SIMD) lands alone, behind its own
     switch, with what changed stated.
4. **The judge is not part of this.** Checks keep their flags and their fixed clock. Performance work never weakens or
   skips one. A shipped build whose flags differ from the judge's is itself a swap, and proves itself the same way.
5. **Every port's log records the numbers.** Each play session's game log ends with shown fps, output size, and tick,
   draw, shown-frame and make times (median, 99th percentile, worst), then the verdict against the bar, so the user's own
   launcher runs are the measurement. The lines are
   `play summary: shown_fps F output WxH frames N tick_ms M/P/X draw_ms M/P/X frame_ms M/P/X make_ms M/P/X` (milliseconds)
   and `play verdict: pass|fail|none at 60 fps make_ms p99 P (bar 16.67) late L of N shown (R per 1000 of 60 slots, bar 1); 144 aim met|not met: make_ms p99 (aim 6.67) late L2 (R2 per 1000 of 144 slots, aim 1); loading S shown K late machine M` (L in slots of 60, L2 and K in slots of 144; exes built before 2026-11-24 write the older `make_ms p99 P (bar 6.67) late L of N shown (R per 1000, bar 1) ...`, L in slots of 144, which the scorecard still reads);
   the scorecard's gate 6 reads both (`tools/scorecard_runtime.py`).
6. **Report against the target.** A performance report names the game, the section and these numbers, and says how much
   of the number comes from each row below. Agent load changes wall time by up to 2x: use per-thread CPU time or a quiet
   machine for comparisons, and only the user's laptop for the final number.

The front end still comes first (global `CLAUDE.md`): boot, logos, title, main menu, and they must also run at this target.
A front end that passes while below 60 fps is reported as failing this rule, by name. The `play verdict:` line judges
the 60 fps bar (`base/play_stats.c`, since 2026-11-24); a log from an older exe says `(bar 6.67)`: read its p99 against 16.67.

## New console kits start with no hardware model

The user (2026-10-31), on the Xbox 360 kit: "How do we ensure we dont implement unneccessary parts? Like emulation." Dreamcast
and Saturn kits began with hardware models that now have to be swapped out, one proof at a time. A new kit skips that:

1. **Cut at the highest boundary the game's code allows.** System imports become real host calls. A graphics or sound library
   linked into the game is replaced at its function calls and never translated, so nothing reaches a chip model. Offline
   conversion of data the game ships (shaders, audio formats) is allowed: it is a translator, and runs before play.
2. **No caller, no code.** A kit part is written only when a run's log shows the game reaching it. Everything else is a stub that
   logs its name and stops, so the next part to write comes from the game, in front-end order.
3. **The kit's table names every part:** what calls it, the first log or function that needed it, what it uses on the host and its
   share of the budget. A part without a caller is deleted.
4. **Each kit lists what it must not contain.** Needing one of those parts stops the work and goes to the user with the evidence;
   it does not go in as bring-up. `tools/merge_check.py` refuses a merge if the kit's source contains the listed names.
5. **The answer key is outside the kit:** the judged functions and captures from the original, or from an existing emulator run
   apart from the port. The emulated-layers table starts empty for this kit and gate 6 reads it.

Xbox 360's list: Xenos register file, PM4 command stream parser, eDRAM model, shader microcode interpreter at play time, Xenon
hardware-thread scheduler, XMA hardware model, kernel object emulation where a host object does the job.

## The route to the target

The user, 2026-11-24, for every game, existing and future: raw C, then the nativiser, then cherry-picked rewrites.
Design: `docs/NATIVISER.md`.

- **Workflow:** automation sets up the project on the shared kit; raw C is generated and judged; automation boots the game
  to the main menu and reports the gaps; the benchmark measures where each tick goes; the nativiser ranks the waste and
  applies its automatic transforms, generating a third codebase beside the raw C; the benchmark runs again; what is
  still expensive becomes a work order an agent rewrites natively. Repeat until the game meets the 60 fps bar.
- **Highest cost first, automation first.** Automation is game-agnostic (console-wide, or across consoles). A fix for one
  game's function is a work order, not a transform.
- **Nativised code is generated, never edited by hand,** and every transform can be switched off, with off identical to
  the raw C build. It may be compiled at full and whole-program optimisation (the user, 2026-11-24: "Yes full
  optimization. That would allow the compiler to fix a lot of our problems"). It is judged on what its caller can see,
  then proven by one replay. Work orders trigger on milliseconds against the 60 fps bar, not a percentage.
- **Readable C is not a required stage** (the user: "I dont find Readable C as a requirement anymore. We only cherry
  pick what Raw C we want to rewrite"). Make it only for a function picked for rewrite, or one someone must debug or
  change. Existing readable C stays. The translated route stays selectable as the answer key.
- Slow translated code is fixed by the nativiser first, then rewritten natively where the nativiser can't (the user,
  2026-11-11, still holds for the rewrite step: "We should aim to rewrite ... if its not performant"). Measure first to
  find which functions.

## What native code must match

The user's rule (2026-10-31, route updated 2026-11-24): going from raw C through the nativiser to native code, nativised
and native code match the behaviour while keeping maximum performance. They match and prove it; "close enough" is not a
result. Maximum performance means the 60 fps bar is the minimum, and work on a game continues until it meets it.
Nativised code is judged on what its caller can see and proven by one replay; native rewrites are proven on the whole
game by replays.

| Must match, and is proven | Free to change for speed |
|---|---|
| Game logic results: physics, AI, damage, random numbers, game state | How memory is read and written |
| Game tick rate and timing | Sound and graphics chip models, and register writes |
| What the player sees and hears, apart from deliberate switched upgrades | How work is split across threads, compiler settings, 32-bit or 64-bit |
| The original's quirks and bugs that affect play | Data layout, once the game's code no longer depends on it |

- **Raw C (and any readable C that exists) does not change.** Each function is judged exactly against the original; that
  proof is what makes the nativiser and native stages safe.
- **Native is proven on the whole game.** Replays and side-by-side runs give the same game state, picture and sound.
  Any difference is deliberate and listed, or it is a bug.
- **Data layout comes last.** Games treat memory as fixed console addresses, so moving data needs proof that nothing
  still relies on the old address.
- **Floating-point settings are a swap too.** Faster settings can change results slightly, and small differences build
  up into different gameplay. They need the same proof, and some may have to stay strict.
- **A replay only proves what it plays.** Reports name what the replays cover and report any part they miss as unproven.

## Emulated layers in the play path

Update a row in the change that alters it. "Not measured" stays until someone measures it.

| Layer | Where | Cost measured | Status |
|---|---|---|---|
| Sound CPU: ARM7 interpreter running the game's own driver | `runtime/arm7.c`, `arm7_ls.c`, `aica_arm.c` | Power Stone 2: median 2.25 ms per tick in the heavy section (211k ARM instructions per tick, 99% in idle flag scans; Spawn the same: the two games run one byte-identical driver, AICAsoundDrv 1.76). The 40–79 ms spikes are not extra ARM work (same instruction count in those ticks; not reproduced in traced replays), likely host contention | Being replaced (card `arm7-native`). Step one done: `runtime/arm7_scan.c` runs the driver's three idle scan loops a whole number of iterations at a time (switch `DP_ARM_FAST=1`, interpreter stays the default until the per-game switch): Power Stone 2 heavy section median 2.26 → 1.02 ms per tick, p99 3.27 → 2.32 (whole session median 2.37 → 1.11), proven byte-identical on the ARM register-write log, a per-tick digest of all ARM state and 2 MB sound RAM, and the mixed audio, on 4 replays (PS2 ×3, Spawn); planted faults are caught. Step two done: `tools/arm7_translate.py` turns the driver's executed code (from the recorder, `DP_ARM_PCS`) into one C function per basic block (`runtime/arm7_native.h`, chained, the interpreter's own cycle and instruction counts, bus accesses and self-modifying stores handled by returning to the interpreter; blocks validate their words on every entry). Switch `DP_ARM_NATIVE=1` (game.json `aica_arm_native`); the interpreter runs whatever the table does not cover. Power Stone 2 heavy section (vblanks 7582–7881, no log, no audio dump): interpreter median 2.28 / p99 4.92 ms, scan skip 0.92 / 2.16, native 0.68 / 1.84 (whole session 2.22 → 1.03 → 0.76). Byte-identical ARM write log, per-tick state and RAM digest, and mixed audio against the interpreter on all 4 replays (PS2 ×3, Spawn with its own table); planted faults in the scan (1, 2) and the native blocks (3, 4) are caught, the no-fault control is identical. The 40–79 ms spikes: seen again as 10–24 ms stalls in a few runs, at different ticks in two runs of the same work, with ordinary instruction and block counts, so host stalls (other jobs on the machine), not ARM work. Step three proven but not live (2026-10-31): the per-game switch (game.json `aica_arm_fast`, `aica_arm_native`, tables in `port/src/aica_native.c`; `DP_ARM_FAST=0 DP_ARM_NATIVE=0` selects the interpreter) is only on local `arm7-native` branches of clones of the game repos (`arm7native` in the games folder: Power Stone 2 `bc2f5e9`, Spawn `2845bb3`), not on the commits the launcher builds, so both games still play on the interpreter. Re-run 2026-11-01 on master `a88a90e` with the launcher's `--engine` build: zero differences (ARM write log, state digest, mixed audio) between the interpreter and those branches on all 5 reference replays: Power Stone 2 ×3 (5,988, 7,881 and 18,471 vblanks), Spawn ×2 (1,174 and 4,658). Planted faults 1–4 caught on all 5 (fault 2 in the log only; the audio stays the same). The launcher's arguments and settings, `--no-window`, real clock, 2560x1600, replays of 7,881 and 4,658 vblanks, interpreter → native, median / p99 ms per tick, with other jobs running on the laptop: Power Stone 2 ARM 2.65 / 6.53 → 0.90 / 2.76, whole tick 4.63 / 19.90 → 3.11 / 13.52; Spawn ARM 2.80 / 11.77 → 0.92 / 2.08, whole tick 5.19 / 16.89 → 2.94 / 12.75. Both games reach the end with exit 0; the whole tick still fails the 6.94 ms target. MAGNUS on the same build, real window at 1280x960 on a 1920x1080 144 Hz desktop, real sound device, the same replays, quiet (other jobs held; load mean 9%, at most 16%, in 25 samples), two rounds in alternating order, all exit 0 at the end of the replay. Interpreter → native, round one then round two: Power Stone 2 ARM median / p99 3.29 / 8.36 and 3.35 / 10.21 → 1.48 / 2.81 and 1.50 / 3.13, whole tick 5.74 / 19.02 and 5.84 / 20.04 → 4.70 / 12.19 and 4.62 / 13.09, frame p99 29.13 and 33.60 → 17.66 and 18.45, underruns 7 (93 ms silent) and 1 (0 ms) → 2 (1 ms) and 1 (2 ms); Spawn ARM 3.39 / 10.22 and 3.46 / 9.74 → 1.63 / 2.69 and 1.63 / 2.78, whole tick 5.84 / 20.26 and 5.63 / 19.02 → 4.70 / 13.21 and 4.80 / 13.98, frame p99 34.17 and 33.25 → 21.80 and 21.84, underruns 2 (1,682 ms) and 3 (169 ms) → 2 (200 ms) and 3 (154 ms). Native's silence in Spawn is mainly one early 150–180 ms underrun at a tick gap of 216–232 ms, and interpreter round two shows the same (166 ms at 217 ms). Both models show about 59 and 57 shown fps and a 2.2–2.8 s longest frame in Spawn; the 144 fps target is not met with either, and native does not change that on its own. What is not covered: driver paths no replay reaches (the tables were built from these same replays, so no replay tested them independently; code outside the tables runs in the interpreter, slower), differences that appear and undo themselves between the per-vblank digests without changing a logged write or the audio, `launch.py` itself (it would build its own mirrors, so the clones' builds ran with its arguments), a real window at 2560x1600 and on the user's laptop, and anything by ear. Next: go live on the user's yes (the live kit branches need master's kit first, and the game commits land with them), then stage 5 (modern output, one switched change at a time). Whole-replay proof 2026-11-02: the dated notes are in git history (lessons in `docs/LESSONS.md`); the game keys are for the game cards to turn on, with the user's yes for the live move. End state: no interpreter in the default play path, kept selectable as the reference Profiled again 2026-11-05 on MAGNUS (live game, kit a7dede82, the fight, vblanks 7000-12000): the translated driver is on, and a blank's ARM work is about 185k instructions, 82k of them skipped by the scan fast paths and 103k run in about 35k translated block entries, almost none interpreted, at 34 FIQs a blank. An exact idle skip was tried the same day (kit branch `arm-idle` in the fps144 card's clone, not landed: jump whole passes of the idle loop that come back with every register the same, no sound-RAM byte changed, no device access and no FIQ). No pass ever repeated: in each minute of play about 4 to 6 million checks found a sound-RAM byte changed since the last arrival, against about 1 million on registers and almost none on devices or the FIQ. The driver's idle pass keeps time in the sound RAM, so the passes cannot be skipped exactly. Cutting the ARM further needs it off the game thread, or the translated blocks made cheaper. |
| Guest memory accessors | `runtime/tx/tx_rt.c`, `tc_rt_inline.h` | Power Stone 2: ~30% of game-thread samples; now inline | Done (`port-perf`, frames and audio identical on PS2, Toy Commander, Spawn replays). Game code 6.8 -> 4.9 ms on PS2 |
| SH-4 FPU and register helpers | `runtime/sh4_rt.c` | Power Stone 2: ~13% of game-thread samples | `sh4_fr`/`sh4_r` family inline; `sh4_ftrv` and `fipr` inline in packed SSE2 with the judged bits (`sh4_vec.h`); `fsca` still a call |
| Store-queue model | `runtime/tx/`, `tools/tx_sqfast.py` | Power Stone 2: 21.5% of active samples, 1.7 ms of game code | Faster helpers behind `sq_fast`, proven over whole replays on Spawn, Power Stone 2 and Toy Commander (corrected 2026-11-03 for functions whose callees store into the queues, "The store-queue change" in `docs/proofs/runtime/RUNS.md`); a game's own card turns it on. Later: the queue itself out of the vertex path |
| `tc_call` by guest address (glue lookup, argument copy, guest frame) | `runtime/tx/tx_rt.c`, generated glue | Toy Commander: ~35% of game-thread samples (call_unhooked, glue_of, port_tx_enter, guest_fold) | Lookups cached; the call itself remains. Needs direct calls between translated functions |
| PowerVR TA lists parsed then drawn | `pvr/ta_parse.c`, `pvr/pvr_render` | Power Stone 2: ~0.84 ms per tick | Open |
| Saturn VDP1 and VDP2 software renderer | `saturn/sat_vdp*.c` | Robo Pit (MAGNUS, real clock, `/O2`): VDP2 compose 5–8.4 ms per frame; VDP1 draw 0.8–2 ms in the movies and title, 20.8 ms in the ROBOT PLANT menu (full-screen polygon layers drawn per pixel with a division per step). 3597 of 3599 frames over 6.94 ms | VDP2 compose in scanline bands across cores (`base/bands.c`, `--bands`, 4 by default) and frames shown by a thread of their own (`base/present_cpu.c`, `--present-thread`), ee06456a: identical shots, planted faults caught. The user's laptop, launcher path, no window, real clock, fight route: work p99 4.12 ms (VDP2 0.90 median, VDP1 2.08 p99, tick 1.46 p99), 3 of 5599 frames over; before, 12.89 ms. The shown-frame p99 there is not measured (no window, no `play summary`); MAGNUS in a window shows 144.0, shown-frame p99 7.3 ms. Still the software renderer by default. VDP1 and VDP2 on the GPU are selectable (`saturn/sat_v1g.c`, `sat_v2g.c`, `sat_v2p.c`; `--vdp1 gpu|soft|check`, `--vdp1-scale`, `--vdp2 gpu|soft|check`, game.json `vdp2`, unset for every game), landed 2026-11-22: whole runs gpu = soft 0 differ and `--vdp2 check` 0 pictures differ on DF, Saturn Bomberman and Robo Pit. No game is switched yet: Dragon Force gains nothing while Clearer text keeps its lists and compose on the CPU, and its late frames rise (1.1 against 0.13 per 1000 on MAGNUS). In-between frames are a later step |
| Saturn's two SH-2s as fibers, SCU, SMPC, CD block | `saturn/sat_*.c` | Robo Pit (MAGNUS, real clock, `/O2`): the 10–14 ms game tick was waiting, not work: loops on the vertical-blank flag, the drive's status and the main loop. With those named (`--vblank-wait`, on by default) the tick is 0.4–2 ms, and a whole frame is 6.6 ms median, 15.2 ms p99 headless on the main laptop through logos, menu and a fight (5499 frames, 2488 over 6.94 ms; the rest is VDP2 about 3.8 ms and VDP1 up to 4 ms) | Open |
| Saturn sound: the 68000 running the game's own driver, and the SCSP | `saturn/sat_m68k.c`, `sat_scsp.c`, `sat_scsp_mix.c`, `tools/m68k_translate.py` | Dragon Force battle (MAGNUS): audio 2.0 ms a frame in step on the game's thread; the 68000 interpreter was most of it | Off the frame's critical path (onboard-tool 71f3ff805): the sound frame runs on a thread of its own (game.json `sound_thread`, `DP_SOUND_THREAD=0` in step); the driver's 68000 code translated to C ahead of time per game (`port/game/<game>_m68k_native.c`, `DP_M68K_NATIVE=0` the interpreter); idle loops skipped a whole number of passes (Dragon Force 27–32 %, Saturn Bomberman 62 %, Robo Pit 18 % of 68000 clocks; `DP_M68K_IDLE=0` off); the mixer a voice at a time (`DP_SCSP_MIX=0` the per-sample answer key). Proven: 32 recordings byte-exact on Dragon Force map and battle, Saturn Bomberman and Robo Pit, every switch either way. Audio on the game's thread 2.0 → 0.07 ms (Dragon Force battle). Still the emulated driver: a native driver is later |
| Saturn movies: the game's own Cinepak decode on the SH-2s, SCU DMA and VDP1 | `saturn/sat_movie.c`, `base/cinepak.c` | Robo Pit, MAGNUS, real clock, no window: the host player makes a picture in under 1 ms (0 over 6.67 ms) against the emulated movie stretch's 11–14 ms ticks; play verdict pass, make_ms p99 4.96–5.84. Picture after sound 3.3 ms (KOKO, OPENINGM) and 5.2 ms (LOGO) median, against Mednafen's 21.6, 33.0 and 82→9 ms (measured before presenting): **a deliberate improvement** — the host shows each picture as its sound plays instead of after the SH-2 decode and VDP1 copy, so LOGO's 5 ms against Mednafen's 33 is kept, not matched | Replaced per game behind game.json `movie` and `--movie-native` (on in play runs; checks and `--det` keep the emulated player). Proven 2026-11-08 on DP master af3820cf (widescreen): switch off, the long det route is identical (445 shots, same save). Switch on, det, against the emulated player blank for blank: the original's open wait (`open_blanks` 6), sound start, pictures and end give returns at 441, 739 and 2597 as emulated; START at 201 and 344 skips by the original's rule (201 not taken, KOKO returns at 348 as emulated, LOGO 646 against 647); A+B+C+START calls the game's check 06004094 at 253 and returns −1 at 255 as emulated, LOGO 553 as emulated. **Not matched: the title is read 2 blanks early in det (2611 against 2613); real clock 2580–2590 against the emulated 2591–2605** (on the kit's real clock each emulated movie runs about 6 blanks longer than in det). The drive state is identical from blank 2602; the game's file loop before the title runs 174 times against 243. Suspected cause, not proven: the original movie runs its own SGL copy, which shares the game's GBR work area and writes the state word read by 0607f678 after OPENINGM (0xb2ef emulated against 0xaf5b native); the native player does not touch it. Accepted by the user ("Yes, merge it") as it stands |
| Dreamcast system bus, G1/G2 and PowerVR registers as plain storage (physical 0x005f0000..0x005fffff, P2 and P1 forms) | `runtime/guest_mem.c` (`hw_regs_init`) | None: no code runs on an access; a store or load there is one memory access | Bring-up only, added 2026-12-06 (card dcboot2). Not reached on the games that boot: their kit SDK modules replace the library calls above these registers. It turns a fault in translated library code the kit cannot name (Dynamite Cop's 1998 Shinobi/Kamui build) into a store that lands; nothing acts on a value, and the run's log lists the words set. To be replaced by naming that library (kit SDK modules), never by a register model |
| Dreamcast video memory as guest code stores into it (card dc-ingame6): the 64-bit path (0xa4000000/0x84000000) is the renderer's texture memory itself, the 32-bit path (0xa5000000/0x85000000) a section whose changed words are merged into it through the bank interleave | `runtime/guest_vram.c` | The guest views are read-only until written: one fault per page written per frame, then a merge and the texture cache told at the next render (`port_vram_sync`); nothing for a game that never stores there | Bring-up, for a Kamui that runs as translated C (Dynamite Cop: its texture loads and kmiCopyToPVRMemory). The kit's own Kamui modules upload through pvr_vram and never reach it. Not modelled: the 0x06/0x07 mirrors, kit writes showing in the 32-bit view, undo of a store made in an in-between frame |
| SH-4 on-chip modules in P4 as plain storage (UBC, BSC, DMAC, CPG, RTC, INTC, TMU, SCI, SCIF: 64 KB each from 0xff200000..0xffe80000; CCN at 0xff000000 already was) | `runtime/guest_mem.c` (`p4_blocks_init`) | None: no code runs on an access | Bring-up only, added 2026-12-06 (card dcboot3). Not reached on the games that boot. Dynamite Cop's unnamed system init sets the DMA controller (DMAOR, channel 2) and waits for DMAOR to read back: the store lands and reads back instead of faulting; the run's log lists the blocks written. A timer count never moves, so a loop waiting on one stops there. To be replaced by naming that library, never by a register model |
| Dreamcast Maple bus DMA at register level (card dc-ingame7): a transfer list at SB_MDSTAR answered at once when the game sets SB_MDST (or at the blank with SB_MDTSEL), SB_MDST cleared and a masked DMA-end interrupt delivered at the next kit blank; the standard controller on A..D (the frame's host_pads_read) and a memory card (VMU storage, LCD, clock) in the --vmu sockets, default A1, its image the same vmu_save_<socket>.bin file sdk/bu_vmu.c keeps | `runtime/maple_bus.c` (with `sdk/vmu_flash.c`, built in once) | A two-word check each vertical blank; once the game turns SB_MDEN on, an any-call hook (two register words a guest call) and one transfer a frame (not measured) | Bring-up, for a game whose Shinobi peripheral library runs as translated C because sdk/maple_pad.c and sdk/bu_vmu.c need headers it lacks (Dynamite Cop). Games on those modules never set SB_MDEN, so nothing runs for them. Not modelled: the vibration pack, the light gun and keyboard. To be replaced by the kit's pd*/bu* modules for header-less games |
| Dreamcast Kamui's lowest hardware calls: the PowerVR chip identity (CHIP_ID, CHIP_REVISION read as a retail core 6) the display's scan line (SYNC_STATUS, one line a read, the wrap waiting for the kit's vertical blank) and Kamui's level 6 interrupt handler called at each kit vertical blank with the status register showing only "vertical blank in" | `sdk/kamui_hw.c` (`kmiReadRegister`, `kmiRegisterPhIntHandler`, `kmiWaitVlank`) | One call of the game's translated Kamui handler a vertical blank (not measured: no game reaches a frame through it yet) | Bring-up only, added 2026-12-06 (card dc-boot4). Added by name (port/tools/sdk_auto.py) to a game whose registry names these Kamui internals from the library matcher; no game that boots names them. Dynamite Cop's 1998 Kamui 1.03 ran as translated C and looped forever in kmiInitializeDevice (the identity read 0) and wrote its handler to VBR + 0x224 (the port has no VBR). To be replaced by kit Kamui modules for that Kamui build (drawing through pvr/), which make these calls unreachable |
| Dreamcast PowerVR Tile Accelerator input as Kamui 1.03's translated code drives it: channel 2 DMA and store-queue sends (QACR area 4) split into display lists, the list-end, DMA-end and render-end interrupts raised to Kamui's handler, STARTRENDER drawing the lists through `pvr/`, the YUV converter (macroblocks sent to 0x10800000 written as YUV422 texels, end-of-YUV interrupt; Sofdec movie frames), and a frame of CPU time after 100,000 guest calls with no vertical blank | `sdk/kamui_ta.c` (with `sdk/kamui_hw.c` `kamui_hw_raise`, `kmiWriteRegister`; `tools/tx_sqfast.py` SENT; `runtime/tx/tx_rt.c` hooks at address 0) | An any-call hook on every guest call (one register-block check each) and one log-free call per 32-byte store-queue send (not measured: Dynamite Cop draws only Kamui's empty frames so far) | Bring-up only, added 2026-12-07 (card dc-draw). Dynamite Cop: 3 vertical blanks before, then a scene drawn every frame (about 3,000 in a 20 s run). To be replaced by kit Kamui modules for that Kamui build (drawing through pvr/ by name), which make the register path unreachable |
| Dreamcast Holly G2 DMA channels 0–3: a software start copies between guest RAM and sound RAM or the mapped modem window. Completion clears start, advances the addresses and raises the channel's interrupt through the SDK dispatcher when unmasked. | `runtime/holly_g2.c` | One guard exception and single step per access to the G2 DMA page. The interrupt status and mask page is guarded once a DMA starts. | Bring-up for games using the translated G2 driver. Transfers complete synchronously and absent devices read as zero. |
| Dreamcast AICA registers reached from translated C: guarded storage at physical 0x00700000 (P2, P1) whose reads and writes go to the ARM7 model (`aica_arm.c`), the game's own driver started on the reset's release, and translator C's repeated sound-RAM reads letting the driver run | `runtime/aica_trap.c`, `runtime/tx/tx_spin.c` (`port_tx_sound_poll`) | One exception and one single step per register access (not measured; the library touches the registers at start-up and per command), one out-of-line call per 32-bit sound-RAM read once the ARM runs, plus the ARM7 interpreter's own cost (row above) | Bring-up only, added 2026-12-06 (card dc-boot5). Dynamite Cop's libsnd 0.77 (NAOMI library, AM R&D) writes the chip inline, so there is no accessor to replace as Power Stone 2 replaces its SndDrv_Write32/Read32; the games that boot never reach it. To be replaced by naming that library and kit modules at its API (then the driver itself, as the ARM7 row) |
| GameCube hardware | No port kit yet | None | Design to the budget from the start |
| Xbox 360 hardware | `targets/xbox360_ppc/port/` (being built) | None | No model allowed, see "New console kits start with no hardware model" |
| Xbox 360 Xenos colour rules from COGBox (MIT, with Xenia BSD-3 parts): resolve exponent bias, 7e3 encode, decode and range clamp, 16-bit fixed point decode, a render target's own exponent bias | `targets/xbox360_ppc/port/runtime/xb_xenos_colour.h` on kit branch `x360-th` (Too Human bring-up) | None: one clamp in the scaled resolve's pixel shader, and one multiply per pixel in every converted pixel shader (a factor of exactly 1 when off) | The 7e3 clamp is a bring-up and answer-key layer, off by default behind `XB_COGBOX_7E3=1` (the scaled resolve clamps its source to what a console 7e3 target holds before the exponent bias) The render target's own exponent bias (the pixel shader's colour times 2^RB_COLOR_INFO's exponent bias, read from the surface header's +0x1c) is the console's rule and on by default since 2026-12-10, when Full Auto's in-race shadow map (a +5 target resolved with -5) needed it; `XB_COGBOX_RT_BIAS=0` turns it off. Added 2026-11-07. Not in any play path: Too Human has no launcher entry or live line past the opening yet. To be replaced by native drawing that keeps the game's colours in its own terms |

Not emulation, but on the same bill: ports are 32-bit, and the kit compiles at the judge's `/O1`
(`port/CMakeLists.txt`). The kit's own C now builds at `/O2` (`PORT_KIT_O2`, on). The game's C at `/O2` (game.json `game_o2`, `PORT_GAME_O2`, `build.py --game-o2`) is
identical on the Toy Commander replay (24 frames, audio) and ~10% faster; it is off until the other games' replays are proven. On Power Stone 2 it is identical and about 2% faster, so not worth turning on there.

## Work counters

Exact counts of a fixed-clock replay's work catch a slowdown on every commit; timing runs stay the judge of the target. Rows, baselines, proof and limits: `docs/proofs/work_counts/README.md`, `port/README.md`.

## Shown frames: in-between frames per game

The tick keeps its original rate; the frames between ticks come from `runtime/frame_extra.c` (`--present interp`).
A game gets them from its own draw function (`port_set_extra_draw`: Toy Commander, `frame_interp.c`) or, with
`--interp-scene on`, from the renderer: `pvr/pvr_blend.c` keeps the scene it parsed before this one and an in-between
frame draws this scene's batches with each vertex part of the way back to where it was a tick ago. No game code runs
(no copy of guest RAM, nothing to undo); a batch that did not match, or a triangle that moved over 80 pixels, changed
depth by more than half or moved its texture coordinates by more than half a texture, is drawn as it is. The tick's own
frame is never touched. An in-between frame shows the scene one tick late (the same latency as the draw-function route).
A flip that does not wait (Kamui 1, Spawn: the game waits for the blank itself) holds its frame; the game's next wait
for the blank draws the in-between frames, with the textures and registers the held scene was drawn with kept, and
shows the frame itself only if none was drawn (`port_extra_flip`, `port_extra_land`).

A game that names its per-part 3D draw (game.json `part_draw`) gets in-between frames from game state instead: each vertex is tied at parse time to the object part that wrote it, and a part that kept its object, stamp and vertex count is blended from its own vertices a tick before as (x w, y w, w), so it moves as the part and the camera moved, in perspective. Nothing is paired by screen position, so nothing ghosts (`pvr/pvr_parts.c`).

| Game | In-between frames | Switch | Proof so far | Not proven |
|---|---|---|---|---|
| Power Stone 2 | From object parts (`pvr/pvr_parts.c`, game.json `part_draw`): each vertex of a part blended from its own vertex a tick before, in perspective; 2D and changed parts as the latest tick drew them. What a blend can't show is held: a scene where half the parts' vertices are new or gone (a cut, one logo for another) gets no in-between frames, and a part that turned back the way it came (a pulse at its peak) is drawn where it was a tick before. About 0.15 ms an in-between frame | On by default with `part_draw` and `interp_scene` (`--interp-parts off`: scene blending) | Kit 2026-11-05: replays 20261030-215535, 20261031-233517, 20261031-200548 and 20261104-193034 (160,836 frames) and their sound byte-identical to master's `--present tick`; planted `--fault-at` caught. Truth pictures against the real frame between (fight median 2.69, scene blending 3.18, holding 12.85). laptop2, real clock, 2560x1600, fights: shown_fps 143.8, frame_ms p99 7.76, tick_ms worst 14.92 (14.10 ticks only). The user's laptop through the launcher, live game 94956802 on this kit (2026-11-05, 12000 blanks): shown 144.2 fps, frame_ms 6.95/7.25/192.85 (the worst a load), 216 of 28,800 gaps 7.29 ms or more (0.75%), tick_ms 1.12/4.09/17.00. Holds (kit 2026-11-05): the title logo's truth pictures 0 of 127 frames worse than holding (3 held, median 0.65; before holds 3 were worse: 420, 426 and 574, the CAPCOM logo gone, a white flash and the pulse's turn), fight frames 31000-31255 median 2.74 with none worse; every local PS2 recording (6 distinct, 172,784 frames) and its sound identical to `--present tick`; planted `--fault-at` caught. The user's laptop while they were working on it (indicative only), headless, real clock, 2560x1600, fights: shown_fps 145.3, frame_ms 6.95/8.17/65.11, tick_ms 6.30/11.12/30.51 | One fight frame, 35168 of 20261104-193034, is worse than holding: the camera cuts within one tick, and the truth test blends across two. Timing with holds on an idle machine |
| Spawn | The same, through Kamui 1's flip (held frame) | the same | Replays 20261030-202531 (to 4658) and 20261030-192634 (to 1173): every 100th tick frame identical, and sp1 every 3rd frame (273 frames) identical; WAVs identical; 4,760 and 1,478 in-between frames | Real-clock rate; a split-screen or multi-render frame (only the last render of a tick is redrawn) |
| Toy Commander | Scene blending, game.json `interp_scene` (`--interp-scene off` selects its own draw function) | `--present interp` | Flying route to blank 14000, 2560x1600, `--interp-frames 2`: 60 tick frames (every 300th) and the 41 MB WAV byte-identical to `--present tick`, and to the draw function route; pictures of the in-between frames compared with the draw function's in menus and in flight, and at 16:9 | Only the user can judge motion: positions blend in screen space, so a fast turn is a little off where the draw function is right. Real clock at 2560x1600, and the user's laptop |
| Toy Commander, before | Its own draw function | `--interp-scene off` | Replay 20261031-121005 to 20057 with `--interp-scene on --present interp`: 46 files (every 500th frame and refs) and the WAV identical to `--present tick`; scene mode only draws before the game registers its function, in the movie windows nothing is drawn (`gfx_movie_on`) | Scene blending there is not meant to carry the movie windows (still ~31 vblank a second, see the tick design) |

Planted-fault check: small scenes worked by hand (blend values, guards, matching, copying) caught four planted mistakes in `pvr_blend.c`.

Dated run notes (measurements and proofs, by game) are in `docs/proofs/runtime/RUNS.md`; older ones (playtests, spikes and timings, 2026-10-31 to 2026-11-05) are in git history, and what they taught is in `docs/LESSONS.md`, "Ports and frame timing".
