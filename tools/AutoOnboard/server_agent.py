"""The Linux server's agent: the "server is being taken back" watcher and the idle shutdown of a rented Ubuntu server, with the same files
and the same behaviour as the Windows scripts spot_watch.ps1 and idle_stop.ps1. machine_setup.sh copies it to <root>/.work/server-agent and
runs it under systemd as the server's own user (never root: the kit's workers write their acks into the same folder):
  dp-spot-watch.service      server_agent.py watch --root R --games G     (at start-up; turned on by the set-up on a Spot server)
  dp-idle-stop.timer         server_agent.py idle --minutes N --root R    (every 5 minutes; opt-in, machine_setup.py --idle-stop N)

watch: every 5 s it asks the instance metadata service (IMDSv2: PUT /latest/api/token, then GET /latest/meta-data/spot/instance-action:
404 normally, {"action": "stop|terminate|hibernate", "time": ...} two minutes before AWS takes the server; and the earlier advisory
/latest/meta-data/events/recommendations/rebalance, which only writes state "warning" into the note). No metadata service: one log
line, a retry every 60 s. On a notice it (a) writes <root>/.work/spot-watch/note.json, (b) writes stop-request there (tools/spot_stop.py:
the workers finish what is in flight and end with exit 75), after 45 s also the wave drivers' STOP file, (c) when the runs have ended, or
at the grace time (90 s), ends a run still there by its recorded PID and its process tree (never by name), writes "saved" into the note
and exits. Test switches, never on by default: --notice-file PATH (the notice read from a file) and --notice-url BASE (a stand-in service).
idle: the machine is shut down (sudo shutdown -h +2) only when ALL hold for N minutes in a row: no kit job (python, java, clang, cc1, ld,
ninja, cmake naming the root or the games folder), no running jobreg job, no set-up job, no ssh session, up at least N minutes, and CPU
under 10 percent. --whatif prints the decision and never shuts down or saves state. Python 3 standard library only (the system python3).

Nearest existing: spot_watch.ps1 and idle_stop.ps1 (the Windows agents: PowerShell, scheduled tasks, WMI) - the same behaviour, rewritten
for /proc and systemd; GameMonitor/app/gm_plat.py reads /proc too, but it lives in the kit checkout, which a kit sync replaces.
"""
import argparse
import datetime
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

LOG_CAP = 1 << 20
NAMES = ("python", "python3", "python3.12", "java", "clang", "clang-19", "cc1", "ld", "ld.lld", "ninja", "cmake")


def now_iso():
    return datetime.datetime.now().astimezone().isoformat()


class Files:
    def __init__(self, root, sub, log):
        self.root = pathlib.Path(root).resolve()
        assert str(self.root).startswith("/") and self.root != pathlib.Path("/"), "refusing a root that is not a full folder: %s" % root
        self.dir = self.root / ".work" / sub
        self.log_f = self.dir / log

    def log(self, msg):
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            if self.log_f.stat().st_size > LOG_CAP:
                keep = self.log_f.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
                self.log_f.write_text("\n".join(keep) + "\n", encoding="utf-8")
        except OSError:
            pass
        with open(self.log_f, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))

    def save(self, name, obj):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / name)

    def load(self, name):
        try:
            return json.loads((self.dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


# ------------------------------------------------------------------------------------------------ processes (from /proc)
def procs():
    """{pid: (ppid, name, cmdline)} of every live process (a zombie is not listed)."""
    out = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            st = open("/proc/%s/stat" % d, "rb").read().decode("utf-8", "replace")
            cmd = open("/proc/%s/cmdline" % d, "rb").read().rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        name, rest = st[st.index("(") + 1:st.rindex(")")], st[st.rindex(")") + 2:].split()
        if rest[0] != "Z":
            out[int(d)] = (int(rest[1]), name, cmd)
    return out


def alive(pid):
    return int(pid) in procs()


def kill_tree(pid):
    """The process and every descendant, by PID (children first collected, then all killed)."""
    p, tree, todo = procs(), [], [int(pid)]
    while todo:
        x = todo.pop()
        if x in p and x not in tree:
            tree.append(x)
            todo += [c for c, v in p.items() if v[0] == x]
    for x in tree:
        try:
            os.kill(x, signal.SIGKILL)
        except OSError:
            pass
    return len(tree)


# ------------------------------------------------------------------------------------------------ watch
def http(method, url, headers):
    """(code, body); code 0 = no answer at all."""
    req = urllib.request.Request(url, method=method, headers=headers, data=b"" if method == "PUT" else None)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (OSError, ValueError):
        return 0, ""


def runs(games):
    """Game Monitor's runs on this machine: <games>/*/*/.work/gm-runs/<id>.state.json with no end, whose supervisor is alive."""
    out, p = [], procs()
    for f in pathlib.Path(games).glob("*/*/.work/gm-runs/*.state.json"):
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rid = f.name[:-len(".state.json")]
        if s.get("ended") or not s.get("runner"):
            continue
        cl = (p.get(int(s["runner"])) or (0, "", ""))[2]
        if "gm_runner" in cl and rid in cl:
            out.append({"id": rid, "pid": int(s["runner"]), "state": str(f)})
    return out


def takeback(F, a, notice):
    t0 = int(time.time())
    prev = F.load("note.json")
    if prev and prev.get("state") == "taken" and prev.get("action") == notice.get("action") and prev.get("aws_time") == notice.get("time"):
        F.log("notice already handled")
        return
    note = {"state": "taken", "action": str(notice.get("action")), "aws_time": str(notice.get("time")), "noticed_at": now_iso(), "noticed_epoch": t0,
            "machine": socket.gethostname(), "saved": None}
    F.save("note.json", note)
    F.log("NOTICE %s at %s: note written" % (notice.get("action"), notice.get("time")))
    (F.dir / "ack").mkdir(parents=True, exist_ok=True)
    rs = runs(a.games)
    F.save("stop-request", {"at": t0, "action": str(notice.get("action")), "reason": "AWS is taking this server back"})
    F.log("stop requested: %d run(s): %s" % (len(rs), ", ".join(r["id"] for r in rs)))
    test, wave = bool(a.notice_file or a.notice_url), False
    while True:
        left = [r for r in rs if alive(r["pid"])]
        el = time.time() - t0
        if not left or el >= a.grace:
            break
        if el >= 45 and not wave and not test:  # core/wave_ctl.py's STOP: LOCALAPPDATA off Windows is unset, so it sits under the waves' cwd (the kit)
            wave = True
            for d in [pathlib.Path(a.root) / ".work" / "gm" / "DecompPipeline" / "wave"]:
                if d.is_dir():
                    (d / "STOP").write_text("%d spot-watch %s\n" % (t0, os.urandom(8).hex()), encoding="utf-8")
            F.log("wave STOP file written")
        time.sleep(1)
    saved = []
    for r in rs:
        how = "stopped by itself"
        if alive(r["pid"]):
            kill_tree(r["pid"])
            how = "ended by its recorded process number after the grace time"
            F.log("run %s: ended by PID %d and its tree" % (r["id"], r["pid"]))
        try:
            st = json.loads(pathlib.Path(r["state"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = None
        saved.append({"run": r["id"], "how": how, "rc": (st or {}).get("rc"), "ended_cleanly": bool(st and st.get("ended"))})
    acks = []
    for f in (F.dir / "ack").glob("*.json"):
        try:
            k = json.loads(f.read_text(encoding="utf-8"))
            if k.get("at", 0) >= t0:
                acks.append(k)
        except (OSError, ValueError):
            pass
    note["saved"] = {"at": now_iso(), "seconds": int(time.time()) - t0, "running": saved, "workers": acks,
                     "judged": sum(int(k.get("judged") or 0) for k in acks), "not_started": sum(int(k.get("not_started") or 0) for k in acks)}
    F.save("note.json", note)
    F.log("saved: %d run(s), %d worker report(s); watcher done" % (len(rs), len(acks)))
    results_up(a, F, final=True)  # the small results to the bucket before AWS takes the server back


def watch(a):
    F = Files(a.root, "spot-watch", "spot-watch.log")
    F.dir.mkdir(parents=True, exist_ok=True)
    (F.dir / "watch.pid").write_text(str(os.getpid()), encoding="ascii")
    F.log("watching (%s), every 5 s" % ("test file " + a.notice_file if a.notice_file else "test url " + a.notice_url if a.notice_url else "instance metadata service"))
    base = (a.notice_url or "http://169.254.169.254").rstrip("/")
    token, token_at, idle = None, 0, False
    while True:
        notice, advice = None, None
        if a.notice_file:
            try:
                notice = json.loads(pathlib.Path(a.notice_file).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                notice = None
        else:
            if not token or time.time() - token_at > 3600:
                c, b = http("PUT", base + "/latest/api/token", {"X-aws-ec2-metadata-token-ttl-seconds": "21600"})
                if c == 200:
                    token, token_at = b, time.time()
                    if idle:
                        F.log("metadata service is back")
                        idle = False
                elif c == 0 or c >= 500:
                    if not idle:
                        F.log("no metadata service here: idling, retry every 60 s")
                        idle = True
                    time.sleep(60)
                    continue
                else:
                    token, token_at = "none", time.time()
            h = {"X-aws-ec2-metadata-token": token} if token and token != "none" else {}
            c, b = http("GET", base + "/latest/meta-data/spot/instance-action", h)
            if c == 200:
                try:
                    notice = json.loads(b)
                except ValueError:
                    notice = None
            elif c == 401:
                token = None
            elif c == 0:
                token = None
                time.sleep(60)
                continue
            if not notice:
                c, b = http("GET", base + "/latest/meta-data/events/recommendations/rebalance", h)
                if c == 200:
                    try:
                        advice = json.loads(b)
                    except ValueError:
                        advice = {}
        if isinstance(notice, dict) and notice.get("action"):
            takeback(F, a, notice)
            return 0
        if advice is not None and not F.load("note.json"):
            F.save("note.json", {"state": "warning", "action": "rebalance", "aws_time": str((advice or {}).get("noticeTime")), "noticed_at": now_iso(),
                                 "noticed_epoch": int(time.time()), "machine": socket.gethostname(), "saved": None})
            F.log("rebalance recommendation: noted, nothing stopped")
        time.sleep(5)


# ------------------------------------------------------------------------------------------------ idle
def cpu_percent(seconds=3):
    def read():
        v = [int(x) for x in open("/proc/stat").readline().split()[1:]]
        return sum(v), v[3] + v[4]
    t0, i0 = read()
    time.sleep(seconds)
    t1, i1 = read()
    return 0 if t1 == t0 else round(100 * (1 - (i1 - i0) / (t1 - t0)))


def busy_reasons(a):
    why, root, games = [], str(pathlib.Path(a.root).resolve()), str(pathlib.Path(a.games).resolve())
    p, me = procs(), os.getpid()
    jobs = [(pid, v[1]) for pid, v in p.items() if pid != me and v[1] in NAMES and (root in v[2] or games in v[2]) and "server_agent" not in v[2]]
    if jobs:
        why.append("kit job running (%d process: %s)" % (len(jobs), ",".join(n for _, n in jobs[:3])))
    reg, py = pathlib.Path(root) / ".work" / "gm" / "tools" / "jobreg.py", pathlib.Path(root) / "venv" / "bin" / "python"
    if reg.is_file() and py.is_file():
        try:
            o = subprocess.run([str(py), str(reg), "list"], capture_output=True, text=True, timeout=120, cwd=str(reg.parents[1])).stdout
            if " running" in o.lower():
                why.append("jobreg shows a running job")
        except (OSError, subprocess.TimeoutExpired):
            why.append("jobreg did not answer")
    pf = pathlib.Path(root) / ".work" / "setup" / "job.pid"
    if pf.is_file() and not (pf.parent / "done.json").is_file():
        try:
            if alive(int(pf.read_text().strip())):
                why.append("setup install job running")
        except ValueError:
            pass
    ssh = [pid for pid, v in p.items() if v[1].startswith("sshd") and ("@" in v[2] or "sshd-session" in v[1])]
    if ssh:
        why.append("ssh session connected (%d sshd processes)" % len(ssh))
    up = float(open("/proc/uptime").read().split()[0]) / 60
    if up < a.minutes:
        why.append("up only %d min (needs %d)" % (up, a.minutes))
    try:  # Game Monitor holds it on while results there are not brought back yet (gm_srvretry.hold_idle), until a time it set
        h = json.loads((pathlib.Path(games) / ".keep-on.json").read_text(encoding="utf-8"))
        if time.time() < float(h["until"]):
            why.append("kept on until %s: %s" % (time.strftime("%H:%M", time.localtime(float(h["until"]))), h.get("why", "")))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    c = cpu_percent()
    if c >= 10:
        why.append("CPU at %d percent (needs under 10)" % c)
    return why


def results_up(a, F, final=False):
    """Each game here with a <game>/.work/results-bucket.json (Game Monitor's gm_srvhome.py leaves it when the machine has a bucket):
    its small results (onboard_s3results.result_walk: the set Game Monitor copies home, packed by pack_set) go to <url>/results.zip with its upload(), the
    server's own role, when a file changed since the last upload, or once more with final (before a shutdown this agent does).
    The outcome is written back into that file; the laptop reads it with its next pull. No aws command line or no role: the status
    says so, and nothing else changes."""
    cfgs = list(pathlib.Path(a.games).glob("*/*/.work/results-bucket.json"))
    kit = pathlib.Path(a.root) / ".work" / "gm" / "tools" / "AutoOnboard" / "onboard_s3results.py"
    if not cfgs or not kit.is_file():
        return F.log("results to the bucket: no kit at %s" % kit) if cfgs else None
    import importlib.util
    spec = importlib.util.spec_from_file_location("onboard_s3results", kit)
    s3r = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(s3r)
    exe = s3r.aws_exe()
    for cf in cfgs:
        game = cf.parents[1]
        try:
            c = json.loads(cf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        files = s3r.result_walk(str(game), s3r.RESULT_PARTS, s3r.RESULT_MAX)
        newest = max((v[1] for v in files.values()), default=0)  # as gm_srvhome's list reads it: the same files, so safe() compares like with like
        if not c.get("url") or (newest <= int(c.get("newest_up") or 0) and not final):
            continue
        out = game / ".work" / "tmp" / "results-up.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        n, size = s3r.pack_set(game, out, files)
        rc, msg = s3r.upload(exe, out, c["url"].rstrip("/") + "/results.zip", c.get("region") or "") if exe else (1, "no aws command line on this server")
        out.unlink(missing_ok=True)
        c.update(status="ok" if rc == 0 else "denied" if "AccessDenied" in msg else "error", up_at=time.time(),
                 say="%d files (%.1f MB) in the bucket" % (n, size / 2**20) if rc == 0 else msg[-300:], **({"newest_up": newest} if rc == 0 else {}))
        cf.with_suffix(".tmp").write_text(json.dumps(c), encoding="utf-8")
        os.replace(cf.with_suffix(".tmp"), cf)
        F.log("results to the bucket, %s: %s %s" % (game.name, c["status"], c["say"][:200]))


def idle(a):
    F = Files(a.root, "idle-stop", "idle-stop.log")
    why, now = busy_reasons(a), time.time()
    st = F.load("state.json") or {}
    last = st.get("last_busy_epoch") or now
    if why:
        last, line = now, "busy: " + "; ".join(why)
    else:
        mins = int((now - last) / 60)
        line = ("IDLE for %d min (limit %d): shutting down" % (mins, a.minutes)) if mins >= a.minutes else "idle for %d of %d min, not yet" % (mins, a.minutes)
    if a.whatif:
        print("DECISION (dry run) " + line)
        if line.startswith("IDLE"):
            print("WOULD SHUT DOWN (dry run: nothing done)")
        return 0
    F.save("state.json", {"last_busy": datetime.datetime.fromtimestamp(last).astimezone().isoformat(), "last_busy_epoch": last})
    F.log(line)
    results_up(a, F, final=line.startswith("IDLE"))  # every timer tick; once more before its own shutdown
    if line.startswith("IDLE"):
        subprocess.run(["sudo", "-n", "/usr/sbin/shutdown", "-h", "+2", "Idle: no Game Monitor work for %d minutes" % a.minutes], timeout=60)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=("watch", "idle"))
    ap.add_argument("--root", default=os.path.expanduser("~/dp"))
    ap.add_argument("--games", default="")
    ap.add_argument("--notice-file", default="")
    ap.add_argument("--notice-url", default="")
    ap.add_argument("--grace", type=int, default=90)
    ap.add_argument("--minutes", type=int, default=20)
    ap.add_argument("--whatif", action="store_true")
    a = ap.parse_args()
    a.games = a.games or os.path.join(a.root, "games")
    return watch(a) if a.mode == "watch" else idle(a)


if __name__ == "__main__":
    sys.exit(main())
