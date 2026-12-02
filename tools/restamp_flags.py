"""Restamp after a config switch whose scope says it changes no harness byte (a target.json "stamp_scopes" entry with
"flags" and no "finder": ghidra_ctx_cap, oracle_step_memo, oracle_tail_memo, oracle_small_memo, oracle_decode_memo): prepare a seeded
sample with the switch on, require every sample harness byte-equal to the kept one, then give the other harnesses
that were current with the switch off today's stamp without a prepare (4.9 h a game per switch on laptop2 otherwise).

usage: py -3.12 tools/restamp_flags.py --project DIR --scope NAME [--sample 20] [--seed 14] [--slots N] [--apply]
  --scope   the stamp scope (its flags must be on in the project's config: the switch is the change)
  --apply   prepare the sample and write stamps; without it, a dry run: the counts and the checks only
Refuses unless the scope is a flags scope with no finder, its flags are on, and every script it names hashes to the
scope's "after" hash. With --apply it saves the sample harnesses under state/flag_restamp/<scope>/before/, prepares
them (ghidra.prepare, the switch on), and compares vectors.txt, expected.txt and meta.json (stamp keys aside;
callee drift as tools/selective_restamp.compare); on the first sample harness that differs it restamps nothing.
Harnesses stale for another reason (not current with the switch off either) and callers whose callee records
differ are left to tools/reprepare_stale.py. The result: state/flag_restamp.json.
Exit 0 when the run finished clean, 1 otherwise.

Nearest existing: tools/selective_restamp.py - the same sample-then-refresh proof, but its baseline is an older
scripts folder (--old-scripts) and its candidates come from scans of one oracle change; a flag scope's baseline is
today's scripts with the switch off and its "can differ" set is empty, and that file is at 736 lines. Its compare,
sample_clean and refresh_split are reused here.
"""
import argparse
import datetime
import pathlib
import random
import shutil
import sys

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOL / "tools"), str(TOOL)]
from common import server_state, use_project  # noqa: E402
import selective_restamp as sr  # noqa: E402


def check_scope(cfg, name, scripts, file_hash):
    """The scope's entry, or exit with why it does not qualify."""
    sc = next((s for s in cfg.get("stamp_scopes") or [] if s.get("scope") == name), None)
    if sc is None:
        sys.exit(f"refused: no stamp scope {name!r}")
    if not sc.get("flags") or sc.get("finder"):
        sys.exit(f"refused: {name} is not a flags scope without a finder (flags {sc.get('flags')}, "
                 f"finder {sc.get('finder')})")
    if not all(cfg.get(f) for f in sc["flags"]):
        sys.exit(f"refused: the scope's flags {sc['flags']} are not all on in the project's config")
    for n, (_before, after) in (sc.get("scripts") or {}).items():
        if n not in scripts or file_hash(scripts[n]) != after:
            sys.exit(f"refused: {n} does not hash to the scope's after hash")
    return sc


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--scope", required=True)
    ap.add_argument("--sample", type=int, default=20)
    ap.add_argument("--seed", type=int, default=14)
    ap.add_argument("--slots", type=int)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    ws = use_project(a.project)
    if a.apply and server_state(ws, timeout=3) is not None:
        sys.exit("the project's server is running: stop it first (prepare needs the master Ghidra project)")
    from core import callee_drift, cascade, ghidra, oracle_fresh, oracle_stamp, paths
    cfg = paths.config()
    if a.slots:
        cfg["ghidra_parallel"] = a.slots
    sc = check_scope(cfg, a.scope, paths.target_scripts(), oracle_stamp.file_hash)
    new = oracle_fresh.Stamper(cfg, scan=True)
    old = oracle_fresh.Stamper(dict(cfg, **{f: False for f in sc["flags"]}), scan=True)
    current, refreshable, other = [], [], []
    for x in oracle_fresh.matched_functions():
        st = (paths.read_json(paths.HARNESS / x / "meta.json") or {}).get("oracle_stamp")
        (current if st == new.today(x) else refreshable if st == old.today(x) else other).append(x)
    new.hashes.verify()
    old.hashes.verify()
    sample = sorted(random.Random(a.seed).sample(refreshable, min(a.sample, len(refreshable))),
                    key=lambda x: int(x, 16))
    rest = [x for x in refreshable if x not in sample]
    print(f"{a.scope}: {len(current)} current, {len(refreshable)} current with the switch off (sample {len(sample)}, "
          f"seed {a.seed}; {len(rest)} to restamp), {len(other)} stale for other reasons" + ("" if a.apply else " [dry run]"),
          flush=True)
    if not a.apply or not sample:
        return 0 if sample or not refreshable else 1
    before = paths.STATE / "flag_restamp" / a.scope / "before"
    for x in sample:
        if not (before / x).exists():
            shutil.copytree(paths.HARNESS / x, before / x)
    workers = max(1, int(cfg.get("ghidra_parallel", 1)))

    def prepare(x):
        with ghidra.slot(cfg) as i:
            ghidra.prepare(cfg, x, slot_index=i)
    out = cascade.reprepare_all(sample, prepare, lambda x: None, workers=workers, log=lambda m: print(m, flush=True))
    sig_of = callee_drift.Signatures(paths.HARNESS)
    rec = {"scope": a.scope, "seed": a.seed, "sample": sample, "identical": 0, "drift_only": [], "differ": {},
           "errors": sorted(out["errors"]), "date": datetime.date.today().isoformat()}
    for x in sample:
        if (paths.read_json(paths.HARNESS / x / "meta.json") or {}).get("oracle_stamp") != new.today(x):
            rec["differ"][x] = "not prepared with the switch on"
            break
        c = sr.compare(before / x, paths.HARNESS / x, sig_of)
        if c == "same":
            rec["identical"] += 1
        elif c == "drift":
            rec["drift_only"].append(x)
        else:
            rec["differ"][x] = c
            break  # the first differing byte: restamp nothing
    clean = sr.sample_clean(rec) and not rec["errors"]
    fresh, stale = sr.refresh_split(rest, paths.HARNESS) if clean else ([], {})
    note = (f"flag restamp {a.scope}, sample {len(sample)}, {rec['identical']} identical"
            + (f", {len(rec['drift_only'])} callee drift only" if rec["drift_only"] else "") + f" ({rec['date']}, seed {a.seed})")
    for x in fresh:
        mp = paths.HARNESS / x / "meta.json"
        meta = paths.read_json(mp)
        meta["oracle_stamp"], meta["oracle_refresh"] = new.today(x), note
        paths.write_json(mp, meta)
    rec.update(clean=clean, refreshed=len(fresh), left_stale=sorted(stale))
    paths.write_json(paths.STATE / "flag_restamp.json", rec)
    print(f"sample: {rec['identical']} identical, {len(rec['drift_only'])} callee drift only, differ {rec['differ'] or 0}, "
          f"{len(rec['errors'])} error(s); restamped {len(fresh)}, {len(stale)} callers left stale", flush=True)
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
