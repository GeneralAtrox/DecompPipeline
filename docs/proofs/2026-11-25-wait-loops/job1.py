# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# wait-loops card, MAGNUS job 1: kit worktree from the bundle, gen off (as live) and gen on (native wait_loops), compare, build both. ~20 lines.
import filecmp, hashlib, json, os, pathlib, re, shlex, shutil, subprocess, sys, time, concurrent.futures as cf
W = pathlib.Path(r"C:\dpx\DragonForce\wait-loops"); IN = W / "in"; DP = pathlib.Path(r"C:\dpx\DragonForce\dp"); A = pathlib.Path(r"C:\dpx\DragonForce\auto")
LIVE = A / "port" / "build" / "onboard_np"; GEN = A / "port" / "build" / "onboard_gen_np"; K = W / "kit"
env = dict(os.environ, TEMP=str(W / "tmp"), TMP=str(W / "tmp")); (W / "tmp").mkdir(exist_ok=True); t0 = time.time()
def sh(c, cwd=None, t=900):
    try: p = subprocess.run(c, cwd=cwd, env=env, capture_output=True, text=True, timeout=t); return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired: return "timeout", ""
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()[:16]
step = sys.argv[1:] or ["gen", "build"]
print("live exe", sha(LIVE / "game.exe"))
sh(["git", "fetch", str(IN / "wl.bundle"), "+wait-loops:refs/wl/kit"], DP)
if not K.exists(): print("worktree", sh(["git", "worktree", "add", "-q", "--detach", str(K), "refs/wl/kit"], DP)[0])
else: sh(["git", "checkout", "-q", "--detach", "refs/wl/kit"], K); sh(["git", "reset", "-q", "--hard"], K)
shutil.copy2(DP / "config.local.json", K / "config.local.json"); print("kit", sh(["git", "rev-parse", "--short", "HEAD"], K)[1])
if "gen" in step:
    log = (A / ".work" / "onboard" / "boot.log").read_text(errors="replace").splitlines()
    ln = [l for l in log if "gen_saturn.py" in l and "onboard_gen_np" in l and "--overlay" in l][-1]
    args = [x.strip('"') for x in shlex.split(ln[ln.find("gen_saturn.py") + len("gen_saturn.py"):], posix=False)]
    def opt(a, k, v): i = a.index(k); a = list(a); a[i + 1] = v; return a
    pj = W / "port"; shutil.rmtree(pj, ignore_errors=True); pj.mkdir()
    for f in (A / "port").glob("*.json"): shutil.copy2(f, pj / f.name)
    g = json.loads((pj / "game.json").read_text()); print("game.json native was", g.get("native")); g["native"] = ["wait_loops"]
    (pj / "game.json").write_text(json.dumps(g, indent=2))
    def gen(tag, game):
        out = W / ("gen_" + tag); shutil.rmtree(out, ignore_errors=True)
        rc, o = sh(["py", "-3.12", "port/tools/gen_saturn.py"] + opt(opt(args, "--out", str(out)), "--game", game), K, 1500)
        return tag, rc, o.splitlines()[-1:] if rc == 0 else o[-900:]
    with cf.ThreadPoolExecutor(2) as ex:
        for r in ex.map(lambda a: gen(*a), (("off", args[args.index("--game") + 1]), ("on", str(pj / "game.json")))): print("gen", r)
    def cmpdir(a, b):
        fa = {p.relative_to(a) for p in a.rglob("*") if p.is_file()}; fb = {p.relative_to(b) for p in b.rglob("*") if p.is_file()}
        diff = [str(p) for p in sorted(fa & fb) if not filecmp.cmp(a / p, b / p, shallow=False)]
        return len(fa), len(fb), sorted(map(str, fa ^ fb))[:6], diff
    n1, n2, only, d = cmpdir(GEN, W / "gen_off"); print(f"gen_off vs live gen: {n1}/{n2} files, only-in-one {only}, differ {len(d)} {d[:6]}")
    n1, n2, only, d = cmpdir(W / "gen_off", W / "gen_on"); print(f"gen_on vs gen_off: only-in-one {only}, differ {len(d)} {d[:8]}")
    calls = sum(open(W / "gen_on" / f, errors="replace").read().count("sat_wait_pass(0x") for f in d); print("sat_wait_pass sites in gen_on", calls)
if "build" in step:
    def build(tag):
        B = W / tag; B.mkdir(exist_ok=True)
        if not (B / "vcpkg_installed").exists(): shutil.copytree(LIVE / "vcpkg_installed", B / "vcpkg_installed")
        if (B / "game.exe").exists(): (B / "game.exe").unlink()
        rc, s = sh(["py", "-3.12", "tools/jobreg.py", "run", "--why", f"wait-loops build {tag}: branch kit, gen {tag}", "--changed", "first", "--timeout", "2000", "--",
                    "py", "-3.12", "port/tools/build_saturn.py", "--gen", str(W / ("gen_" + tag)), "--exe", str(B / "game.exe"), "--game-src", str(A / "game_src"), "--jobs", "6"], K, 2100)
        ok = (B / "game.exe").exists()
        if ok:
            for f in LIVE.iterdir():
                if f.is_file() and f.suffix.lower() in (".dll", ".bin", ".json") and not (B / f.name).exists(): shutil.copy2(f, B / f.name)
            if not (B / "fonts").exists(): shutil.copytree(LIVE / "fonts", B / "fonts")
            shutil.rmtree(B / "obj", ignore_errors=True)
        return f"build {tag} rc {rc} exe {ok} {sha(B / 'game.exe') if ok else ''} {int(time.time() - t0)}s " + ("" if ok else "\n".join(l[-220:] for l in s.splitlines() if "error" in l.lower())[:1200])
    with cf.ThreadPoolExecutor(2) as ex:
        for r in ex.map(build, ("off", "on")): print(r)
