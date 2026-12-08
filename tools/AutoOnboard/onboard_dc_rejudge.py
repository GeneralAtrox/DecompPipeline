"""The boot stage's judge again after the translator or the judge changed, bounded: the stamp of their files is kept in
the translator C folder (STAMP), and when it moves the port-form judge runs once with dp_judge --keep-pass, so failing
and never-judged rows are judged again and so is any function whose C changed, while a passing function's unchanged C
keeps its row unjudged. Nothing runs again while the stamp holds.

Why: the stage judged only harnesses with no row, so a stale FAIL or NOTRANSLATE row was never redone after the
translator improved, and good functions stayed out of the build (Dynamite Cop, 2026-12-06: two of them).

Nearest existing: onboard_dc_boot.unjudged - harnesses with no row at all; core/verdict_memo.judge_stamp - the judge's
own stamp, which needs a mirror workspace (DECOMP_PROJECT) and does not cover the translator; tx_keep.TxKeep - keys
one function's translation, not a whole run. onboard_dc_boot.py is at its 400-line cap.

Also here, prepare_new: catalog functions with no harness, which the translate stage never prepared because the catalog
grew after its pass (Dynamite Cop, 2026-12-07: 5,932 catalog functions, 5,741 in the translate stage's scope of
2026-12-03; 10 the boot called had no C, and MAGNUS ran past them only because they were prepared by hand). Nearest
existing: onboard_dc_boot.start_gap - prepares the game's start alone; onboard_translate - the whole scope's pass,
far longer than a boot try.

Also here, bound: the boot's jobs (this prepare, the port-form judge, the build) end inside the press's own bound.
PenPen on laptop2, 2026-12-07: under the --host press's wrapper (onboard_remote: bounded.py 2,900 s, no follow) the
prepare (its 1,800 s) and the judge (2,400 s) ran past it every press, so the wrapper killed the run and no boot.json
was written. Nearest existing: onboard_sat's boot deadline (ctx.t0 + ctx.seconds) - for its flag sets only.
"""
import hashlib
import json
import os
import pathlib
import time

import onboard_stages as S

STAMP = "boot_judge_stamp.txt"
FILES = ("targets/dreamcast_sh4/translator/sh4translate/*.py", "targets/dreamcast_sh4/translator/tools/dp_judge.py",
         "targets/dreamcast_sh4/translator/tools/tx_keep.py", "targets/dreamcast_sh4/runtime/*.[ch]",
         "targets/dreamcast_sh4/target.json", "core/*.py")  # what the translator and the judge read of the kit


def stamp(tool):
    """The hash of FILES' paths and bytes in the kit at tool."""
    h = hashlib.sha256()
    for pat in FILES:
        for f in sorted(pathlib.Path(tool).glob(pat)):
            h.update(f"{f.relative_to(tool).as_posix()}\n".encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def results(txd):
    """The full port-form results file in txd, or None."""
    got = sorted(pathlib.Path(txd).glob("results_translated_sp_*_all.json"))
    return got[0] if got else None


def due(tool, txd):
    """Why the judge runs again although every harness has a row (the stamp moved, or none is kept yet), or None."""
    if not results(txd):
        return None
    f = pathlib.Path(txd) / STAMP
    was = f.read_text(encoding="utf-8").strip() if f.is_file() else None
    now = stamp(tool)
    return None if was == now else f"translator or judge files changed (stamp {was or 'none'} -> {now})"


def keep_args(txd):
    """dp_judge's --keep-pass over the full results file, when there is one."""
    r = results(txd)
    return ["--keep-pass", r] if r else []


def record(tool, txd):
    (pathlib.Path(txd) / STAMP).write_text(stamp(tool) + "\n", encoding="utf-8")


NEW_S, NEW_KILL_S, NEW_SLOW_S = 1800, 60, 300  # the whole list's bound; one function's kill (loops: the slow class)
# Kept back from a job's bound for what comes after it in the press: the verdict and the gaps stage (END_S), the build
# (BUILD_KEEP_S, before the judge), the judge (JUDGE_KEEP_S, before the prepare). A job never gets under MIN_S.
END_S, BUILD_KEEP_S, JUDGE_KEEP_S, MIN_S = 240, 600, 600, 60


def bound(ctx, full, keep=0, what=None):
    """A boot job's bound in s: full, cut so that keep s and END_S still fit before the press's own end (ctx.t0 +
    ctx.seconds: the stage batch's start and its --seconds, which on a --host press is the remote wrapper's bound).
    Not cut where the press's wrapper follows its rows past --seconds (a server press: onboard_translate.FOLLOWED_ENV).
    A cut bound is noted on ctx for the verdict (cut_notes) when what names the job."""
    from onboard_translate import FOLLOWED_ENV
    if os.environ.get(FOLLOWED_ENV) == "1":
        return full
    end = getattr(ctx, "t0", time.time()) + getattr(ctx, "seconds", 2900)
    b = max(MIN_S, min(full, int(end - END_S - keep - time.time())))
    if b < full and what:
        ctx.__dict__.setdefault("boot_cuts", []).append(f"{what} bounded at {b} s of its {full} s to end inside this press")
    return b


def cut_notes(ctx):
    """The bounds cut so far in this stage (bound), for its message; each said once."""
    out, ctx.boot_cuts = list(getattr(ctx, "boot_cuts", [])), []
    return out


def prepare_new(ctx, ws):
    """Prepares (tools/prepare_list.py, resumable) the catalog functions with no harness and no recorded refusal, so the
    port-form judge translates them with the rest; bounded, a try cut short goes on at the next boot. Returns what was
    done, or None when every catalog function has a harness or a refusal."""
    cat = json.loads((ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]
    ref = ws / "state" / "prepare_refusals.json"
    refused = set(json.loads(ref.read_text(encoding="utf-8"))) if ref.is_file() else set()
    new = [f["addr"] for f in cat if f["addr"] not in refused and not (ws / "harness" / f["addr"] / "meta.json").is_file()]
    if not new:
        return None
    b = bound(ctx, NEW_S, JUDGE_KEEP_S + BUILD_KEEP_S)
    if b < NEW_SLOW_S + MIN_S:  # not one slow prepare would end before the judge and the build must start
        return (f"{len(new)} catalog function(s) with no harness left for the next boot: {b} s of this press are left "
                f"for them before the judge and the build, and one prepare may take {NEW_SLOW_S} s")
    lst = ctx.project / S.STATE_DIR / "prepare_new.txt"
    lst.write_text("\n".join(new) + "\n", encoding="utf-8")
    rc, _ = S.run_tool(ctx, "boot", ["tools/prepare_list.py", "--project", ws, f"@{lst}", "--serve",
                                     "--kill-s", NEW_KILL_S, "--kill-s-slow", NEW_SLOW_S,
                                     "--rows", ws / "state" / "wave_game_prepare.tsv"], b,
                       why=f"onboard boot of {ctx.name}: prepare {len(new)} catalog function(s) with no harness",
                       changed=f"{len(new)} catalog functions without a harness")
    got = sum(1 for a in new if (ws / "harness" / a / "meta.json").is_file())
    cut = f" (cut at {b} s to end inside this press)" if rc == 124 and b < NEW_S else ""
    return (f"prepared {got} of {len(new)} catalog function(s) with no harness (the translate stage's scope predates "
            f"them{'' if rc == 0 else f'; prepare_list exit {rc}{cut}, the rest at the next boot'})")
