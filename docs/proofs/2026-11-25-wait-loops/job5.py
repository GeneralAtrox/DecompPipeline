# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# wait-loops card, MAGNUS job 5: --time-trace on, on build with --wait-loops off and ovl, 3,800 blanks; first blank whose counts differ. ~20 lines.
import os, pathlib, shutil, subprocess, concurrent.futures as cf
W = pathlib.Path(r"C:\dpx\DragonForce\wait-loops"); I = W / "in"; CUE = r"C:\dpx\DragonForce\auto\Dragon Force (USA).cue"; B = str(W / "on")
env = dict(os.environ, TEMP=str(W / "tmp"), TMP=str(W / "tmp"))
def run(mode):
    d = W / "runs" / ("tt_" + mode); shutil.rmtree(d, ignore_errors=True); (d / "data").mkdir(parents=True); shutil.copy2(I / "route_bup.bin", d / "bup.bin")
    cmd = [B + r"\game.exe", "--image", B + r"\image.bin", "--disc", CUE, "--replay", str(I / "boot-to-battle.ptrec"), "--fixed-clock", "1", "--present", "tick",
           "--headless", "--record", "off", "--save", str(d / "bup.bin"), "--data-directory", str(d / "data"), "--log", str(d / "port.log"), "--frames", "3800",
           "--seconds", "1500", "--fallback", "on", "--wait-loops", mode, "--time-trace", "on"]
    p = subprocess.Popen(cmd, cwd=str(d), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try: rc = p.wait(1600)
    except subprocess.TimeoutExpired: subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True); rc = "timeout"
    L = (d / "port.log").read_text(errors="replace").splitlines()
    return mode, rc, [l[l.find("time vb"):] for l in L if "time vb" in l], L
with cf.ThreadPoolExecutor(2) as ex: R = {m: (rc, t, L) for m, rc, t, L in ex.map(run, ("off", "ovl"))}
a, b = R["off"][1], R["ovl"][1]; print("rc", R["off"][0], R["ovl"][0], "trace lines", len(a), len(b))
i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), None); print("first differing line", i)
if i is not None:
    for k in range(max(0, i - 2), i + 3): print(" off", a[k][:150]); print(" ovl", b[k][:150])
    vb = a[i].split()[2]
    for m in ("off", "ovl"):  # log lines (not trace) around that blank
        L = R[m][2]; j = next((k for k, l in enumerate(L) if f"time vb {vb} " in l), 0)
        print(m, "log around:"); print("\n".join("   " + l[:160] for l in L[max(0, j - 12):j + 1] if "time vb" not in l))
