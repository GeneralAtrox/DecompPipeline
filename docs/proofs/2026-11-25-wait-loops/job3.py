# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# wait-loops card, MAGNUS job 3 (run as: job3.py segs; the report and the scans are job3b.py): fixed-clock perf.py segments (map 4300, battle 9300) on off and on, one at a time, then nativiser report off and
# on --before off; then the wait-loop scan over every other Saturn game's translated C found under C:\dpx. ~25 lines.
import glob, json, os, shutil, subprocess, sys, time
W = r"C:\dpx\DragonForce\wait-loops"; IN = W + r"\in"; A = r"C:\dpx\DragonForce\auto"; CUE = A + r"\Dragon Force (USA).cue"; K = W + r"\kit"
env = dict(os.environ, TEMP=W + r"\tmp", TMP=W + r"\tmp"); t0 = time.time()
def run(c, cwd=K, t=900):
    try: p = subprocess.run(c, cwd=cwd, env=env, capture_output=True, text=True, timeout=t); return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired: return "timeout", ""
SC = {"map": 4300, "battle": 9300}; step = sys.argv[1:] or ["segs", "report", "scan"]
if "segs" in step:
    for b in ("off", "on"):
        for scene, vb in SC.items():
            out = W + rf"\seg_{b}_{scene}"; shutil.rmtree(out, ignore_errors=True); os.makedirs(out + r"\data"); shutil.copy2(IN + r"\route_bup.bin", out + r"\bup.bin")
            B = W + "\\" + b
            game = ["--image", B + r"\image.bin", "--disc", CUE, "--data-directory", out + r"\data", "--fallback", "on", "--fixed-clock", "1", "--present", "tick",
                    "--save", out + r"\bup.bin", "--frames", str(vb + 60 + 2400)]
            cmd = ["py", "-3.12", "tools/jobreg.py", "run", "--why", f"wait-loops segment {b} {scene}", "--changed", "first", "--timeout", "800", "--", "py", "-3.12",
                   "port/tools/perf.py", "segment", "--a", B, "--exe", "game.exe", "--out", out, "--name", f"DF {b} {scene}", "--replay", IN + r"\boot-to-battle.ptrec",
                   "--from", str(vb + 60), "--sample-us", "500", "--symbols", IN + r"\symbols.txt", "--timeout", "560", "--signed-in", "--keep", "--"] + game
            rc, o = run(cmd, t=860)
            log = open(out + r"\run.log", errors="replace").read().splitlines() if os.path.exists(out + r"\run.log") else []
            print(b, scene, "rc", rc, [l[l.find("play verdict"):][:100] for l in log if "play verdict" in l][-1:], sum("wait loop " in l for l in log), "wait-loop lines", "%ds" % (time.time() - t0))
            if rc != 0: print(o[-500:])
            shutil.rmtree(out + r"\data", ignore_errors=True)
