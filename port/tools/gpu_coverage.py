"""Measure observed pipeline states against passing independent GPU replays.

Nearest existing: gpu_oracle.py - compares a single replay without aggregating coverage across captures.

Usage: gpu_coverage.py FRAME.jsonl [FRAME.jsonl ...] --oracle RESULT.json [RESULT.json ...] [--out gpu_ledger.json]
State tuples contain program hash, primitive, blend fields, depth fields, alpha
test fields, cull mode and (slot, format) pairs ordered by texture slot.
Blend, depth and alpha test fields follow their order in gpu_schema.DRAW.
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import gpu_schema as schema


def pipeline_states(rows):
    """Extract unique state tuples from validated draw records in stable order."""
    states = set()
    for row in rows:
        if row["k"] != "draw":
            continue
        blend, depth, alpha_test = (tuple(row[key][field] for field in schema.DRAW[key])
                                   for key in ("blend", "depth", "alpha_test"))
        textures = tuple(sorted((tex["slot"], tex["fmt"]) for tex in row["textures"]))
        states.add((row["prog_hash"], row["prim"], blend, depth, alpha_test, row["cull"], textures))
    return sorted(states, key=json.dumps)


def _tuple_tree(value):
    return tuple(map(_tuple_tree, value)) if isinstance(value, list) else value


def coverage(captures, reports):
    observed, proved = set(), set()
    skips = Counter()
    for path in dict.fromkeys(Path(path).resolve() for path in captures):
        rows = schema.load_frame(path)
        observed.update(pipeline_states(rows))
        skips.update(r["reason"] for r in rows if r["k"] == "skip")
    for path in reports:
        report = schema.json_file(path)
        schema.require(isinstance(report, dict), f"{path}: expected a GPU oracle result object")
        if (report.get("verification_kind") == "independent_oracle"
                and report.get("result") == "PASS" and report.get("pass") is True):
            proved.update(map(_tuple_tree, report.get("pipeline_states", ())))
    total = len(observed)
    verified = len(observed & proved)
    return {"total_states": total, "verified_states": verified,
            "coverage_pct": 100 * verified / total if total else 0.0,
            "skipped_draws": sum(skips.values()), "skip_reasons": dict(sorted(skips.items())),
            "unverified_states": sorted(observed - proved, key=json.dumps)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("captures", type=Path, nargs="+", help="captured frame.jsonl files")
    parser.add_argument("--oracle", type=Path, nargs="+", default=[], help="GPU oracle result JSON files")
    parser.add_argument("--out", type=Path, default=Path("gpu_ledger.json"), help="output ledger path")
    args = parser.parse_args(argv)
    try:
        ledger = coverage(args.captures, args.oracle)
        args.out.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        parser.exit(2, f"gpu_coverage: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
