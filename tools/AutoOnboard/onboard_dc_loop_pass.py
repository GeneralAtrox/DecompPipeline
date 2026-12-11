"""Run and observe one Dreamcast boot pass, or send the whole loop to a build box.

Nearest existing: onboard_dc_bootsplit - it settles one successful gate; the loop also needs fresh evidence from
boots that end before the gate and a single remote invocation that keeps all the pass inputs on the build box.
"""
import os
from pathlib import Path
import re
import subprocess
import sys

import autoonboard as AO
import onboard_dc_bootsplit as BS
import onboard_dc_checks as checks

TOOL = AO.S.TOOL
SETUP = ("project", "disc", "extract", "census", "symbols", "estimate", "translate")


def stage_args(verdicts, allow_partial=False):
    """Give translation its own slice. A lean workspace or a stalled translation can boot from partial rows."""
    status = verdicts.get("translate", {}).get("status")
    if verdicts.get("census", {}).get("status") in AO.DONE:
        if status in AO.DONE or (status == "partial" and allow_partial):
            return ["--only", "boot"]
        if status == "partial":
            return ["--from", "translate", "--until", "translate"]
    start = next(s for s in SETUP if verdicts.get(s, {}).get("status") not in AO.DONE)
    return ["--from", start, "--until", "translate"]


def translated_rows(verdict):
    nums = verdict.get("numbers", {})
    return nums.get("rows recorded", nums.get("scope") if verdict.get("status") in AO.DONE else None)


def boot_pass(project, disc, args, number, allow_partial=False):
    before = AO.load(project)
    stages = stage_args(before, allow_partial)
    stage = stages[-1]
    path = AO.state_dir(project) / f"{stage}.json"
    stamp = path.stat().st_mtime_ns if path.is_file() else None
    cmd = [sys.executable, str(TOOL / "tools" / "bounded.py"), str(args.seconds + 120), "--",
           sys.executable, str(Path(AO.__file__)), "--project", str(project), "--console", "dreamcast", "--here",
           "--partial-again", "0", "--seconds", str(args.seconds), *stages]
    if disc:
        cmd += ["--disc", str(disc)]
    if args.dedicated:
        cmd.append("--dedicated")
    rc = subprocess.run(cmd, cwd=TOOL, stdin=subprocess.DEVNULL,
                        env=dict(os.environ, DP_ONBOARD_REMOTE_PRESS="0")).returncode
    after = AO.load(project)
    verdict = after.get(stage, {})
    translate = after.get("translate", {})
    status = verdict.get("status")
    fresh = path.is_file() and path.stat().st_mtime_ns != stamp
    if fresh and stage == "boot" and status in ("ok", "error"):
        row = read_boot(project, verdict, number)
    elif fresh and stage == "translate" and status in AO.DONE + ("partial",):
        row = observation({}, {}, f"translate: {status}")
        row.update(translate_ready=status in AO.DONE,
                   translation_set_aside=translate.get("numbers", {}).get("set aside this run", 0))
    else:
        stopped = next((v for k, v in after.items() if k in SETUP and v != before.get(k)
                        and v.get("status") in ("error", "partial")), {})
        end = stopped.get("message") or f"onboarding exit {rc} before a new {stage} verdict; see the onboarding logs"
        setup_partial = stage == "translate" and stopped.get("status") == "partial"
        row = observation({}, {}, end, error=None if setup_partial else end)
    return dict(row, stage=stage, translated_rows=translated_rows(translate),
                translated_rows_before=translated_rows(before.get("translate", {})))


def read_boot(project, boot, number):
    port = project / "port"
    gate = boot.get("numbers", {})
    if not gate.get("built"):
        end = boot.get("message") or "boot did not produce a runnable build"
        return observation({}, {}, end, error=end)
    log = BS.last_log(project)
    if log is None:
        return observation({}, {}, "boot log unavailable", error="boot log unavailable")
    boot = AO.load(project).get("boot", boot)  # the gap worker publishes the checks before its marker settles
    nums, paths = boot.get("numbers", {}), dict(boot.get("paths", {}))
    facts = BS.port_log_facts(log)
    if "milestone" not in nums or (nums.get("gameplay_advance") and "gameplay_control_responds" not in nums):
        cfg = BS.read_json(port / "game.json", {})
        if not cfg.get("disc"):
            return observation(facts, {}, "boot has no disc configured", gate=gate, error="boot has no disc configured")
        disc = (port / cfg["disc"]).resolve()
        out = AO.state_dir(project) / "dc_loop_checks" / f"pass-{number}"
        nums, more = checks.start_check(port / "build" / BS.BOOT_DIR / "port.exe", disc, out)
        paths.update(more)
    paths["port.log"] = str(log)
    end = facts["fault"] or facts["exit"] or gate.get("ended by") or "no EXIT line"
    row = observation(facts, nums, end, gate=gate)
    row["paths"] = {k: str(v) for k, v in paths.items()}
    row["gameplay_run"] = nums.get("gameplay_run")
    row["gameplay_control_responds"] = nums.get("gameplay_control_responds", False)
    return row


def observation(facts, checks, end, *, gate=None, error=None):
    gate = gate or {}
    m1 = (gate.get("vertical blanks", 0) >= 100 and gate.get("ended by") != "watchdog"
          and (gate.get("ended by") == BS.STOPPED or bool(facts.get("exit") and not facts.get("fault"))))
    fault = facts.get("fault") or (checks.get("gameplay_run") or {}).get("fault")
    # Host PCs can change under ASLR. The exception code and access type are stable across these runs.
    match = re.match(r"(FAULT [0-9a-f]+) at [0-9a-f]+(?: \((read|write|execute)\b)?", fault or "", re.I)
    return {"milestones": {"M1": m1, "M2": bool(checks.get("non_black_frame")),
                           "M3": bool(checks.get("start_responds")),
                           "M4": bool(checks.get("gameplay_advance") and checks.get("gameplay_control_responds"))},
            "stubs": sorted({addr.lower() for _, addr, _ in facts.get("stubs", [])}),
            "no_host": sorted({f"{(int(addr, 16) & 0x1fffffff) | 0x80000000:08x}" for addr in facts.get("no_host", [])}),
            "fault": fault, "fault_key": match.groups() if match else fault,
            "vb": facts.get("progress", 0), "end": end, "error": error}


def remote_loop(args, project, disc, report):
    remote = AO.onboard_remote
    dp = remote.remote_dp(args.host, args.remote_dp, TOOL)
    suffixes = AO.S.CONSOLES["dreamcast"][2]
    remote_project = args.remote_project.replace("\\", "/").rstrip("/")
    image = f"{remote_project}/{disc.name}" if disc else None
    if not args.no_sync:
        synced = remote.sync(args.host, TOOL, dp, project, remote_project, disc, suffixes, seed=True)
        if "error" in synced:
            raise RuntimeError(synced["error"])
        for note in synced["notes"]:
            print(note, flush=True)
        image = synced["disc"]
    flags = ["dc-loop", "--max-passes", str(args.max_passes), "--max-translate-passes", str(args.max_translate_passes),
             "--seconds", str(args.seconds)]
    if image:
        flags += ["--disc", image]
    boot_check_seconds = BS.GAP_CAP + 180 + checks.SECONDS + checks.CHECK_BUDGET + 60
    seconds = (args.max_passes + args.max_translate_passes) * (args.seconds + 120) + args.max_passes * boot_check_seconds
    result = remote.run(args.host, dp, remote_project, flags, seconds)
    got = result.get("verdicts", {}).get(Path(report).stem)
    if not got or not got.get("pass_count") or result.get("rc") not in (0, 2):
        raise RuntimeError(result.get("error") or f"no loop result on {args.host}; see {result['log']}: "
                           + " | ".join(result.get("tail", [])[-4:]))
    return dict(got, host=args.host, remote_log=result["log"])
