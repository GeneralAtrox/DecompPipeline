"""xb_frame_audit.py: audits one Xbox 360 port run's graphics evidence: the build's shaders.json (shader_convert.c_table's report), the game's
run.log files and the frame captures' frame.jsonl (port/base/frame_capture, runtime/xb_gpu_fcap.h).

Must be zero (any hit fails):
  unconverted shaders      shaders.json rows with a refusal (`why`), the draws that would stop or skip on them
  bytecode failures        rows whose texts the build's compiler refused (`bytecode` false)
  made in play             shaders the game made that the table has no converted copy of, and shaders made at a draw after the first frame
  unexpected skipped draws draws recorded `"drawn": false` for a reason not in the allow-list's expected_skips (by default only the draws that
                           change nothing: no pixel shader with depth or z off)
  failed resolves          resolves recorded `"done": false` that are not the predicated later tiles of a tiled resolve
Reported, and failing only when a value is not in the allow-list (so a later card can burn each list down to empty):
  texture_formats          textures sampled that came from neither a decode nor a resolve (source "?"), by guest format
  sign_modes               textures whose fetch constant gives a channel sign mode 1 (signed) or 2 (biased): the 4 modes x y z w as digits
  exp_adjust               textures with a non-zero exponent adjust, by value
  guest_states             guest render-state words not zero (scissor.guest_states, index:value), by index
  state_only               a draw's state_only entries (states recorded but not applied by the host), when the capture has them
Also counted: memory-export shaders and the draws skipped on them (runtime/xb_gpu_draw.h).

The allow-list is JSON: {"expected_skips": [why substrings], "texture_formats": [...], "sign_modes": [...], "exp_adjust": [...],
"guest_states": [...], "state_only": [...]}; values are compared as strings.

  py -3.12 xb_frame_audit.py --shaders OUT/gen/shaders.json --log RUN/run.log --capture RUN/capture [--allow allow.json] [--json out.json]
exit 0 pass, 1 fail.

Nearest existing: full_auto_gate.py - checks only one log substring on Full Auto
"""
import argparse
import collections
import json
import pathlib
import re
import sys

EXPECTED_SKIPS = ("changes nothing",)
MADE_NO_COPY = re.compile(r"container ([0-9a-f]{8}) has no converted copy")
SKIP_NO_COPY = re.compile(r"d3d draw skipped \((\d+) so far\):[^\n]*no converted copy")
MADE_IN_PLAY = re.compile(r"^d3d host: shader ([0-9a-f]{8})[^\n]*, made in play", re.M)
MX_SKIP = re.compile(r"d3d draw skipped \((\d+) so far\): vertex shader ([0-9a-f]{8}) exports memory")
REPORTED = ("texture_formats", "sign_modes", "exp_adjust", "guest_states", "state_only")


def load_allow(path):
    if not path:
        return {}
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    return {k: [str(v) for v in vals] for k, vals in data.items() if isinstance(vals, list)}


def frames(paths):
    """Every frame.jsonl under the given files or folders, in order."""
    out = []
    for p in map(pathlib.Path, paths):
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out += sorted(p.rglob("frame.jsonl"))
    return out


def shader_rows(path, zero, counts):
    p = pathlib.Path(path) if path else None
    if not p or not p.is_file():
        zero["shaders.json missing"].append(str(path))
        return
    rows = json.loads(p.read_text(encoding="utf-8"))
    rows = rows.get("shaders", rows) if isinstance(rows, dict) else rows
    counts["shaders"] = len(rows)
    for r in rows:
        if r.get("why"):
            zero["unconverted shaders"].append("%s (%s)" % (r["addr"], r["why"]))
        if r.get("bytecode") is False:
            zero["bytecode failures"].append(r["addr"])
    counts["memory-export shaders"] = sum(1 for r in rows if r.get("memexport"))


def log_lines(paths, zero, counts):
    mx = collections.Counter()
    for path in paths:
        p = pathlib.Path(path)
        if not p.is_file():
            zero["run.log missing"].append(str(p))
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        made = sorted(set(MADE_NO_COPY.findall(text)))
        zero["made in play"] += ["%s (no converted copy, %s)" % (k, p.parent.name) for k in made]
        zero["made in play"] += ["%s (made at a draw in play, %s)" % (k, p.parent.name) for k in sorted(set(MADE_IN_PLAY.findall(text)))]
        skips = max((int(n) for n in SKIP_NO_COPY.findall(text)), default=0)
        if skips:
            zero["unexpected skipped draws"].append("%d skipped for a shader with no converted copy (%s)" % (skips, p.parent.name))
        for n, vs in MX_SKIP.findall(text):
            mx[vs] = max(mx[vs], int(n))
    counts["memory-export draws skipped"] = sum(mx.values())


def capture_rows(paths, allow, zero, seen, counts):
    expected = tuple(allow.get("expected_skips", EXPECTED_SKIPS))
    undrawn, resolves = collections.Counter(), collections.Counter()
    for f in frames(paths):
        for line in f.open(encoding="utf-8", errors="replace"):
            try:
                r = json.loads(line)
            except ValueError:
                zero["unreadable capture rows"].append(str(f))
                continue
            k = r.get("k")
            if k == "draw":
                counts["draws"] += 1
                if r.get("drawn") is False and not any(e in r.get("why", "") for e in expected):
                    undrawn[r.get("why", "")] += 1
                for t in r.get("textures", []) or []:
                    texture(t, seen)
                states = (r.get("scissor") or {}).get("guest_states", "")
                for item in states.split():
                    seen["guest_states"][item.split(":")[0]] += 1
                so = r.get("state_only")
                for item in (so.split() if isinstance(so, str) else so or []):
                    seen["state_only"][str(item).split(":")[0]] += 1
            elif k == "resolve":
                counts["resolves"] += 1
                if r.get("done") is False and not str(r.get("why", "")).startswith("predicated"):
                    resolves[r.get("why", "")] += 1
    zero["unexpected skipped draws"] += ["%d: %s" % (n, w) for w, n in undrawn.most_common()]
    zero["failed resolves"] += ["%d: %s" % (n, w) for w, n in resolves.most_common()]
    counts["captures"] = len(frames(paths))


def texture(t, seen):
    if t.get("source") not in ("decoded", "resolve") or t.get("handled") is False:
        seen["texture_formats"][str(t.get("guest_fmt", "?"))] += 1
    sign = t.get("sign")
    if sign is None and "fetch_w0" in t:   # fetch constant word 0: sign x y z w in bits 2..9, two bits each
        w0 = int(t["fetch_w0"], 16)
        sign = "".join(str((w0 >> (2 + 2 * i)) & 3) for i in range(4))
    if sign is not None and any(c in "12" for c in str(sign)):
        seen["sign_modes"][str(sign)] += 1
    if t.get("exp_adjust"):
        seen["exp_adjust"][str(t["exp_adjust"])] += 1


def audit(shaders=None, logs=(), captures=(), allow=None):
    """The audit as a dict: ok, failures (lines), zero (must-be-zero lists), reported (value: count), unallowed (value: count), counts."""
    allow = allow if isinstance(allow, dict) else load_allow(allow)
    zero, seen, counts = collections.defaultdict(list), {k: collections.Counter() for k in REPORTED}, collections.Counter()
    shader_rows(shaders, zero, counts)
    log_lines(logs, zero, counts)
    capture_rows(captures, allow, zero, seen, counts)
    if counts["memory-export draws skipped"]:
        zero["unexpected skipped draws"].append("%d skipped on memory-export vertex shaders" % counts["memory-export draws skipped"])
    unallowed = {k: {v: n for v, n in seen[k].items() if v not in allow.get(k, [])} for k in REPORTED}
    failures = ["%s: %d (%s)" % (k, len(v), "; ".join(v[:4])) for k, v in zero.items() if v]
    failures += ["%s not allow-listed: %s" % (k, ", ".join("%s x%d" % (v, n) for v, n in sorted(u.items())[:12])) for k, u in unallowed.items() if u]
    return {"ok": not failures, "failures": failures, "zero": {k: v for k, v in zero.items()},
            "reported": {k: dict(seen[k]) for k in REPORTED}, "unallowed": unallowed, "counts": dict(counts)}


def summary(result):
    """The few numbers a gate verdict carries."""
    zero = result["zero"]
    return {"failures": result["failures"][:8], "counts": result["counts"],
            **{k: len(zero.get(k, [])) for k in ("unconverted shaders", "bytecode failures", "made in play", "unexpected skipped draws", "failed resolves")},
            **{"reported " + k: sum(v.values()) for k, v in result["reported"].items()}}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--shaders", help="the build's gen/shaders.json")
    ap.add_argument("--log", action="append", default=[], help="a run.log (repeatable)")
    ap.add_argument("--capture", action="append", default=[], help="a capture folder or frame.jsonl (repeatable; folders searched)")
    ap.add_argument("--allow", help="the allow-list JSON")
    ap.add_argument("--json", help="write the whole result here")
    a = ap.parse_args()
    result = audit(a.shaders, a.log, a.capture, a.allow)
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
    c = result["counts"]
    print("frame audit %s: %d shaders, %d draws and %d resolves in %d captures" % (
        "PASS" if result["ok"] else "FAIL", c.get("shaders", 0), c.get("draws", 0), c.get("resolves", 0), c.get("captures", 0)))
    for k, v in result["reported"].items():
        if v:
            print("  reported %s: %s" % (k, ", ".join("%s x%d" % (x, n) for x, n in sorted(v.items())[:16])))
    for line in result["failures"]:
        print("  FAIL " + line)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
