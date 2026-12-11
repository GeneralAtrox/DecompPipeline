"""Game Monitor: the three scripts that run on a rented server for "fetch the disc from the bucket" (gm_bucket.py sends them, over ssh
stdin like gm_remote.py's START and STATUS). Strings only; nothing here runs on this laptop.

  LAUNCH  writes plan.json, fetch.py and aws_cli_setup.ps1 into <game folder>\\.work\\fetch and starts fetch.py detached (Windows: a WMI
          process that outlives the ssh session, no window; Linux: its own session, nice 10, the same as gm_plat.spawn_detached - the kit
          is not on the server yet, so it cannot be imported), so a dropped connection costs only time. One short ssh call.
  FETCH   (runs there, as fetch.py PLAN.json) the AWS command line when it is missing (aws_cli_setup.ps1), the folder listing, then the
          disc's files straight from the bucket (aws s3 cp, up to 4 commands at once, one per file) or, when only a .7z is there, that archive and 7-Zip
          (Linux: 7zz or 7z; aws on PATH, /snap/bin or /usr/local/bin; no install here - machine_setup.sh installs aws).
          Then the check against this laptop's copy: file count, total bytes and the SHA-256 of the small .cue/.gdi sheet. Every
          progress step is written to status.json, whose last state is done / not_in_bucket / mismatch / error.
  STATUS  one short ssh call: status.json, and whether fetch.py is still alive (a state that is not final with no process = died).
  LIST    one short ssh call at the server's check: the bucket's keys and sizes under his prefix (gm_bucket.listing), so this laptop
          needs no copy of a disc the bucket holds.

No shell is involved anywhere: every aws, 7z and powershell call is a list of arguments given to the program directly (CreateProcess), so a
name with spaces, commas, parentheses, & or ' reaches aws exactly as written. The server's own role gives the access; no key is sent.

Nearest existing: gm_remote.py START / STATUS (a detached job under gm_runner.py with a state file) - the runner and its kit checkout are
not there yet when the disc is fetched (the disc is fetched before the kit is synced), so this carries its own launch and status.
"""

LAUNCH = r'''
import base64, gzip, json, os, subprocess, sys, pathlib
P = json.loads(PARAMS)
d = pathlib.Path(P["dir"])
d.mkdir(parents=True, exist_ok=True)
for n in ("status.json", "status.json.tmp"):
    try:
        (d / n).unlink()
    except OSError:
        pass
for n, b in P["blobs"].items():
    (d / n).write_text(gzip.decompress(base64.b64decode(b)).decode("utf-8"), encoding="utf-8")
(d / "plan.json").write_text(json.dumps(P["plan"]), encoding="utf-8")
if os.name != "nt":  # Linux: its own session so it outlives the ssh call, below-normal priority, no terminal (gm_plat.spawn_detached's call)
    pr = subprocess.Popen([sys.executable, str(d / "fetch.py"), str(d / "plan.json")], cwd=str(d), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, start_new_session=True, preexec_fn=lambda: os.nice(10), close_fds=True)
    print("GM-REMOTE " + json.dumps({"pid": pr.pid}))
    sys.exit(0)
cl = subprocess.list2cmdline([sys.executable, str(d / "fetch.py"), str(d / "plan.json")])
ps = ("$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{PriorityClass=[uint32]32; ShowWindow=[uint16]0}; "
      "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$env:GM_CL; CurrentDirectory=$env:GM_CWD; ProcessStartupInformation=$si}; "
      "'' + $r.ReturnValue + ' ' + $r.ProcessId")
r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, errors="replace", timeout=120,
                   env=dict(os.environ, GM_CL=cl, GM_CWD=str(d)))
w = (r.stdout or "").split()
if len(w) != 2 or w[0] != "0":
    print("GM-REMOTE " + json.dumps({"error": "the fetch did not start: " + ((r.stderr or r.stdout) or "").strip()[-300:]}))
else:
    print("GM-REMOTE " + json.dumps({"pid": int(w[1])}))
'''

STATUS = r'''
import json, os, subprocess, time
P = json.loads(PARAMS)
FINAL = ("done", "not_in_bucket", "mismatch", "error")
last, until = P.get("last"), time.time() + float(P.get("wait") or 0)


def read():
    try:
        return json.load(open(os.path.join(P["dir"], "status.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def alive_of(st):
    if not (st and st.get("pid")):
        return None
    if os.name != "nt":  # Linux: signal 0 asks only whether the process exists (not ours to signal = still alive)
        try:
            os.kill(int(st["pid"]), 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False
    q = subprocess.run(["tasklist", "/FI", "PID eq %d" % st["pid"], "/NH"], capture_output=True, text=True, errors="replace", timeout=60)
    return str(st["pid"]) in (q.stdout or "")


while True:  # waits here (up to "wait" s) for something new, so this laptop polls with few ssh calls and no lag
    st = read()
    alive = alive_of(st)
    if st and (st.get("state") in FINAL or [st.get("state"), st.get("note")] != last or alive is False) or time.time() >= until:
        break
    time.sleep(0.7)
print("GM-REMOTE " + json.dumps({"st": st, "alive": alive, "now": time.time()}))
'''

LIST = r'''
import json, os, shutil, subprocess
P = json.loads(PARAMS)
PF = os.environ.get("ProgramFiles") or os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Program Files")
AWSX = [os.path.join(PF, "Amazon", "AWSCLIV2", "aws.exe")] if os.name == "nt" else ["/snap/bin/aws", "/usr/local/bin/aws"]
exe = shutil.which("aws") or next((p for p in AWSX if os.path.isfile(p)), None)
if not exe:
    print("GM-REMOTE " + json.dumps({"error": "the AWS command line is not on the server"}))
else:
    r = subprocess.run([exe] + P["argv"][1:], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        print("GM-REMOTE " + json.dumps({"objects": json.loads(r.stdout or "null") or []} if not r.returncode else {"error": (r.stderr or "").strip()[-300:]}))
    except ValueError:
        print("GM-REMOTE " + json.dumps({"error": "the listing could not be read: " + (r.stdout or "")[:200]}))
'''

FETCH = r'''
import hashlib, json, os, shutil, subprocess, sys, time
from concurrent import futures
NOWIN = 0x08000000 if os.name == "nt" else 0
plan = json.load(open(sys.argv[1], encoding="utf-8"))
W = os.path.dirname(os.path.abspath(sys.argv[1]))
SP = os.path.join(W, "status.json")
t0 = time.time()
st = {"pid": os.getpid(), "state": "starting", "t0": t0}


def put(**kv):
    st.update(kv, at=time.time())
    with open(SP + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(SP + ".tmp", SP)


PROCS = []  # the aws commands started here: a failure ends the fetch at once, the sibling downloads killed by PID with their trees


def finish(state, **kv):
    put(state=state, seconds=round(time.time() - t0, 1), **kv)
    for p in PROCS:
        if p.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=30)
                else:
                    os.killpg(p.pid, 9)
            except (OSError, subprocess.TimeoutExpired):
                pass
    sys.stdout.flush()
    os._exit(0)  # not sys.exit: inside the download pool's with, that waited for every sibling download (up to 3000 s; review round 2, A4)


def tool(name, extra):
    return shutil.which(name) or next((p for p in extra if os.path.isfile(p)), None)


PF = os.environ.get("ProgramFiles") or os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Program Files")
AWS = lambda: tool("aws", [os.path.join(PF, "Amazon", "AWSCLIV2", "aws.exe")] if os.name == "nt" else ["/snap/bin/aws", "/usr/local/bin/aws"])
exe = AWS()
if not exe and os.name != "nt":  # no PowerShell install here: the server's set-up (machine_setup.sh) puts aws there
    finish("error", error="the AWS command line is not on the server (looked on PATH, /snap/bin and /usr/local/bin): run Set it up on the Machines page")
if not exe:
    put(state="installing", note="installing the AWS command line (about a minute)")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", os.path.join(W, "aws_cli_setup.ps1"), "-Mode", "install"],
                       capture_output=True, text=True, errors="replace", timeout=900, creationflags=NOWIN)
    exe = AWS()
    if not exe:
        finish("error", error="the AWS command line is not on the server and could not be installed: " + (r.stdout + r.stderr).strip()[-300:])


def aws(argv, secs):
    p = subprocess.Popen([exe] + argv[1:], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN,
                         env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"), start_new_session=os.name != "nt")
    PROCS.append(p)
    try:
        o, e = p.communicate(timeout=secs)
    except subprocess.TimeoutExpired:
        p.kill()
        o, e = p.communicate()
        return 124, o, ("no answer within %d s. " % secs + (e or "")).strip()
    return p.returncode, o, (e or "").strip()


dest = plan["dest"]
os.makedirs(dest, exist_ok=True)
put(state="checking", note="looking in the bucket")
rc, out, err = aws(plan["ls"], 120)
if rc:
    finish("error", error=err[-400:] or "aws exit %d" % rc)
try:
    have = {k: s for k, s in (json.loads(out) or [])}
except ValueError:
    finish("error", error="the bucket's listing could not be read: " + out[:200])
exp = plan["expect"]
src = None


def seven(arc, xdir, asize):
    """7-Zip unpacks arc into xdir (room checked first); a finish() on any fault."""
    z = tool("7z", [os.path.join(PF, "7-Zip", "7z.exe")]) if os.name == "nt" else (shutil.which("7zz") or shutil.which("7z"))
    if not z:
        finish("error", error="7-Zip is not on the server: run Set it up on the Machines page")
    if shutil.disk_usage(W).free < 2.2 * asize:
        finish("error", error="not enough room on the server to unpack it (needs about %.1f GB free)" % (2.2 * asize / 2**30))
    put(state="unpacking", note="unpacking the .7z")
    shutil.rmtree(xdir, ignore_errors=True)
    r = subprocess.run([z, "x", "-y", "-o" + xdir, arc], capture_output=True, text=True, errors="replace", timeout=3000, creationflags=NOWIN)
    if r.returncode:
        finish("error", error="7-Zip could not unpack it: " + (r.stdout + r.stderr).strip()[-300:])


if plan.get("unpack"):  # this laptop's disc is itself a .7z: fetched, checked by size and SHA-256, unpacked here (never on the laptop)
    e, arc, xdir = exp[0], os.path.join(W, "arc.7z"), os.path.join(W, "x")
    if have.get(plan["folder_key"] + e["name"]) != e["size"]:
        finish("not_in_bucket", found=len(have))
    put(state="downloading", note="the .7z archive", total=e["size"])
    rc, _, err = aws(plan["cp"][0]["argv"], 3000)
    if rc:
        finish("error", error="downloading the archive: " + err[-300:])
    put(state="verifying", note="checking the archive against this laptop's copy")
    h = hashlib.sha256()
    with open(arc, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    if os.path.getsize(arc) != e["size"] or (plan["archive_sha256"] and h.hexdigest() != plan["archive_sha256"]):  # None: no copy on the laptop, size only
        os.remove(arc)
        finish("mismatch", bad=["%s: size or SHA-256 differs from this laptop's archive" % e["name"]])
    seven(arc, xdir, e["size"])
    want = tuple(plan.get("sheets") or (".gdi", ".cue"))
    sheets = sorted((os.path.join(r, n) for r, _, ns in os.walk(xdir) for n in ns if n.lower().endswith(want)),
                    key=lambda p: (not p.lower().endswith(".gdi"), p.count(os.sep), p.lower()))
    if not sheets and plan.get("stfs"):  # an Xbox 360 Arcade package has no suffix: its first bytes are LIVE, PIRS or CON
        for r, _, ns in os.walk(xdir):
            for n in sorted(ns):
                with open(os.path.join(r, n), "rb") as fh:
                    if fh.read(4) in (b"LIVE", b"PIRS", b"CON "):
                        sheets.append(os.path.join(r, n))
    if not sheets:
        finish("error", error="the archive holds no disc sheet or image (%s)" % ", ".join(want))
    src_dir, files, total = os.path.dirname(sheets[0]), 0, 0
    for n in os.listdir(src_dir):
        p = os.path.join(src_dir, n)
        if os.path.isfile(p):
            total += os.path.getsize(p)
            os.replace(p, os.path.join(dest, n))
            files += 1
    shutil.rmtree(xdir, ignore_errors=True)
    os.remove(arc)
    finish("done", source="archive", files=files, bytes=total, archive_sha256=h.hexdigest(), disc=os.path.join(dest, os.path.basename(sheets[0])))
if all(have.get(plan["folder_key"] + e["name"]) == e["size"] for e in exp):
    src = "files"
    cp, total_b = plan["cp"], sum(x["size"] for x in plan["cp"])
    todo = [c for c in cp if not (os.path.isfile(os.path.join(dest, c["name"])) and os.path.getsize(os.path.join(dest, c["name"])) == c["size"])]
    done, nd = total_b - sum(c["size"] for c in todo), len(cp) - len(todo)
    put(state="downloading", note="file %d of %d" % (min(nd + 1, len(cp)), len(cp)), done=done, total=total_b)
    if todo:  # several files at once (a multi-track .gdi is many files); the first failure ends the fetch
        with futures.ThreadPoolExecutor(min(4, len(todo))) as ex:
            fs = [ex.submit(lambda c=c: (c,) + aws(c["argv"], 3000)[::2]) for c in todo]
            for f in futures.as_completed(fs):
                c, rc, err = f.result()
                if rc:
                    for x in fs:
                        x.cancel()
                    finish("error", error="downloading %s: %s" % (c["name"], err[-300:]))
                done, nd = done + c["size"], nd + 1
                put(state="downloading", note="file %d of %d" % (min(nd + 1, len(cp)), len(cp)), done=done, total=total_b)
else:
    for a in plan["archives"]:
        rc, o, err = aws(a["head"], 120)
        if rc == 0:
            src, asize = "archive", int(o.strip() or 0)
            break
        if "404" not in err and "Not Found" not in err:
            finish("error", error=err[-400:])
    if src is None:
        finish("not_in_bucket", found=len(have))
    arc, xdir = os.path.join(W, "arc.7z"), os.path.join(W, "x")
    if shutil.disk_usage(W).free < 2.2 * asize:
        finish("error", error="not enough room on the server to unpack it (needs about %.1f GB free)" % (2.2 * asize / 2**30))
    put(state="downloading", note="the .7z archive", total=asize)
    rc, _, err = aws(a["cp"], 3000)
    if rc:
        finish("error", error="downloading the archive: " + err[-300:])
    seven(arc, xdir, asize)
    found = {}
    for root, _, names in os.walk(xdir):
        for n in names:
            found.setdefault(n, os.path.join(root, n))
    for e in exp:
        if e["name"] in found:
            os.replace(found[e["name"]], os.path.join(dest, e["name"]))
    shutil.rmtree(xdir, ignore_errors=True)
    os.remove(arc)
put(state="verifying", note="checking it against this laptop's copy")
bad, total = [], 0
for e in exp:
    p = os.path.join(dest, e["name"])
    sz = os.path.getsize(p) if os.path.isfile(p) else None
    total += sz or 0
    if sz != e["size"]:
        bad.append("%s: %s bytes there, %d expected" % (e["name"], sz, e["size"]))
sha = None
if plan.get("sheet") and not bad:
    h = hashlib.sha256()
    with open(os.path.join(dest, plan["sheet"]), "rb") as f:
        h.update(f.read())
    sha = h.hexdigest()
    if plan["sheet_sha256"] and sha != plan["sheet_sha256"]:  # None: no copy on the laptop, the bucket's sizes only
        bad.append("%s: SHA-256 differs" % plan["sheet"])
if bad:
    finish("mismatch", bad=bad[:5])
finish("done", source=src, files=len(exp), bytes=total, sheet_sha256=sha)
'''
