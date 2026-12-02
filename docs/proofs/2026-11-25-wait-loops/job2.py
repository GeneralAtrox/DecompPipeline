# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# wait-loops card, MAGNUS job 2: proof.py replay of boot-to-battle (9,308 blanks, RAM every 500) on live, off and on; then the on run's wait-loop counts. ~20 lines.
import os, pathlib, subprocess
W = pathlib.Path(r"C:\dpx\DragonForce\wait-loops"); LIVE = r"C:\dpx\DragonForce\auto\port\build\onboard_np"
env = dict(os.environ, TEMP=str(W / "tmp"), TMP=str(W / "tmp"))
p = subprocess.run(["py", "-3.12", "tools/jobreg.py", "run", "--why", "wait-loops proof: boot-to-battle replay live/off/on, frames, RAM, sound", "--changed", "first", "--timeout", "2600", "--",
                    "py", "-3.12", str(W / "in" / "proof.py"), "9308", "500", "live=" + LIVE, "off=" + str(W / "off"), "on=" + str(W / "on")],
                   cwd=W / "kit", env=env, capture_output=True, text=True, timeout=2650)
print("rc", p.returncode); print("\n".join(l[:300] for l in (p.stdout + p.stderr).strip().splitlines()[-16:]))
for t in ("off", "on"):
    f = W / "runs" / t / "port.log"; L = f.read_text(errors="replace").splitlines() if f.exists() else []
    w = [l.strip()[:150] for l in L if "wait loop" in l]; print(t, len(w), "wait-loop lines"); print("\n".join(w[:8]))
