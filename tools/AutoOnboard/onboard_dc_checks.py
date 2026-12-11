"""Dreamcast first picture, input-response and gameplay-advance evidence from bounded headless fixed-clock runs.

Nearest existing: onboard_sat.start_check and menu_step - their --shot flags are Saturn-only; Dreamcast captures with
--dump-frames, and the Saturn probe hunts each pad button's role where this one only carries the game forward.
The console's formatted VMU is mounted in A1, and every run has its own fresh data directory, so no run reads the game's
saves or the user's input. The playability ladder (CLAUDE.md, "Playability Milestone Ladder"):
  M2 non_black_frame   a sampled frame of either run is not all black (its PNG saved to inspect).
  M3 start_responds    the pressed run (A and Start alternating, PRESSES) differs from the idle run after a press.
  M4 gameplay_advance  an advance run (A and Start every ADV_STEP from vertical blank 300, as the boot's gap run presses,
                       ending at one of ADV_ENDS) keeps a live picture with its hands off: in the ADV_HANDS blanks after
                       the last press, at least LIVE_MIN sampled frames that are not black, are all different from each
                       other (no still or looping screen waiting for a press) and are none of the idle run's frames
                       over the same blanks (not the attract loop), with no FAULT line. From a checkpoint at the
                       start of that window, two replays must match the saved machine. The left stick and right
                       trigger must then visibly change at least two pictures compared with the hands-off branch
                       (gameplay_control_responds). The window's PNGs are the evidence to inspect.
The checkpoint run repeats the presses with session recording on (--state-save VB:1, port/runtime/dc_state.c).
The accepted M4 state (else the M3 state) can be copied out as m4_gameplay_vbN.state / m3_menu_vbN.state.
"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from onboard_sat import png_is_black, start_responds

PRESS_STEP = 300
PRESSES = {vb: "START" if i % 2 else "A" for i, vb in enumerate(range(PRESS_STEP, 2701, PRESS_STEP))}
LOOK, HOLD, SECONDS = 120, 10, 45
STOP = max(PRESSES) + LOOK + 1
# Dreamcast numbers its dumps by rendered frame. Sample densely around the first presses, and across the rest
# of the run, under the kit's 256-frame list limit. Match captures using the vblank reported by the port.
FRAMES = sorted(set(range(0, STOP, 60)) | set(range(120, 218)) | set(range(278, 385)))
DUMP = re.compile(r"^gfx: frame (\d+) dumped \(vblank (\d+)\)", re.M)
# The advance runs: the boot's gap-run presses (onboard_dc_bootsplit.PRESSES: A then Start every 150 blanks from 300),
# which carried Dynamite Cop, PenPen and Hydro Thunder through their menus, stopped at each end (each an A: confirm)
# and then hands off for ADV_HANDS blanks. Their frames: every ADV_EVERY-th rendered frame (250, under the 256 limit).
ADV_STEP, ADV_ENDS, ADV_HANDS, ADV_EVERY = 150, (1500, 2400, 3300, 4200), 600, 20
ADV_STOP = max(ADV_ENDS) + ADV_HANDS
ADV_FRAMES = list(range(0, ADV_EVERY * 250, ADV_EVERY))
ADV_SECONDS, JOBS, LIVE_MIN = 120, 3, 4
CONTROL_VB, CONTROL_DELAY = 160, 15
CHECK_BUDGET = 450  # after the first picture budget, including advance runs and all checkpoint work


def adv_presses(end):
    return {vb: "START" if i % 2 else "A" for i, vb in enumerate(range(300, end + 1, ADV_STEP))}


def inputs_of(presses):
    return ",".join(f"{button}@{vb}+{HOLD}" for vb, button in presses.items())


def capture(exe, disc, folder, seconds, inputs=None, frames=None, stop=None, extra=()):
    """One headless fixed-clock run of exe into folder (its log, frames and data directory); its exit code, "timeout" or
    the error. The run's own output goes to folder.name.log two folders up. --input stays the last two arguments."""
    folder.mkdir()
    cmd = [str(exe), "--disc", str(disc), "--headless", "--fixed-clock", "1", "--present", "tick",
           "--seconds", str(seconds), "--stop-at", str(stop or STOP), *(extra or ["--record", "off"]), "--vmu", "A1",
           "--data-directory", str(folder / "data"), "--log", str(folder / "port.log"),
           "--dump-frames", ",".join(map(str, frames or FRAMES)), "--dump-dir", str(folder)]
    if inputs:
        cmd += ["--input", inputs]
    with (folder.parent.parent / f"{folder.name}.log").open("wb") as log:
        try:
            return subprocess.run(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=seconds + 5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
        except subprocess.TimeoutExpired:
            return "timeout"
        except OSError as exc:
            return str(exc)


def run_log(folder):
    log = folder / "port.log"
    return log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""


def frames_by_vblank(folder):
    frames = {}
    for frame, vb in DUMP.findall(run_log(folder)):
        path = folder / f"frame_{int(frame):06d}.png"
        if path.is_file():
            frames[int(vb)] = path
    return frames


def response_frame(idle, pressed):
    common = sorted(idle.keys() & pressed.keys())
    for press in PRESSES:
        for vb in common:
            if not press + LOOK <= vb < press + PRESS_STEP:
                continue
            yes, _ = start_responds({vb: idle[vb].read_bytes()}, {vb: pressed[vb].read_bytes()})
            if yes:
                return press, vb
    return None, None


def faulted(folder):
    m = re.search(r"^FAULT [^\n]*", run_log(folder), re.M)
    return m[0].strip() if m else None


def live_window(idle, run, end):
    """The sampled vertical blanks of run (vb -> PNG path) in end's hands-off window when they pass M4 (module
    docstring) against idle (the idle advance run's frames), else []."""
    lo, hi = end + LOOK, end + ADV_HANDS
    got = [(vb, run[vb].read_bytes()) for vb in sorted(run) if lo <= vb <= hi]
    seen = {idle[vb].read_bytes() for vb in idle if lo - ADV_STEP <= vb <= hi + ADV_STEP}
    if not seen:  # no idle frames there to tell gameplay from the attract loop
        return []
    live = [(vb, f) for vb, f in got if not png_is_black(f)]
    if len(live) < LIVE_MIN or len(live) < len(got) or len({f for _, f in live}) < len(live) or seen & {f for _, f in live}:
        return []
    return [vb for vb, _ in live]


def stub_summary(folder):
    """STUB lines and calls with no host function of a run's log (onboard_dc_bootsplit.port_log_facts)."""
    import onboard_dc_bootsplit as BS
    f = BS.port_log_facts(folder / "port.log")
    return {"stubs": len(f["stubs"]), "no_host_calls": len(set(f["no_host"])), "vb": f["progress"], "fault": f["fault"]}


def remaining(deadline):
    return max(0, min(ADV_SECONDS, int(deadline - time.monotonic()) - 5))


def checkpoint(exe, disc, root, out, presses, vb, name, seconds):
    """The presses again with the session recording on, a state saved at vb (--state-save vb:1), copied to out/name;
    its path, or None when the run saved none."""
    if not seconds:
        return None
    folder = root / f"checkpoint_{name}_{vb}"
    capture(exe, disc, folder, seconds, inputs_of(presses), [0], vb + 30,
            ["--record", "on", "--state-save", f"{vb}:1"])
    got = sorted((folder / "data").rglob("slot1.state"))
    if not got:
        return None
    dst = out / f"{name}_vb{vb:06d}.state"
    shutil.copyfile(got[0], dst)
    return dst


def control_responds(exe, disc, root, state, vb, frame, seconds):
    """Compare two continuations of the same verified state over the next CONTROL_VB vertical blanks."""
    if not seconds:
        return False
    press, stop = vb + CONTROL_DELAY, vb + CONTROL_VB
    hold = stop - press
    runs = {"idle": (root / f"control_idle_{vb}", None),
            "pressed": (root / f"control_pressed_{vb}", f"LSLEFT@{press}+{hold},R@{press}+{hold}")}
    frames = range(frame, frame + CONTROL_VB + 1, 3)
    extra = ["--record", "off", "--state-load", f"{vb}:{state}"]
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        exits = list(pool.map(lambda run: capture(exe, disc, run[0], seconds, run[1], frames, stop, extra),
                              runs.values()))
    for rc, (folder, _) in zip(exits, runs.values()):
        log = run_log(folder)
        if rc != 0 or faulted(folder) or f"state: check at vertical blank {vb}: the machine is the state's" not in log:
            return False
    idle, pressed = (frames_by_vblank(folder) for folder, _ in runs.values())
    differences = 0
    for at in sorted(idle.keys() & pressed.keys()):
        if not press < at <= stop:
            continue
        a, b = idle[at].read_bytes(), pressed[at].read_bytes()
        if a != b and not png_is_black(a) and not png_is_black(b):
            differences += 1
            if differences >= 2:
                return True
    return False


def advance_check(exe, disc, root, out, deadline, save_state):
    """Find a live window with a visible response to gameplay controls."""
    runs = {"late": (None, ADV_STOP), **{f"adv{e}": (adv_presses(e), e + ADV_HANDS) for e in ADV_ENDS}}
    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        exits = dict(zip(runs, pool.map(lambda t: capture(exe, disc, root / t, ADV_SECONDS, inputs_of(runs[t][0])
                                                          if runs[t][0] else None, ADV_FRAMES, runs[t][1]), runs)))
    idle = frames_by_vblank(root / "late")
    nums, paths = {"gameplay_advance": False, "gameplay_control_responds": False,
                   "gameplay_end_press_vb": None, "gameplay_vb": None,
                   "gameplay_check_exit": exits}, {}
    for e in ADV_ENDS:
        tag = f"adv{e}"
        run = frames_by_vblank(root / tag)
        window = [] if faulted(root / tag) else live_window(idle, run, e)
        if not window:
            continue
        vb = window[0]
        state = checkpoint(exe, disc, root, root, adv_presses(e), vb, "m4_gameplay", remaining(deadline))
        if not state or not control_responds(exe, disc, root, state, vb, int(run[vb].stem.split("_")[-1]), remaining(deadline)):
            continue
        nums.update(gameplay_advance=True, gameplay_control_responds=True, gameplay_end_press_vb=e, gameplay_vb=vb,
                    gameplay_window=[vb, window[-1]], gameplay_run=stub_summary(root / tag))
        for key, at in (("gameplay frame", vb), ("gameplay frame end", window[-1])):
            dst = out / f"{tag}_{run[at].stem}_vb{at:06d}.png"
            shutil.copyfile(run[at], dst)
            paths[key] = str(dst)
        if save_state:
            dst = out / state.name
            shutil.copyfile(state, dst)
            nums["checkpoint"] = f"m4_gameplay at vertical blank {vb}"
            paths["checkpoint"] = str(dst)
        return nums, paths
    last = f"adv{ADV_ENDS[-1]}"
    nums["gameplay_run"] = stub_summary(root / last)
    return nums, paths


def start_check(exe, disc, out, seconds=SECONDS, advance=True, save_state=True):
    """Return verdict numbers and saved PNG (and checkpoint) paths. No run uses the game's existing saves or data
    directory. advance: the M4 runs; save_state: publish the checkpoint at M4, else M3."""
    exe, disc, out = Path(exe).resolve(), Path(disc).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        runs = {tag: root / tag for tag in ("idle", "pressed")}
        inputs = inputs_of(PRESSES)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            exits = dict(zip(runs, pool.map(lambda tag: capture(exe, disc, runs[tag], seconds, inputs if tag == "pressed"
                                                                else None), runs)))
        files = {tag: frames_by_vblank(folder) for tag, folder in runs.items()}
        pictures = sorted((vb, tag) for tag, frames in files.items() for vb in frames)
        first_picture = next(((tag, vb) for vb, tag in pictures if not png_is_black(files[tag][vb].read_bytes())), None)
        first_press, compared = response_frame(files["idle"], files["pressed"])
        keep = {"picture frame": first_picture} if first_picture else {}
        if first_press is not None:
            keep.update({f"start frame {tag}": (tag, compared) for tag in runs})
        paths = {}
        for key, (tag, vb) in keep.items():
            dst = out / f"{tag}_{files[tag][vb].stem}_vb{vb:06d}.png"
            shutil.copyfile(files[tag][vb], dst)
            paths[key] = str(dst)
        numbers = {"non_black_frame": first_picture is not None, "start_responds": first_press is not None,
                   "start_button": PRESSES.get(first_press), "start_press_vb": first_press,
                   "start_compare_vb": compared, "start_check_exit": exits}
        deadline = t0 + seconds + CHECK_BUDGET
        if advance:
            got, more = advance_check(exe, disc, root, out, deadline, save_state)
            numbers.update(got)
            paths.update(more)
        if save_state and not numbers.get("gameplay_advance") and first_press is not None:
            presses = {v: b for v, b in PRESSES.items() if v <= first_press}
            state = checkpoint(exe, disc, root, out, presses, compared, "m3_menu", remaining(deadline))
            numbers["checkpoint"] = f"m3_menu at vertical blank {compared}" if state else "m3_menu: no state saved"
            paths.update({"checkpoint": str(state)} if state else {})
        numbers["milestone"] = ("M4" if numbers.get("gameplay_advance") else "M3" if numbers["start_responds"]
                                else "M2" if numbers["non_black_frame"] else "none")
        numbers["check_s"] = round(time.monotonic() - t0, 1)
        return numbers, paths


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--disc", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=SECONDS)
    parser.add_argument("--no-advance", action="store_true", help="M2 and M3 only (two runs)")
    parser.add_argument("--no-state", action="store_true", help="do not save a checkpoint in the report folder")
    args = parser.parse_args(argv)
    numbers, paths = start_check(args.exe, args.disc, args.out, args.seconds, not args.no_advance, not args.no_state)
    print(json.dumps({"numbers": numbers, "paths": paths}, indent=2))
    return 0 if numbers["non_black_frame"] and numbers["start_responds"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
