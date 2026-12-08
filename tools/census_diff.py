"""The functions a re-census can have changed, for a selective re-stamp after `decomp.py catalog`.

A census change (new catalog fixup rules, or the same rules on a project they now read differently) moves every
harness's stamp: the catalog and every script are stamp inputs. Most functions are untouched, and their harnesses
come out byte for byte the same. This lists the ones that are not, so `tools/selective_restamp.py --change none --list
FILE` re-prepares those, proves a sample of the rest identical and gives the rest today's stamp, their verdicts kept.

Listed (a superset, the sample is the check of it):
  changed   an entry whose body ranges differ from the baseline's, or that the baseline did not have;
  callers   a function whose harness records a callee that is changed or gone (meta.json "callees"), or whose extent
            (meta.json "blocks": the body and its shared tails) overlaps a changed, new or gone body;
  resolved  a function holding a jump or call the census gave a target (state/entry_fixes.tsv), or a sled
            (state/branch_sleds.tsv).
Gone entries are printed, not listed: `decomp.py catalog` retires their artefacts (tools/retire.py).

usage: py -3.12 tools/census_diff.py --project WS --old BASELINE [--out FILE]
BASELINE holds the census before: function_bodies.txt (and, for selective_restamp, catalog.json, code_ranges.txt and
ghidra_scripts/). Prints the counts; --out writes one address a line.

Nearest existing: core/joined.py - finds only the parents whose body took a removed function (TcJumpIn joins), to
requeue their matched C; it does not list callers, splits, new entries or newly resolved jumps.
"""
import argparse
import bisect
import collections
import json
import pathlib


def bodies(path):
    """{entry: sorted [(lo, hi)]} of a function_bodies.txt ("entry lo hi" a line, hi exclusive)."""
    out = collections.defaultdict(list)
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) == 3:
            out[p[0]].append((int(p[1], 16), int(p[2], 16)))
    return {e: sorted(r) for e, r in out.items()}


class Ranges:
    """Address ranges with an overlap query."""

    def __init__(self, ranges):
        self.r = sorted(ranges)
        self.lo = [x[0] for x in self.r]
        self.reach, top = [], 0
        for _, hi in self.r:
            top = max(top, hi)
            self.reach.append(top)

    def overlaps(self, lo, hi):
        i = bisect.bisect_left(self.lo, hi)  # ranges starting before hi
        return i > 0 and self.reach[i - 1] > lo


def owner_index(body):
    flat = sorted((lo, hi, e) for e, rs in body.items() for lo, hi in rs)
    los = [x[0] for x in flat]

    def owner(a):
        i = bisect.bisect_right(los, a) - 1
        return flat[i][2] if i >= 0 and flat[i][0] <= a < flat[i][1] else None
    return owner


def resolved(state, owner):
    """Functions the census gave a jump or call target, or a sled (the second column of entry_fixes.tsv is the
    instruction or the new entry; of branch_sleds.tsv, the first is the function)."""
    out = set()
    for name, col in (("entry_fixes.tsv", 1), ("branch_sleds.tsv", 0)):
        f = state / name
        for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
            p = line.split("\t")
            if line.startswith("#") or len(p) <= col:
                continue
            o = owner(int(p[col], 16))
            if o:
                out.add(o)
    return out


def diff(ws, old):
    ws, old = pathlib.Path(ws), pathlib.Path(old)
    before, after = bodies(old / "function_bodies.txt"), bodies(ws / "state" / "function_bodies.txt")
    new = set(after) - set(before)
    gone = set(before) - set(after)
    changed = {e for e in after if e in before and after[e] != before[e]} | new
    touched = Ranges([r for e in changed | gone for r in before.get(e, []) + after.get(e, [])])
    moved = changed | gone
    callers = set()
    for e in after:
        m = ws / "harness" / e / "meta.json"
        if e in changed or not m.exists():
            continue
        meta = json.loads(m.read_text(encoding="utf-8"))
        if any(c.get("addr") in moved for c in meta.get("callees") or []) or any(
                touched.overlaps(int(lo, 16), int(hi, 16) + 1) for lo, hi in meta.get("blocks") or []):
            callers.add(e)
    res = resolved(ws / "state", owner_index(after)) - changed - callers
    return {"new": new, "gone": gone, "changed": changed - new, "callers": callers, "resolved": res}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--old", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    d = diff(a.project, a.old)
    listed = sorted(d["new"] | d["changed"] | d["callers"] | d["resolved"])
    print("census diff: " + ", ".join(f"{k} {len(v)}" for k, v in d.items()) + f"; listed {len(listed)}")
    if d["gone"]:
        print("gone: " + " ".join(sorted(d["gone"])))
    if a.out:
        pathlib.Path(a.out).write_text("".join(x + "\n" for x in listed), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
