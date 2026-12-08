"""Game Monitor: a game's small results copied home while it runs on a machine he added, not only at its end. The user, 2026-12-05:
"The results should be written to alienware periodically or continuously or saved to the bucket". On 2026-12-05 a failed bring back
left Dynamite Cop's results on the server and the queue stopped it anyway.

The small set is exactly what a results-only Bring back carries (onboard_space.RESULT_PARTS walked with its _result filter and RESULT_MAX:
what the reports and the repair read; never the workspace), so the bring takes this copy as its start (onboard_bring.seed) and carries only
what changed since the last pull: the results come home once.
tick() (gm_auto.loop) pulls it for each game of a machine's queue that is in flight there, or whose results were left there: every
PULL_S, and at once when the game's step or its Raw C pass changed (a pass or the game ended). One pull is one ssh call (the server
lists the set and zips only what changed since the last pull, deleting its own older zips), one scp of that zip, then here: SHA-256
checked, each file put in place with os.replace (a reader never sees half a file), the manifest last; its .incoming folder stays until the
manifest is written, so a bring's seed sees a pull in progress. One pull per game at a time.
The copy is <game>/.work/results-home/<machine>/, beside the game's own files, so the bring back's plan sees no clash; it is removed
once a bring back brought the results themselves.

A machine with a bucket (its disc bucket, gm_bucket.settings): the same call leaves <game>/.work/results-bucket.json there, and the
server's own agent (server_agent.py results_up) uploads the set as results.zip on its idle timer, and once more before a shutdown it
does itself (idle, or AWS taking it back), with the server's own role. The status it records comes home with the next pull. When the
app starts, a game not yet safe here is fetched from the bucket once (from_bucket). No bucket: the queue's page says the results are
only safe while this app is open.

safe(name, item): its results are here (a pull that ended after the game ended), or in the bucket (an upload of everything up to the
newest file the server listed). gm_srvretry's stop guard holds a machine while a finished game is not safe.

Nearest existing: gm_space.bring / onboard_bring.py (the whole move, journaled, with the clear) - it runs once, at the end, and moves
the parts into the game's folder; gm_srvresults.py / onboard_s3results.py (the set to the bucket after the last pass) - one upload at
the end, from inside the press. This keeps a copy current all along, here and in the bucket.
"""
import hashlib
import inspect
import json
import os
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import gm_hosts

PULL_S, SSH_S, SCP_S = 300, 300, 900
RUNNING, _LOCK, _FETCHED = set(), threading.Lock(), set()  # (machine, gid, what) going; bucket fetches done this start of the app
MARK = "GM-REMOTE "
LIST = r'''
import glob, hashlib, json, os, time, zipfile
P = json.loads(PARAMS)
root = P["dir"]
tmp = os.path.join(root, ".work", "tmp")
os.makedirs(tmp, exist_ok=True)
for old in glob.glob(os.path.join(tmp, "gm-home-*.zip")):
    os.remove(old)
now = result_walk(root, P["parts"], P["cap"])
changed = sorted(r for r in now if P["have"].get(r) != now[r])
out = {"files": len(now), "now": now, "changed": len(changed), "newest": max([v[1] for v in now.values()] or [0]), "zip": "", "sha256": ""}
if changed:
    z = os.path.join(tmp, "gm-home-%d.zip" % time.time_ns())
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as w:
        for r in changed:
            w.write(os.path.join(root, r), r)
    h = hashlib.sha256()
    with open(z, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    out.update(zip=z.replace(os.sep, "/"), sha256=h.hexdigest(), bytes=os.path.getsize(z))
bf = os.path.join(root, ".work", "results-bucket.json")
if P.get("bucket"):
    try:
        old = json.load(open(bf, encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    old.update(P["bucket"])
    with open(bf + ".tmp", "w", encoding="utf-8") as f:
        json.dump(old, f)
    os.replace(bf + ".tmp", bf)
    out["bucket"] = {k: old.get(k) for k in ("status", "say", "up_at", "newest_up")}
print("GM-REMOTE " + json.dumps(out))
'''


def _space():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "AutoOnboard"))
    import onboard_space
    return onboard_space


def _list_script():
    """LIST with the results-only bring's own filter and walk in front of it (onboard_space: RESULT_FILES, _result, _result_dir;
    onboard_s3results.result_walk, the same walk the server's bucket upload makes), sent as text."""
    sp = _space()
    import onboard_s3results
    nl = chr(10)
    return ("RESULT_FILES = %r" % (sp.RESULT_FILES,) + nl + inspect.getsource(sp._result) + nl + inspect.getsource(sp._result_dir) + nl
            + inspect.getsource(onboard_s3results.result_walk) + LIST)


def _state_p(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".home.json")


def state(name):
    try:
        return json.loads(_state_p(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _note(name, gid, **kv):
    with _LOCK:
        st = state(name)
        st[gid] = dict(st.get(gid) or {}, **kv)
        gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(_state_p(name)) + ".tmp")
        tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
        os.replace(tmp, _state_p(name))


def mirror(g, name):
    return Path(g["dir"]) / ".work" / "results-home" / gm_hosts.safe(name)


def _key(it):
    c = __import__("gm_chain").load(it["gid"]) or {}
    return "%s/%s" % (it["state"], c.get("presses", 0))


def bucket_of(name, g):
    """{url, region} where the server keeps its copy (gm_srvresults.dest's place, for any machine with a disc bucket), or None."""
    return __import__("gm_srvresults").dest(name, g, any_bucket=True)


def pull(name, it):
    """One pull of one game's small set. Returns the plain line; the outcome is kept in state(name)[gid]."""
    import gm_cloud
    import gm_onboard
    import gm_remote
    g = __import__("gm_routes").GAME(it["gid"])
    m = gm_hosts.get(name) or {}
    rdir, t0 = gm_onboard.remote_path(g, name), time.time()
    if not rdir or not m.get("host"):
        return "no folder of %s on %s yet" % (it["name"], name)
    home = mirror(g, name)
    man_p = home / "manifest.json"
    try:
        have = json.loads(man_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        have = {}
    sp = _space()
    b = bucket_of(name, g)
    d = gm_remote.ssh(m["host"], _list_script(), {"dir": rdir, "have": have, "parts": list(sp.RESULT_PARTS), "cap": sp.RESULT_MAX, "bucket": b}, SSH_S)
    if "_fail" in d:
        _note(name, it["gid"], ok=False, tried_at=t0, why=d["_fail"][-200:], key=_key(it))
        return "the server did not answer: %s" % d["_fail"][-200:]
    if d.get("zip"):
        inc = home / ".incoming"
        shutil.rmtree(inc, ignore_errors=True)
        inc.mkdir(parents=True)
        z = inc / "pull.zip"
        try:
            r = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", *gm_cloud.opts(m["host"]), "%s:%s" % (m["host"], d["zip"]), str(z)], capture_output=True, text=True,
                               timeout=SCP_S, creationflags=0x08000000 if os.name == "nt" else 0)
            got = r.returncode == 0 and z.is_file() and _sha256(z) == d["sha256"]
            why = "" if got else (r.stderr or "the copy differs from the server's").strip()[-200:]
        except (OSError, subprocess.TimeoutExpired) as e:
            got, why = False, str(e)[:200]
        if not got:
            shutil.rmtree(inc, ignore_errors=True)
            _note(name, it["gid"], ok=False, tried_at=t0, why=why, key=_key(it))
            return "the copy did not come home: %s" % why
        with zipfile.ZipFile(z) as zf:
            for rel in zf.namelist():
                dst = home / rel
                assert home.resolve() in dst.resolve().parents, "a zip member outside the copy: %s" % rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                part = dst.with_name(dst.name + ".gm-part")
                with zf.open(rel) as src, open(part, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.replace(part, dst)
    for rel in set(have) - set(d["now"]):
        (home / rel).unlink(missing_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    tmp = man_p.with_name("manifest.json.tmp")
    tmp.write_text(json.dumps(d["now"]), encoding="utf-8")
    os.replace(tmp, man_p)
    shutil.rmtree(home / ".incoming", ignore_errors=True)  # after the manifest: onboard_bring.seed reads a pull in progress from it
    _note(name, it["gid"], ok=True, pulled_at=t0, tried_at=t0, files=d["files"], changed=d["changed"], bytes=d.get("bytes", 0), newest=d["newest"],
          bucket=d.get("bucket"), key=_key(it), why="")
    return "%d of %d files changed, copied home" % (d["changed"], d["files"])


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def safe(name, it):
    """True when this game's latest results are here or in the bucket (see the module's docstring)."""
    s = state(name).get(it["gid"]) or {}
    end = it.get("t1") or it.get("left") or 0
    if s.get("ok") and s.get("pulled_at", 0) >= end:
        return True
    bk = s.get("bucket") or {}
    return bool(bk.get("status") == "ok" and s.get("newest") and (bk.get("newest_up") or 0) >= s["newest"] and s.get("tried_at", 0) >= end)


def from_bucket(name, it):
    """Once per start of the app, for a game not yet safe here: results.zip from the bucket into the copy (the app's own AWS sign-in)."""
    import gm_bucket
    import gm_cloud
    g = __import__("gm_routes").GAME(it["gid"])
    b = bucket_of(name, g)
    if not b or (name, it["gid"]) in _FETCHED:
        return ""
    _FETCHED.add((name, it["gid"]))
    inc = mirror(g, name) / ".incoming"
    shutil.rmtree(inc, ignore_errors=True)
    inc.mkdir(parents=True)
    r = gm_cloud.aws(gm_bucket._aws("s3", "cp", b["url"] + "/results.zip", str(inc / "results.zip"), "--only-show-errors", region=b.get("region") or ""))
    if r.get("ok") and (inc / "results.zip").is_file():
        with zipfile.ZipFile(inc / "results.zip") as zf:
            zf.extractall(inc / "x")
        put = []
        for f in (inc / "x").rglob("*"):
            if f.is_file():
                dst = mirror(g, name) / f.relative_to(inc / "x")
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(f, dst)
                put.append(f.relative_to(inc / "x").as_posix())
        man_p = mirror(g, name) / "manifest.json"  # the bucket's files are not the ones the manifest names: the next pull and a bring's seed
        try:  # take them as unknown
            man = json.loads(man_p.read_text(encoding="utf-8"))
            for rel in put:
                man.pop(rel, None)
            man_p.with_name("manifest.json.tmp").write_text(json.dumps(man), encoding="utf-8")
            os.replace(man_p.with_name("manifest.json.tmp"), man_p)
        except (OSError, ValueError):
            pass
        _note(name, it["gid"], from_bucket_at=time.time())
    shutil.rmtree(inc, ignore_errors=True)
    return "fetched from the bucket" if r.get("ok") else r.get("why", "")


def safety_line(name):
    m = gm_hosts.get(name) or {}
    if m.get("disc_bucket"):
        return "Results are copied to this laptop every %d minutes while the app is open, and the server keeps a copy in its bucket." % (PULL_S // 60)
    return ("Results are copied to this laptop every %d minutes, but only while this app is open: with the app closed they are only on the "
            "server. Set a disc bucket under Server settings to have the server keep a copy there too." % (PULL_S // 60))


def _go(name, it, f):
    k = (name, it["gid"], f.__name__)  # a pull and a bucket fetch of one game may overlap, never two of either
    with _LOCK:
        if k in RUNNING:
            return
        RUNNING.add(k)

    def run():
        try:
            f(name, it)
        except Exception as e:  # noqa: BLE001 - said; the next tick tries again
            print("Results home %s %s: %s" % (name, it["name"], e), flush=True)
            _note(name, it["gid"], ok=False, tried_at=time.time(), why=str(e)[:200], key=_key(it))
        finally:
            with _LOCK:
                RUNNING.discard(k)
    threading.Thread(target=run, daemon=True).start()


def _bringing(name, it):
    """True while a bring back of this game from that machine is going (the queue's, or his press under Games on this machine): no pull
    and no bucket fetch then. A pull's .incoming folder made onboard_bring.seed drop the whole copy and send everything again (external
    review round 2, A1)."""
    if it["state"] == "bring":
        return True
    j = __import__("gm_space").job(it["gid"], name)
    return bool(j and j["running"])


def tick(now=None):
    import gm_cloud
    import gm_srvqueue as S
    if os.environ.get("GM_READONLY") or gm_cloud.dry():
        return
    now = time.time() if now is None else now
    for m in gm_hosts.added():
        st = state(m["name"])
        for it in S.load(m["name"])["items"]:
            s = st.get(it["gid"]) or {}
            live = it["state"] in ("onboard", "rawc") and it.get("rid")  # not "bring": the bring takes this copy as its seed
            if it.get("left") and not safe(m["name"], it) and (m["name"], it["gid"]) not in _FETCHED and not _bringing(m["name"], it):
                _go(m["name"], it, from_bucket)
            if live or (it.get("left") and not safe(m["name"], it)):
                if (s.get("key") != _key(it) or now - s.get("tried_at", 0) >= PULL_S) and not _bringing(m["name"], it):
                    _go(m["name"], it, pull)
            elif it["state"] == "done" and not it.get("left") and s and not any(k[:2] == (m["name"], it["gid"]) for k in RUNNING):
                shutil.rmtree(mirror(__import__("gm_routes").GAME(it["gid"]), m["name"]), ignore_errors=True)  # brought back itself
