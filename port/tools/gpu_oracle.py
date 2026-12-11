"""Run the GPU oracle's shader, normalized state and capture replay checks.

Nearest existing: xb_visual_gate.py - compares pictures without running a replay or debugging a failing draw.

Replay and bisect take a gpu_pack_v1 directory and a reference capture directory.
For incremental comparison, put reference snapshots in ref/prefixes/draw_M/ or
supply --ref-prefixes. Each snapshot has final.png and can include pass images
and frame.jsonl. M is the inclusive one-based count of draw attempts.
Failed replays write gpu_repair_pack inside the candidate directory by default.
Replay results include reference provenance and the pipeline states of passing
frames for gpu_coverage.py.
"""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np

import gpu_bisect
import gpu_compare as pictures
from gpu_coverage import pipeline_states
import gpu_schema as schema

UNIT_EXE = Path(__file__).with_name("gpu_unit_d3d11.exe")


def unit_image(path):
    if path.suffix.lower() == ".png":
        return pictures.load(path)
    data = path.read_bytes()
    schema.require(len(data) == 64 * 64 * 4, f"{path}: expected 64x64 raw RGBA8")
    return np.frombuffer(data, dtype=np.uint8).reshape(64, 64, 4)


def unit(args):
    cmd = [str(args.unit_exe)]
    for flag in ("hlsl", "vs", "ps", "state", "cb", "tex0", "out"):
        cmd += [f"--{flag}", str(getattr(args, flag))]
    subprocess.run(cmd, check=True, timeout=120)
    a, b = unit_image(args.ref), unit_image(args.out)
    result = pictures.compare(a, b, exact=True)
    if result["failures"] and a.shape == b.shape and args.heatmap:
        pictures.write_heatmap(args.heatmap, pictures.errors(a, b))
    return {"pass": not result["failures"], "metrics": result}


def state_result(ref, cand):
    invalid = schema.audit(cand)
    baseline = schema.audit(ref)
    mismatch = schema.diff(ref, cand)
    return {"pass": not (invalid or baseline or mismatch), "candidate_audit": invalid,
            "reference_audit": baseline, "first_difference": mismatch}


def captures(reference, candidate):
    return (schema.load_frame(p if p.is_file() else p / "frame.jsonl") for p in (reference, candidate))


def verification_kind(reference):
    for name in ("summary.json", "oracle_meta.json"):
        path = reference / name
        if not path.is_file():
            continue
        meta = schema.json_file(path)
        schema.require(isinstance(meta, dict), f"{path}: expected a reference metadata object")
        if (meta.get("verification_kind") == "self_replay_roundtrip"
                or any(meta.get(key) == "port_frame_capture_v1" for key in ("format", "source", "source_format"))):
            return "self_replay_roundtrip"
    return "independent_oracle"


def _candidate(args):
    if args.cand is not None:
        return args.cand
    args.out.mkdir(parents=True, exist_ok=True)
    directory = args.out
    if any(directory.iterdir()):
        directory = Path(tempfile.mkdtemp(prefix="replay-", dir=directory))
    gpu_bisect.run_replay(args.replay_exe, args.pack, directory)
    return directory


def replay(args):
    manifest = schema.load_pack(args.pack)
    reference = args.ref
    kind = verification_kind(reference)
    candidate = _candidate(args)
    ref, cand = captures(reference, candidate)
    state = state_result(ref, cand)
    images = list(pictures.compare_sequence(reference, candidate, ref, cand))
    passed = state["pass"] and all(not image["failures"] for image in images)
    result = {"pass": passed, "candidate": str(candidate), "state": state, "images": images,
              "verification_kind": kind}
    if passed:
        result["pipeline_states"] = pipeline_states(cand)
    problems = [*state["candidate_audit"]]
    if state["first_difference"]:
        problems.append(state["first_difference"])
    if problems or any(image["failures"] for image in images):
        order = list(dict.fromkeys(r["pass_id"] for r in (*ref, *cand)))
        first = min(problems, key=lambda p: (order.index(p["pass_id"]), p["record"]), default=None)
        issue, folder = gpu_bisect.localize(args, manifest, reference, candidate, ref, cand, first, images)
        result["first_failure"] = issue
        if folder:
            result["repair_pack"] = str(folder)
    return result


def parse(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="mode", required=True)
    micro = commands.add_parser("unit", help="run a WARP shader and compare exact RGBA8 pixels")
    micro.add_argument("--unit-exe", type=Path, default=UNIT_EXE)
    for flag in ("hlsl", "state", "cb", "tex0", "out", "ref"):
        micro.add_argument(f"--{flag}", type=Path, required=True)
    micro.add_argument("--vs", required=True)
    micro.add_argument("--ps", required=True)
    micro.add_argument("--heatmap", type=Path)
    state = commands.add_parser("state", help="audit and diff normalized frame.jsonl")
    state.add_argument("--ref", type=Path, required=True)
    state.add_argument("--cand", type=Path, required=True)
    for mode in ("replay", "bisect"):
        cmd = commands.add_parser(mode, help=f"{mode} a GPU pack against a reference capture")
        cmd.add_argument("--pack", type=Path, required=True)
        cmd.add_argument("--ref", type=Path, required=True, help="reference capture directory")
        cmd.add_argument("--replay-exe", type=Path, required=True)
        cmd.add_argument("--ref-prefixes", type=Path)
        cmd.add_argument("--repair-dir", type=Path)
        cmd.add_argument("--warp", action="store_true", help="WARP is always enabled for deterministic replay")
        if mode == "bisect":
            target = cmd.add_mutually_exclusive_group(required=True)
            target.add_argument("--cand", type=Path, help="existing candidate capture directory")
            target.add_argument("--out", type=Path, help="generate a candidate first")
        else:
            cmd.set_defaults(cand=None)
            cmd.add_argument("--out", "--cand", type=Path, required=True, help="candidate output directory")
    return p.parse_args(argv)


def main(argv=None):
    args = parse(argv)
    try:
        if args.mode == "unit":
            result = unit(args)
        elif args.mode == "state":
            result = state_result(*captures(args.ref, args.cand))
        else:
            result = replay(args)
    except (OSError, ValueError, RuntimeError, MemoryError, subprocess.SubprocessError) as exc:
        print(json.dumps({"result": "ERROR", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps({"result": "PASS" if result["pass"] else "FAIL", **result}, indent=2))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
