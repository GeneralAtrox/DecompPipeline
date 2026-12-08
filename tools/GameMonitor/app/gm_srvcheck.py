"""Game Monitor: the server batch's own look at a rented Linux server, one ssh call each (gm_srvbatchrun.py presses them). It replaces
the hand checks of the batch scripts (.work/linuxproof s4/s5: start5's key check, finish5's KEY, srvchk.sh, rows.sh, sampler3.sh):

  read    what the batch needs to know: an Xbox 360 key left in the kit's config files (counted, never printed), a shutdown already set
          on the server (/run/systemd/shutdown/scheduled) and whether it is the app's own, the server's idle-stop timer, cores, how busy
          they are now (/proc/stat over one second), memory and disk free, the kernel's out-of-memory count, and per game folder the
          functions translated so far. With held: the games' folders it still holds and their size (du, bounded).
  delkey  his press of Delete it: the key's entry taken out of those config files (each rewritten 0600); says only present/absent.
  arm     the batch's time limit: sudo -n shutdown -h +MINUTES (replaces any shutdown already set). The app's own cap, from the batch size.

GM_CLOUD_DRYRUN=1 (the app's dry run): the same script runs here with py -3.12 against a folder standing in for the server's home
(GM_SRVBATCH_SIM, else GM_DATA/srvbatch-sim): its shutdown, timer and out-of-memory facts are files there, so nothing reaches a server.

Nearest existing: gm_cloud.PROBE and gm_space (one ssh call for a server's free disk) and gm_hostjobs (machine_setup.py's check) - those
read the machine for any work; this reads what only a batch on a rented server needs, and is the only place that sets its shutdown.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import gm_hosts

SECONDS = 150
MARK = "GM-REMOTE "
SCRIPT = r'''
import glob, json, os, subprocess, time
P = json.loads(PARAMS)
H, SIM = P["home"] or os.path.expanduser("~"), P.get("sim")
CFGS = [os.path.join(H, "dp", "config.local.json"), os.path.join(H, "dp", ".work", "gm", "config.local.json")]
KEY = "xex_retail_key"
out = {"os": "linux", "at": time.time()}
def run(argv, t=30):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)
def sched():
    f = os.path.join(H, ".sim_shutdown") if SIM else "/run/systemd/shutdown/scheduled"
    try:
        for l in open(f):
            if l.startswith("USEC="):
                return int(l.split("=", 1)[1]) / 1e6
    except (OSError, ValueError):
        pass
    return None
def keys():
    n = 0
    for f in CFGS:
        try:
            n += KEY in json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return n
def other_keys():
    n, top = 0, os.path.join(H, "dp")
    games = os.path.realpath(P["games"]) if P.get("games") else None
    for dp, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if os.path.realpath(os.path.join(dp, d)) != games and d not in ("games", ".git", "node_modules")]
        for nm in names:
            p = os.path.join(dp, nm)
            if nm.endswith(".json") and p not in CFGS:
                try:
                    if os.path.getsize(p) < 4 << 20 and KEY in open(p, encoding="utf-8", errors="replace").read():
                        n += 1
                except OSError:
                    pass
    return n
def timer():
    if SIM:
        f = os.path.join(H, ".sim_timer")
        return open(f).read().strip() if os.path.isfile(f) else "inactive"
    return (run(["systemctl", "is-active", "dp-idle-stop.timer"])[1].strip().splitlines()[-1:] or ["unknown"])[0]
def oom():
    if SIM:
        f = os.path.join(H, ".sim_oom")
        return int(open(f).read().strip() or 0) if os.path.isfile(f) else 0
    try:  # the kernel's own count of out-of-memory kills since boot: one small file, not the whole kernel log
        for l in open("/proc/vmstat"):
            if l.startswith("oom_kill "):
                return int(l.split()[1])
    except (OSError, ValueError):
        pass
    rc, k = run(["journalctl", "-k", "-q", "--no-pager"], 60)
    return k.lower().count("out of memory") if rc == 0 else None
def busy():
    if SIM:
        return None
    def stat():
        v = [int(x) for x in open("/proc/stat").readline().split()[1:]]
        return sum(v), v[3] + v[4]
    try:
        a = stat(); time.sleep(1); b = stat()
        return round(100 * (1 - (b[1] - a[1]) / max(1, b[0] - a[0])))
    except OSError:
        return None
def mem():
    try:
        mi = dict(l.split(":", 1) for l in open("/proc/meminfo"))
        return round(int(mi["MemAvailable"].split()[0]) / 2**20, 1)
    except (OSError, KeyError, ValueError):
        return None
G = P.get("games") or os.path.join(H, "dp", "games")
def free():
    try:
        import shutil
        return round(shutil.disk_usage(G if os.path.isdir(G) else H).free / 2**30, 1)
    except OSError:
        return None
if P["what"] == "delkey":
    said = []
    for f in CFGS:
        if os.path.isfile(f):
            c = json.load(open(f, encoding="utf-8"))
            had = KEY in c
            c.pop(KEY, None)
            fd = os.open(f + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.write(fd, (json.dumps(c, indent=2) + chr(10)).encode())
            os.close(fd)
            os.replace(f + ".tmp", f)
            said.append(had)
    out.update(deleted=sum(said), files=len(said), key_files=keys(), key_other=other_keys())
elif P["what"] == "arm":
    if SIM:
        open(os.path.join(H, ".sim_shutdown"), "w").write("USEC=%d\n" % ((time.time() + 60 * P["minutes"]) * 1e6))
        rc, said = 0, ""
    else:
        rc, said = run(["sudo", "-n", "/usr/sbin/shutdown", "-h", "+%d" % P["minutes"], "Game Monitor: the batch's time limit"])
    out.update(rc=rc, said=said.strip()[-300:], shutdown=sched())
elif P["what"] == "prog":  # the 10-minute read (gm_srvbatchrun.read): only what no other read of the server gathers
    out.update(key_files=keys(), shutdown=sched(), idle_timer=timer(), oom=oom(), free_gb=free())
    if P.get("mem"):
        out["mem_avail_gb"] = mem()
else:
    out.update(key_files=keys(), key_other=other_keys(), shutdown=sched(), cores=os.cpu_count(), idle_timer=timer(), oom=oom(), busy=busy(),
               mem_avail_gb=mem(), free_gb=free())
    games = []
    for d in sorted(glob.glob(os.path.join(G, "*", "*"))):
        if not os.path.isdir(d):
            continue
        n = 0
        for t in glob.glob(os.path.join(d, "decomp*", "state", "wave_game_translate.tsv")):  # each program's workspace on its own: one program's
            try:  # address is not another's (round 2, A5: a multi-program game was undercounted)
                n += len({l.split("\t", 1)[0] for l in open(t, encoding="utf-8", errors="replace") if l.strip() and not l.startswith(("#", "addr", "function"))})
            except OSError:
                pass
        row = {"dir": os.path.relpath(d, G).replace(os.sep, "/"), "functions": n}
        if P.get("held"):
            rc, du = run(["du", "-sk", d], 120)
            row["gb"] = round(int(du.split()[0]) / 2**20, 2) if rc == 0 and du.split() and du.split()[0].isdigit() else None
        games.append(row)
    out["games"] = games
print("GM-REMOTE " + json.dumps(out))
'''


def sim_home():
    return Path(os.environ.get("GM_SRVBATCH_SIM") or (gm_hosts.DATA / "srvbatch-sim"))


def functions(q):
    """{gid: functions judged so far} of a queue's games, from the rows already streamed home (gm_stream's counts in .work/live): the
    server's files are not read again for it."""
    import gm_routes
    import gm_stream
    out = {}
    for i in q.get("items") or []:
        try:
            live = Path(gm_routes.GAME(i["gid"])["dir"]) / ".work" / "live"
        except (ValueError, KeyError, TypeError):
            continue
        n = (gm_stream._held(live).get("counts") or {}).get("judged")
        if n:
            out[i["gid"]] = n
    return out


def sizing(name):
    """{busy (percent), cores, mem_avail_gb} from the server's last sizing read (gm_scale: one every 25 s while games run), {} when none is fresh."""
    s = __import__("gm_scale").get(name) or {}
    seen = s.get("seen") or s
    out = {}
    if seen.get("cores"):
        out["cores"] = seen["cores"]
        if seen.get("busy") is not None:
            out["busy"] = round(100 * float(seen["busy"]) / float(seen["cores"]))
    if seen.get("avail_mb") is not None:
        out["mem_avail_gb"] = round(float(seen["avail_mb"]) / 1024, 1)
    return out


def run(name, what="read", **kw):
    """One call of SCRIPT on machine name's server (or, in the app's dry run, here against sim_home()). The JSON, or {"_fail": plain}."""
    import gm_cloud
    import gm_remote
    m = gm_hosts.get(name) or {}
    assert what in ("read", "prog", "delkey", "arm"), what
    if what == "arm":
        assert isinstance(kw.get("minutes"), int) and 10 <= kw["minutes"] <= 72 * 60, kw  # the cap: 10 minutes to 3 days, never more
    sim = gm_cloud.dry()
    params = dict(kw, what=what, home="" if not sim else str(sim_home()), sim=sim, games="" if sim else (gm_hosts.games_of(m) or ""))
    if not sim:
        if gm_hosts.os_of(name) != "linux":
            return {"_fail": "These checks are for a Linux server; %s is a Windows machine." % name}
        return gm_remote.ssh(m["host"], SCRIPT, params, SECONDS)
    sim_home().mkdir(parents=True, exist_ok=True)
    src = "PARAMS = %s\n" % json.dumps(json.dumps(params)) + SCRIPT
    print("DRY RUN, not sent: the server batch's %s check, run here against %s" % (what, sim_home()), flush=True)
    try:
        r = subprocess.run([sys.executable, "-I", "-"], input=src, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=SECONDS,
                           creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return {"_fail": "The dry-run check did not finish within %d seconds." % SECONDS}
    lines = [x for x in r.stdout.splitlines() if x.startswith(MARK)]
    return json.loads(lines[-1][len(MARK):]) if lines else {"_fail": (r.stderr or r.stdout).strip()[-300:]}
