"""Replay Full Auto's route to Gauntlet headlessly against an existing build.

Nearest existing: AutoOnboard's onboard_x360.Boot checks bring-up inputs. This gate
uses a built port and the kit's scripted input, logs, screenshots and frame captures.
"""
import argparse
import hashlib
import os
import platform
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp

from full_auto_evidence import CAPTURES, KIT, MILESTONES, STOP_AT, assess
import xb_frame_audit

sys.path.insert(0, str(KIT))
from core.filelock import write_json  # noqa: E402

ENTRY = "82338758"
SIZE = "1280x720"
FRONTEND = "START@3000+6,A@3600+6,A@4000+6,A@4400+6,A@4800+6,A@5200+6,A@5800+6"
DRIVE = ",RT@5975+680,LSLEFT@6085+8,LSRIGHT@6110+8"
AUDIT_ALLOW = Path(__file__).with_name("full_auto_audit_allow.json")   # xb_frame_audit.py's allow-list for this game: it only shrinks
EXIT = re.compile(r"^EXIT: (.+?) after (\d+) vertical blanks \(code (\d+)\)", re.M)


def replay(args, out, driving):
    out.mkdir()
    for name in ("save", "tmp", "screens", "shots", "capture"):
        (out / name).mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("XB_", "FCAP_"))}
    env.update(XB_GAME_DIR=str(args.data), XB_SAVE_DIR=str(out / "save"), XB_PADLOG="1",
               TEMP=str(out / "tmp"), TMP=str(out / "tmp"),
               XB_SHOT_DIR=str(out / "shots"), XB_SHOT_AT="6080:6130:25",
               XB_FCAP_DIR=str(out / "capture"), XB_FCAP_AT=",".join(map(str, CAPTURES)),
               XB_DUMP=str(out / "screens"), XB_DUMP_EVERY="0",
               XB_DUMP_AT=",".join(map(str, MILESTONES.values())))
    log = out / "run.log"
    command = [str(args.exe), "--headless", "--size", SIZE, "--image", str(args.image),
               "--entry", ENTRY, "--log", str(log), "--seconds", "680", "--stop-at", str(STOP_AT),
               "--fixed-clock", "1", "--input", FRONTEND + (DRIVE if driving else "")]
    with (out / "console.log").open("wb") as stream:
        process = subprocess.run(command, cwd=args.exe.parent, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW, timeout=720)
    lines = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    match = EXIT.search(lines)
    return lines, {"exit code": process.returncode, "vertical blanks": int(match[2]) if match else 0,
                   "ended by": match[1] if match else "no exit recorded",
                   "STOPs": len(re.findall(r"^STOP\b", lines, re.M)),
                   "unconverted shader skips": max(
                       (int(n) for n in re.findall(r"d3d draw skipped \((\d+) so far\):[^\n]*no converted copy", lines)),
                       default=0)}


def audit(args, out, verdict):
    """xb_frame_audit.py over both replays: the build's shaders, the logs and the captures. A failure fails the gate."""
    result = xb_frame_audit.audit(args.shaders or args.exe.parent / "gen" / "shaders.json", [out / m / "run.log" for m in ("idle", "drive")],
                                  [out / m / "capture" for m in ("idle", "drive")], AUDIT_ALLOW)
    write_json(out / "frame_audit.json", result)
    verdict["checks"]["frame audit"] = {"ok": result["ok"], **xb_frame_audit.summary(result)}
    if not result["ok"]:
        verdict.update(status="error", result="FAIL", message="Frame audit failed: " + "; ".join(result["failures"][:4]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="directory that holds gate runs and the newest verdict.json")
    parser.add_argument("--report-project", type=Path, help="publish boot.json to this game's .work/onboard directory")
    parser.add_argument("--shaders", type=Path, help="the build's shaders.json for the frame audit (default: gen/shaders.json beside --exe)")
    args = parser.parse_args()
    for key in ("exe", "image", "data", "out"):
        setattr(args, key, getattr(args, key).resolve())
    args.out.mkdir(parents=True, exist_ok=True)
    out = Path(mkdtemp(prefix="run-", dir=args.out))
    verdict = {"stage": "boot", "gate": "full_auto_gauntlet", "status": "error", "result": "FAIL",
               "at": datetime.now().astimezone().isoformat(timespec="seconds"), "machine": platform.node(),
               "numbers": {"built": args.exe.is_file(), "entry": ENTRY},
               "paths": {"exe": str(args.exe), "evidence": str(out)}, "checks": {}, "replays": {}}
    try:
        for path in (args.exe, args.image, args.data / "default.xex", args.data / "smallF.dat"):
            if not path.is_file():
                raise ValueError(f"Missing Full Auto input: {path}")
        with args.exe.open("rb") as exe:
            verdict["exe_sha256"] = hashlib.file_digest(exe, "sha256").hexdigest()
        logs = {}
        for mode in ("idle", "drive"):
            print(f"Full Auto {mode} replay: {out / mode / 'run.log'}", flush=True)
            logs[mode], verdict["replays"][mode] = replay(args, out / mode, mode == "drive")
        assess(out, logs, verdict)
        audit(args, out, verdict)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        verdict["message"] = str(exc)
    for destination in (out / "verdict.json", args.out / "verdict.json"):
        write_json(destination, verdict)
    if args.report_project:
        destination = args.report_project.resolve() / ".work" / "onboard" / "boot.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_json(destination, verdict)
    print(f"{verdict['result']} | {verdict['message']} | {out / 'verdict.json'}", flush=True)
    return int(verdict["result"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
