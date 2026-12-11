"""Run bounded, headless Dreamcast boot passes until M4 or until the evidence stops improving.

Nearest existing: autoonboard.py --only boot - it makes one boot attempt and leaves the next press to the operator.
"""
import argparse
import json
from pathlib import Path
import time

from onboard_dc_loop_pass import boot_pass, remote_loop
from onboard_dc_iso import raw_image
from onboard_seed_sync import is_lean
from core.filelock import locked, write_atomic

DEFAULT_PASSES, DEFAULT_TRANSLATE_PASSES, DEFAULT_SECONDS = 4, 8, 2900
REPORT = "dc_loop.json"
LEVELS = ("M1", "M2", "M3", "M4")


def run_loop(run_pass, max_passes=DEFAULT_PASSES, emit=print, *, max_translate_passes=DEFAULT_TRANSLATE_PASSES):
    """Resume translation under its own cap and compare missing calls from consecutive boots."""
    if min(max_passes, max_translate_passes) < 1:
        raise ValueError("pass limits must be positive")
    started = time.monotonic()
    passes, best = [], 0
    boot_count, translate_count = 0, 0
    previous_boot, allow_partial = None, False
    while boot_count < max_passes:
        number = len(passes) + 1
        before = time.monotonic()
        row = run_pass(number, allow_partial)
        row.update(pass_number=number, seconds=round(time.monotonic() - before, 2))
        passes.append(row)
        if row.get("stage") == "translate":
            translate_count += 1
            rows, prior = row.get("translated_rows"), row.get("translated_rows_before")
            emit(f"Translate slice {translate_count}/{max_translate_passes} ({row['seconds']:.2f} s), "
                 f"{row['end']}, {rows if rows is not None else 'unknown'} rows recorded")
            if row.get("error"):
                status, reason = "ERROR", row["error"]
                break
            allow_partial = rows is not None and rows == prior and not row.get("translation_set_aside")
            if translate_count >= max_translate_passes and not (row.get("translate_ready") or allow_partial):
                status, reason = "LIMIT", f"reached the {max_translate_passes}-slice translation limit; {row['end']}"
                break
            continue
        boot_count += 1
        milestones = row["milestones"]
        reached = max((i for i, name in enumerate(LEVELS, 1) if milestones.get(name)), default=0)
        improved = reached > best
        best = max(best, reached)
        stubs, no_host = set(row["stubs"]), set(row["no_host"])
        emit(f"Boot pass {boot_count}/{max_passes} ({row['seconds']:.2f} s), "
             + ", ".join(f"{m}={'yes' if milestones.get(m) else 'no'}" for m in LEVELS)
             + f", {len(stubs)} stubs, {len(no_host)} NO_HOST, vb {row['vb']}, {row['end']}")
        if milestones.get("M4"):
            status, reason = "PASS", "M4 gameplay advance detected"
            break
        if row.get("error"):
            status, reason = "ERROR", row["error"]
            break
        rows_grew = (row.get("translated_rows") or 0) > (previous_boot.get("translated_rows") or 0) if previous_boot else False
        if (previous_boot and not improved and not rows_grew and stubs == set(previous_boot["stubs"])
                and no_host == set(previous_boot["no_host"])):
            same_fault = row["fault_key"] == previous_boot["fault_key"]
            status = "STUCK"
            reason = ("same missing calls and fault in two consecutive passes" if same_fault else
                      "milestones and missing calls did not improve across two consecutive passes")
            reason += f"; stubs: {', '.join(sorted(stubs)) or 'none'}; NO_HOST: {', '.join(sorted(no_host)) or 'none'}; {row['end']}"
            break
        previous_boot = row
    else:
        status, reason = "LIMIT", f"reached the {max_passes}-pass limit without M4; {passes[-1]['end']}"
    return {"status": status, "reason": reason, "pass_count": len(passes),
            "boot_pass_count": boot_count, "translate_pass_count": translate_count,
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "highest_milestone": LEVELS[best - 1] if best else None,
            "milestones": {m: any(p["milestones"].get(m) for p in passes) for m in LEVELS}, "passes": passes}


def positive_int(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", type=Path, help="project folder (defaults to the disc's parent)")
    ap.add_argument("--disc", type=Path, help="Dreamcast .gdi, .cue or cooked high-density .iso track")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--here", action="store_true", help="run headlessly on this build machine (default)")
    mode.add_argument("--host", help="SSH nickname of the build machine")
    ap.add_argument("--remote-project", help="project folder on the build machine")
    ap.add_argument("--remote-dp", help="DecompPipeline checkout on the build machine")
    ap.add_argument("--no-sync", action="store_true", help="use the build machine's checkout and disc as they are")
    ap.add_argument("--max-passes", type=positive_int, default=DEFAULT_PASSES, help="maximum boot attempts")
    ap.add_argument("--max-translate-passes", type=positive_int, default=DEFAULT_TRANSLATE_PASSES,
                    help="maximum setup and translation slices")
    ap.add_argument("--seconds", type=positive_int, default=DEFAULT_SECONDS, help="onboarding time budget per pass")
    ap.add_argument("--dedicated", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.project is None and a.disc is None:
        ap.error("supply --project or --disc")
    if a.host and not a.remote_project:
        ap.error("--host needs --remote-project")
    project = (a.project or a.disc.parent).resolve()
    disc = a.disc.resolve() if a.disc else None
    try:
        if a.host:
            result = remote_loop(a, project, disc, REPORT)
        else:
            state = project / ".work" / "onboard"
            with locked(state / REPORT, wait=0):
                if disc and disc.suffix.lower() == ".iso":
                    disc = raw_image(disc, state)
                lean = is_lean(project / "decomp")
                result = run_loop(lambda n, stalled: boot_pass(project, disc, a, n, lean or stalled), a.max_passes,
                                  lambda line: print(line, flush=True), max_translate_passes=a.max_translate_passes)
                write_atomic(state / REPORT, json.dumps(result, indent=2) + "\n")
    except (OSError, ValueError, LookupError, RuntimeError) as exc:
        ap.exit(2, f"ERROR: {exc}\n")
    print(json.dumps(result, indent=2), flush=True)
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
