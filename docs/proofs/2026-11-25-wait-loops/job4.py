# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# wait-loops card, MAGNUS job 4: kit to the bundle tip, rebuild "on" (same gen_on), then proof.py over 4,000 blanks: live, and on with
# --wait-loops skip / check / img / ovl / off, to localise the loop that changes behaviour. ~25 lines.
import os, pathlib, shutil, subprocess, sys, time
W = pathlib.Path(r"C:\dpx\DragonForce\wait-loops"); DP = r"C:\dpx\DragonForce\dp"; A = r"C:\dpx\DragonForce\auto"; LIVE = A + r"\port\build\onboard_np"; K = W / "kit"
env = dict(os.environ, TEMP=str(W / "tmp"), TMP=str(W / "tmp")); t0 = time.time()
def sh(c, cwd=None, t=2100):
    try: p = subprocess.run(c, cwd=cwd, env=env, capture_output=True, text=True, timeout=t); return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired: return "timeout", ""
N = sys.argv[1] if len(sys.argv) > 1 else "4000"; modes = sys.argv[2].split(";") if len(sys.argv) > 2 else ["skip", "check", "img", "ovl", "off"]
if "nobuild" not in sys.argv:
    sh(["git", "fetch", str(W / "in" / "wl.bundle"), "+wait-loops:refs/wl/kit"], DP); sh(["git", "checkout", "-q", "--detach", "refs/wl/kit"], K)
    print("kit", sh(["git", "rev-parse", "--short", "HEAD"], K)[1])
    B = W / "on"; (B / "game.exe").unlink(missing_ok=True)
    rc, s = sh(["py", "-3.12", "tools/jobreg.py", "run", "--why", "wait-loops build on: kit with --wait-loops diagnostics", "--changed", "kit --wait-loops option", "--timeout", "2000", "--",
                "py", "-3.12", "port/tools/build_saturn.py", "--gen", str(W / "gen_on"), "--exe", str(B / "game.exe"), "--game-src", A + r"\game_src", "--jobs", "8"], K)
    print("build on rc", rc, (B / "game.exe").exists(), "%ds" % (time.time() - t0)); shutil.rmtree(B / "obj", ignore_errors=True)
    if not (B / "game.exe").exists(): print("\n".join(l[-200:] for l in s.splitlines() if "error" in l.lower())[:1500]); sys.exit(1)
runs = ["live=" + LIVE] + [f"{m.replace(',', '_')[:20]}={W / 'on'}|--wait-loops {m}" for m in modes]
rc, o = sh(["py", "-3.12", str(W / "in" / "proof.py"), N, "500"] + runs, t=2600)
print("proof rc", rc, "%ds" % (time.time() - t0)); print("\n".join(l[:240] for l in o.splitlines() if "RAM dumps differing" not in l and not l.startswith("    ")))
for d in sorted((W / "runs").iterdir()):
    f = d / "port.log"
    if not f.exists(): continue
    L = f.read_text(errors="replace").splitlines(); c = [l.strip()[:170] for l in L if "wait check" in l or "CHECK" in l]
    if c: print(d.name, len(c), "check lines"); print("\n".join(c[:12]))
