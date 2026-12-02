"""nativiser-m1 card job on laptop2 (Power Stone 2): variants built from the live line, judged, profiled, compared.
py -3.12 job.py STEP [args]; each step bounded, prints a short verdict; markers in W/done/ make steps resumable.
Steps: live | variant NAME T1,T2 | prof NAME [TAG] | summ NAME | cmp OLD NEW | tests | ctrl
Nearest existing: port/tools/benchmark.py and perf_report.py - they profile one build; this pairs builds of the same
live line with and without the nativiser, judges the copies and keeps each variant's exe for paired fixed-clock runs.
"""
import csv, glob, json, os, shutil, statistics, subprocess, sys, time

W = "D:/Projects/PowerStone2/.work/nativiser-m1"
G, K, KL = W + "/game", W + "/kit", W + "/kitlive"
WS = "D:/Projects/PowerStone2/.work/ws/recheck-ps2/decomp/main"
DISC = "D:/Projects/PowerStone2/.work/ps2assets/in/dc/Power Stone 2 (Europe).cue"
REC = W + "/rec_fight.ptrec"
FROM, STOP = 6100, 15990
env = dict(os.environ, TEMP=W + "/tmp", TMP=W + "/tmp", LOCALAPPDATA="D:/Projects/PowerStone2/.work/appdata-ps2",
           VCPKG_ROOT="C:/Tools/vcpkg", PYTHONUNBUFFERED="1")
os.makedirs(W + "/tmp", exist_ok=True)
os.makedirs(W + "/done", exist_ok=True)


def run(cmd, cwd, timeout, log):
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            return p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            return "killed"


def jr(kit, why, timeout, cmd, log):
    ch = ["--changed", os.environ["JR_CHANGED"]] if os.environ.get("JR_CHANGED") else []
    return run(["py", "-3.12", "-B", "tools/jobreg.py", "run", "--why", why, "--timeout", str(timeout)] + ch + ["--"] + cmd,
               kit, timeout + 120, log)


def tail(log, n=6):
    return [ln.rstrip() for ln in open(log, errors="replace").readlines()[-n:]]


def build(kit, name, log):
    rc = jr(kit, f"nativiser-m1 build {name}", 2700, ["py", "-3.12", "-B", "port/tools/build.py", "--game", G + "/port",
            "--engine", "--build-dir", name, "--no-build-gc", "--jobs", "8"], log)
    return rc


def keep_exe(bname, name):
    b, d = f"{G}/port/build/{bname}", f"{W}/exe/{name}"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for f in glob.glob(b + "/*.exe") + glob.glob(b + "/*.dll") + glob.glob(b + "/port.map"):
        shutil.copy2(f, d)
    return os.path.getsize(d + "/port.exe")


def set_native(ts):
    p = G + "/port/game.json"
    cfg = json.load(open(p, encoding="utf-8"))
    cfg.pop("native", None)
    if ts:
        cfg["native"] = ts
    json.dump(cfg, open(p, "w", encoding="utf-8"), indent=2)


def judge(tag, native_dir, opt, cv):
    out = f"{W}/j/{tag}"
    shutil.rmtree(out, ignore_errors=True)
    cmd = ["py", "-3.12", "-B", K + "/targets/dreamcast_sh4/translator/tools/dp_judge.py", "--ws", WS, "--out", out,
           "--only", "@" + W + "/funcs.txt", "--native", native_dir, "--jobs", os.environ.get("NAT_JOBS", "6")] + (["--cl-opt", opt] if opt else []) \
        + (["--caller-visible"] if cv else [])
    rc = jr(K, f"nativiser-m1 judge {tag}", 2400, cmd, f"{W}/j_{tag}.log")
    res = glob.glob(out + "/results_native*.json")
    rows = json.load(open(res[0])) if res else []
    return rc, res[0] if res else None, rows


def nat(*a):
    return run(["py", "-3.12", "-B", K + "/port/tools/nativiser.py", *a], K, 600, f"{W}/nat.log"), tail(f"{W}/nat.log", 3)


def variant(name, ts):
    ts = [t for t in ts.split(",") if t and t != "off"]
    t0 = time.time()
    if ts and not os.environ.get("NOJUDGE"):  # NOJUDGE: state.json already holds this variant's verdicts
        print("apply", nat("apply", "--game", G + "/port", "--funcs", "@" + W + "/funcs.txt", "--transforms", ",".join(ts)))
        opt = "/O2" if "o2" in ts else ""
        rc, res, rows = judge(name, G + "/decomp/main/native/gen", opt, False)
        bad = [r["addr"] for r in rows if r["verdict"] != "PASS"]
        print(f"judge {name} strict rc={rc}: {sum(r['verdict'] == 'PASS' for r in rows)}/{len(rows)} PASS; not: "
              + ", ".join(f"{r['addr']} {r['verdict']} {r.get('stage', '')} {str(r.get('why') or r.get('diff') or r.get('build'))[:80]}"
                          for r in rows if r["verdict"] != "PASS"))
        print("record", nat("record", "--game", G + "/port", "--results", res)[1][-1:])
        if bad:
            open(W + "/bad.txt", "w").write("\n".join(bad))
            rc2, res2, rows2 = judge(name + "_cv", G + "/decomp/main/native/gen", opt, True)
            rows2 = [r for r in rows2 if r["addr"] in bad]
            print(f"judge {name} caller-visible (the {len(bad)} not passing strict): "
                  f"{sum(r['verdict'] == 'PASS' for r in rows2)} PASS")
            if res2:
                print("record", nat("record", "--game", G + "/port", "--results", res2,
                                    "--mode", "caller_visible")[1][-1:])
    set_native(ts)
    # jobreg keys on the command, which is the same for every variant: game.json's native list is the input it can't see
    os.environ["JR_CHANGED"] = (os.environ.get("JR_CHANGED", "").strip() + f"; game.json native {ts} (variant {name})").strip("; ")
    rc = build(K, "nat", f"{W}/b_{name}.log")
    nl = [ln for ln in open(f"{W}/b_{name}.log", errors="replace") if ln.startswith("native ")]
    print(f"build {name} rc={rc} {round(time.time() - t0)}s;", (nl[-1][:300].rstrip() if nl else "no native line"))
    if rc == 0:
        print("exe bytes", keep_exe("nat", name))
        open(f"{W}/done/{name}", "w").write("ok")
    else:
        print("\n".join(tail(f"{W}/b_{name}.log", 12)))


def live():
    if not os.path.isdir(KL):
        subprocess.run(["git", "-C", K, "worktree", "add", "-q", KL, "nat-live"], check=True, capture_output=True)
    set_native([])
    rc = build(KL, "live", f"{W}/b_live.log")
    print("build live rc", rc, *tail(f"{W}/b_live.log", 2 if rc == 0 else 12), sep="\n")
    if rc == 0:
        print("exe bytes", keep_exe("live", "live"))
        open(f"{W}/done/live", "w").write("ok")


def prof(name, tag=""):
    d, exe = f"{W}/r/{name}{tag}", f"{W}/exe/{name}/port.exe"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    a = [exe, "--disc", DISC, "--fixed-clock", "1", "--present", "tick", "--headless", "--size", "640x480", "--aspect",
         "4:3", "--record", "off", "--audio", "off", "--game-log", "on", "--prof", "on", "--prof-clock", "cycles",
         "--prof-from", str(FROM), "--prof-csv", d + "/prof.csv", "--prof-sample", "1000", "--prof-samples",
         d + "/samples.txt", "--stop-at", str(STOP), "--seconds", "1500", "--replay", REC, "--log", d + "/port.log",
         "--data-directory", d + "/data", "--save-dir", d + "/save"]
    t0 = time.time()
    rc = jr(K, f"nativiser-m1 fixed-clock cycles profile {name}{tag}", 1600, a, d + "/out.txt")
    shutil.rmtree(d + "/data", ignore_errors=True)
    shutil.rmtree(d + "/save", ignore_errors=True)
    summ(name, rc, t0, tag)


def summ(name, rc="-", t0=None, tag=""):
    d = f"{W}/r/{name}{tag}"
    t0 = t0 or time.time()
    rows = [r for r in csv.DictReader(open(d + "/prof.csv")) if FROM <= int(r["vblank"]) <= STOP] if os.path.exists(d + "/prof.csv") else []
    if not rows:
        print(f"prof {name}{tag}: rc={rc}, no rows", *tail(d + "/out.txt", 4))
        return

    def st(col):
        v = sorted(float(r[col]) for r in rows)
        return f"{statistics.mean(v) / 1000:.3f}/{v[int(0.99 * (len(v) - 1))] / 1000:.3f}"
    if not os.path.isdir(W + "/kitm1"):  # the branch's perf tools (the live kit has no perf_report)
        subprocess.run(["git", "-C", K, "worktree", "add", "-q", W + "/kitm1", "nativiser-m1"], check=True, capture_output=True)
    sys.path.insert(0, W + "/kitm1/port/tools")
    import perf_map, perf_report
    import pathlib
    m = perf_map.Map(pathlib.Path(f"{W}/exe/{name}/port.map"), pathlib.Path(W + "/kitm1/port"))
    hot, n = {}, 0  # the live kit's sampler: text lines "offset count" (port.exe+offset), from --prof-from on
    for ln in open(d + "/samples.txt"):
        p = ln.split()
        if ln.startswith("#") or len(p) != 2:
            continue
        off, c = int(p[0], 16), int(p[1])
        n += c
        e = m.at(off) if off < 0x80000000 else None
        k = f"{e['addr']:08x}" if e and e.get("addr") else (e["tier"] if e else "outside port.exe")
        hot[k] = hot.get(k, 0) + c
    top = sorted(hot.items(), key=lambda x: -x[1])[:6]
    json.dump({"ticks": len(rows), "samples": n, "hot": hot}, open(d + "/summary.json", "w"))
    print(f"prof {name}{tag}: rc={rc} {round(time.time() - t0)}s ticks={len(rows)} game ms mean/p99 {st('game')} "
          f"WORK {st('work_us')}; samples {n}: " + ", ".join(f"{k} {v}" for k, v in top))


def cmp(old, new):
    out = f"{W}/cmp/{old}-{new}"
    shutil.rmtree(out, ignore_errors=True)
    rc = jr(K, f"nativiser-m1 replay compare {old} vs {new}", 2600,
            ["py", "-3.12", "-B", "port/tools/replay_compare.py", "--disc", DISC, "--out", out, "--old",
             f"{W}/exe/{old}/port.exe", "--new", f"{W}/exe/{new}/port.exe", "--replay", REC, "--stop-at", str(STOP),
             "--budget", "2400", "--run-seconds", "1200"], f"{W}/cmp_{old}-{new}.log")
    print(f"cmp {old} vs {new} rc={rc}", *tail(f"{W}/cmp_{old}-{new}.log", 5), sep="\n")


def ctrl():
    rc, res, rows = judge("raw_o1", G + "/decomp/main/translated_port/translated_sp/ps2", "", False)
    print(f"control: the judged raw files at /O1 in {WS}: rc={rc} {sum(r['verdict'] == 'PASS' for r in rows)}/{len(rows)} PASS",
          [(r["addr"], r["verdict"]) for r in rows if r["verdict"] != "PASS"])


def tests():
    if not os.path.isdir(W + "/kitm1"):
        subprocess.run(["git", "-C", K, "worktree", "add", "-q", W + "/kitm1", "nativiser-m1"], check=True, capture_output=True)
    rc = jr(W + "/kitm1", "nativiser-m1 kit tests on the branch", 2400, ["py", "-3.12", "-B", "-m", "pytest", "-q", "-x",
            "tests/test_nativiser.py", "tests/test_tx_port.py", "tests/test_sq_fast.py", "tests/test_port_contract.py",
            "tests/test_tool_index.py", "tests/test_port_kit.py", "-p", "no:cacheprovider"], f"{W}/tests.log")
    print("tests rc", rc, *tail(f"{W}/tests.log", 8), sep="\n")


if __name__ == "__main__":
    step = sys.argv[1]
    {"ctrl": ctrl, "live": live, "variant": variant, "prof": prof, "summ": summ, "cmp": cmp, "tests": tests}[step](*sys.argv[2:])
