"""Game Monitor: "Put results in the bucket" for a machine he added with a disc bucket (off by default). Each Raw C press there runs
under tools/AutoOnboard/onboard_s3results.py, which after the game's last pass copies its small results from the server to
s3://<bucket>/results/<batch>/<game>/ (the server's own role; this laptop makes no AWS call). The queue's own Bring back still runs
after it, so nothing depends on the upload: when the server may only read the bucket (its role today) the upload says AccessDenied,
the game's line says so in one sentence, and the results come back to this laptop exactly as before.

The permission the server's role would need (the coordinator asks the user; nothing here grants it): PERMISSION below.

Nearest existing: gm_bucket.py (the same bucket and role, read only: the disc comes down) - this is the way up, and only for results.
"""
import re
import time

import gm_hosts

PERMISSION = ('{"Effect": "Allow", "Action": ["s3:PutObject", "s3:AbortMultipartUpload"], '
              '"Resource": "arn:aws:s3:::<disc bucket>/results/*"}')


def _part(s):
    return re.sub(r"[^A-Za-z0-9._ -]", "_", str(s)).strip(" .") or "game"


def batch_id(machine):
    """The queue's batch name: the day its queue was first started (gm_srvqueue sets it), else today."""
    q = __import__("gm_srvqueue").load(machine)
    return q.get("batch") or time.strftime("%Y-%m-%d")


def dest(machine, g, any_bucket=False):
    """{url, region, tests} when this machine puts results in its bucket, else None. any_bucket: any machine with a disc bucket
    (gm_srvhome.py: the server's own copy while a game runs), whether or not "Put results in the bucket" is ticked."""
    m = gm_hosts.get(machine) or {}
    if m.get("builtin") or not m.get("disc_bucket") or not (m.get("results_to_bucket") or any_bucket):
        return None
    from pathlib import Path
    url = "s3://%s/results/%s/%s" % (m["disc_bucket"], _part(batch_id(machine)), _part(Path(g["dir"]).name))
    return {"url": url, "region": m.get("aws_region") or "", "tests": bool(m.get("results_tests"))}


def read_back(rec, verdicts_script):
    """After a press with the upload on: its outcome (s3results.json there), kept on the game's queue line. One plain sentence, or ''."""
    import gm_remote
    d = gm_remote.ssh(rec["remote"]["host"], verdicts_script, {"dir": __import__("gm_hosts").R.rjoin(rec["fetch"]["rproj"], ".work", "gm-runs"), "names": ["s3results"]}, 60)
    r = (d.get("verdicts") or {}).get("s3results") if "_fail" not in d else None
    if not r or r.get("status") == "skipped":
        return ""
    try:
        __import__("gm_srvqueue").note_s3(rec["machine"], rec["gid"], r.get("status"), r.get("say", ""), r.get("dest", ""))
    except (OSError, ValueError):
        pass
    return r.get("say", "")


def settings(name, at_once=None, results=None, tests=None):
    """His Save under the queue: Games at the same time (1-16), Put results in the bucket, and with it the prepared tests. The plain line."""
    if not gm_hosts.is_added(name):
        raise ValueError("Only a machine you added has these settings.")
    kv = {}
    if at_once is not None and not str(at_once).strip():  # an empty box: none typed, the machine decides (gm_hosts.at_once)
        kv["games_at_once"] = None
    elif at_once is not None:
        try:
            n = int(str(at_once).strip())
        except ValueError:
            raise ValueError("Games at the same time is a whole number from 1 to %d." % gm_hosts.AT_ONCE_MAX) from None
        if not 1 <= n <= gm_hosts.AT_ONCE_MAX:
            raise ValueError("Games at the same time is a whole number from 1 to %d." % gm_hosts.AT_ONCE_MAX)
        kv["games_at_once"] = n
    if results is not None:
        if results and not (gm_hosts.get(name) or {}).get("disc_bucket"):
            raise ValueError("Set a disc bucket under Server settings first: the results go to the same bucket.")
        kv["results_to_bucket"] = bool(results) or None
    if tests is not None:
        kv["results_tests"] = bool(tests) or None
    gm_hosts.update(name, **kv)
    n = gm_hosts.at_once(name)
    m = gm_hosts.get(name) or {}
    return ("Saved. %s %s" % ("The machine decides how many games run at the same time." if not gm_hosts.typed_at_once(name) else "One game at a time." if n == 1 else
                              "At most %d games at the same time; the machine adds one more at a time while it has room." % n,
                              "Results also go to the bucket (if the server may write there)." if m.get("results_to_bucket") else "")).strip()
