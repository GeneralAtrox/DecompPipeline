"""Results to the bucket, from the server (Game Monitor's "Put results in the bucket", off by default). Runs the given Raw C press as
its child; when that press leaves the game's conversion finished (the gaps verdict ok), packs the game's small results into one zip
and copies it to s3://<bucket>/results/<batch>/<game>/results.zip with the AWS command line and the server's own role (no key is
sent). With --tests the prepared tests (decomp/harness) go too, as tests.zip. The outcome is written to
<project>/.work/gm-runs/s3results.json: {"status": "ok" | "denied" | "error" | "skipped", "say": one plain sentence, "dest"}.
AccessDenied is its own status: the server's role may only read the bucket today, so the queue then brings the results back to the
laptop as before (gm_srvjob.after_run reads the file).

Small results = what tools/batch_summary.py and GAPS.md read: .work/onboard/*.json, GAPS.md, decomp/project.json, decomp/state/*.json
and *.tsv, decomp/harness/*/meta.json and the repair pack (.work/repair-pack, tools/repair_pack.py, at most 20 MB); any one file over CAP_MB is left out and named.

usage: py -3.12 onboard_s3results.py --project DIR --dest s3://BUCKET/results/BATCH/GAME [--region R] [--tests] -- <press argv...>
Exit code: the press's own. The upload never changes it.

Nearest existing: onboard_bring.py (the same results carried to the laptop over ssh, then the server's folder cleared) - it needs the
laptop on and answering; this sends them from the server, so the laptop is not needed at the end of a game.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from onboard_space import RESULT_MAX, RESULT_PARTS, _result, _result_dir  # noqa: E402,F401 - the results-only bring's own set

CAP_MB = 256
NOWIN = 0x08000000 if os.name == "nt" else 0
PATTERNS = (".work/onboard/*.json", "GAPS.md", "decomp/project.json", "decomp/state/*.json", "decomp/state/*.tsv", "decomp/harness/*/meta.json", ".work/repair-pack/**/*",
            "decomp-*/project.json", "decomp-*/state/*.json", "decomp-*/state/*.tsv", "decomp-*/harness/*/meta.json")


def aws_exe():
    pf = os.environ.get("ProgramFiles", "C:\\Program Files")
    extra = [os.path.join(pf, "Amazon", "AWSCLIV2", "aws.exe")] if os.name == "nt" else ["/snap/bin/aws", "/usr/local/bin/aws"]
    return shutil.which("aws") or next((p for p in extra if os.path.isfile(p)), None)


def pack(project, out, patterns, cap=CAP_MB << 20):
    """Zips the files matching patterns under project into out. Returns (files, bytes, left out)."""
    n, size, skipped = 0, 0, []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for pat in patterns:
            for f in sorted(project.glob(pat)):
                if not f.is_file():
                    continue
                s = f.stat().st_size
                if s > cap:
                    skipped.append(f.relative_to(project).as_posix())
                    continue
                z.write(f, f.relative_to(project).as_posix())
                n, size = n + 1, size + s
    return n, size, skipped


def result_walk(root, parts, cap):
    """{rel: [size, mtime_ns]}: the results-only bring's set (onboard_space RESULT_PARTS, _result, files up to cap), the files Game Monitor
    copies home (gm_srvhome sends this function as text) and the server's agent puts in the bucket (server_agent.results_up): one set, so
    gm_srvhome.safe compares like with like. Before, the bucket took PATTERNS (no logs, no .txt) and safe() said "not safe" after any log line."""
    now = {}
    tops = list(parts) + sorted(x for x in os.listdir(root) if x.startswith("decomp-") and os.path.isdir(os.path.join(root, x)))
    for top in tops:
        for dp, dirs, names in os.walk(os.path.join(root, top)):
            rel = os.path.relpath(dp, root).replace(os.sep, "/")
            dirs[:] = [x for x in dirs if _result_dir(rel + "/" + x)]
            for n in names:
                r = rel + "/" + n
                if _result(r) and not n.lower().endswith((".lock", ".lock~")):
                    s = os.stat(os.path.join(dp, n))
                    if s.st_size <= cap:
                        now[r] = [s.st_size, s.st_mtime_ns]
    return now


def pack_set(project, out, rels):
    """Zips the given files (result_walk's keys) under project into out. Returns (files, bytes)."""
    n, size = 0, 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for r in sorted(rels):
            f = Path(project) / r
            if f.is_file():
                z.write(f, r)
                n, size = n + 1, size + f.stat().st_size
    return n, size


def upload(exe, src, url, region):
    r = subprocess.run([exe, "s3", "cp", str(src), url, "--only-show-errors"] + (["--region", region] if region else []),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3000, creationflags=NOWIN)
    return r.returncode, (r.stderr or r.stdout or "").strip()


def plain(err):
    low = err.lower()
    if "accessdenied" in low or "access denied" in low or "403" in low:
        return "denied", "The server may only read the bucket, so the results come back to this laptop instead."
    if "unable to locate credentials" in low:
        return "denied", "The server has no AWS role attached, so the results come back to this laptop instead."
    return "error", "The results could not be put in the bucket (%s), so they come back to this laptop instead." % err[-160:]


def send(project, dest, region, tests):
    """Packs and uploads. Returns the record written to s3results.json."""
    work = project / ".work" / "gm-runs"
    work.mkdir(parents=True, exist_ok=True)
    exe = aws_exe()
    if not exe:
        return {"status": "error", "say": "The AWS command line is not on the server, so the results come back to this laptop instead."}
    zp = work / "results.zip"
    n, size, skipped = pack(project, zp, PATTERNS)
    rc, err = upload(exe, zp, dest.rstrip("/") + "/results.zip", region)
    zp.unlink(missing_ok=True)
    if rc:
        st, say = plain(err)
        return {"status": st, "say": say, "error": err[-400:]}
    rec = {"status": "ok", "files": n, "bytes": size, "left_out": skipped[:20],
           "say": "The results (%d files, %.1f MB) are in the bucket at %s/results.zip." % (n, size / 2**20, dest.rstrip("/"))}
    if tests:
        tp = work / "tests.zip"
        tn, tsize, _ = pack(project, tp, ("decomp/harness/**/*",), cap=1 << 40)
        rc, err = upload(exe, tp, dest.rstrip("/") + "/tests.zip", region)
        tp.unlink(missing_ok=True)
        rec["tests"] = "ok" if not rc else plain(err)[0]
        rec["say"] += " The prepared tests (%d files) are there too." % tn if not rc else " The prepared tests were not put there (%s)." % rec["tests"]
    return rec


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    assert "--" in argv, "give the press's command after --"
    k = argv.index("--")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--dest", required=True)
    ap.add_argument("--region", default="")
    ap.add_argument("--tests", action="store_true")
    a = ap.parse_args(argv[:k])
    assert a.dest.startswith("s3://") and "/results/" in a.dest, "the destination is s3://BUCKET/results/BATCH/GAME"
    rc = subprocess.run(argv[k + 1:]).returncode
    project = Path(a.project)
    out = project / ".work" / "gm-runs" / "s3results.json"
    try:
        gaps = json.loads((project / ".work" / "onboard" / "gaps.json").read_text(encoding="utf-8")).get("status")
    except (OSError, ValueError):
        gaps = None
    if gaps != "ok":
        rec = {"status": "skipped", "say": "The conversion is not finished yet: the results go to the bucket after its last pass."}
    else:
        try:
            rec = send(project, a.dest, a.region, a.tests)
        except (OSError, subprocess.SubprocessError, zipfile.BadZipFile) as e:
            rec = {"status": "error", "say": "The results could not be packed for the bucket (%s); they come back to this laptop instead." % e}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dict(rec, stage="s3results", dest=a.dest, at=time.strftime("%Y-%m-%d %H:%M:%S")), indent=1), encoding="utf-8")
    print("s3results: %s: %s" % (rec["status"], rec["say"]), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
