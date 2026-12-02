# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# wait-loops card, MAGNUS job 3b: nativiser report off, then on --before off, from job 3's segments; the switch-on replay's
# wait-loop counts; the wait-loop scan over Dragon Force and every other Saturn game's translated C under C:\dpx. ~40 lines.
import glob, json, os, subprocess
W = os.path.join("C:\\", "dpx", "DragonForce", "wait-loops"); A = os.path.join("C:\\", "dpx", "DragonForce", "auto"); K = os.path.join(W, "kit")
env = dict(os.environ, TEMP=os.path.join(W, "tmp"), TMP=os.path.join(W, "tmp"))
def run(c, t=900):
    try: p = subprocess.run(c, cwd=K, env=env, capture_output=True, text=True, timeout=t); return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired: return "timeout", ""
build = os.path.join(A, "port", "build")
cd = sorted(glob.glob(os.path.join(build, "onboard_tx_np", "c")) + glob.glob(os.path.join(build, "onboard_ovl_*_tx", "c")) + glob.glob(os.path.join(build, "onboard_seg_*_tx", "c")))
for b in ("off", "on"):
    gj = os.path.join(W, "port", "game.json") if b == "on" else os.path.join(A, "port", "game.json")
    cmd = ["py", "-3.12", "port/tools/nativiser.py", "report", "--seg", "map=" + os.path.join(W, f"seg_{b}_map"), "--seg", "battle=" + os.path.join(W, f"seg_{b}_battle"),
           "--map", os.path.join(W, b, "game.map"), "--console", "saturn", "--out", os.path.join(W, "report_" + b), "--game-json", gj] + [x for d in cd for x in ("--c-dir", d)]
    if b == "on": cmd += ["--before", os.path.join(W, "report_off", "report.json")]
    rc, o = run(cmd); print("report", b, "rc", rc, o.strip()[-900:] if rc else "")
for b in ("off", "on"):
    p = os.path.join(W, "report_" + b, "report.json")
    if not os.path.exists(p): continue
    j = json.load(open(p))
    for n, sc in j["scenes"].items():
        pt = sc["parts"]; print(b, n, "ticks", sc["ticks"], {k: [round(x, 2) for x in pt[k]] for k in ("work", "game", "wait_poll") if k in pt},
                                "polling class ms", round(j["totals"][n]["by_class_ms"].get("wait_poll", 0), 3))
p = os.path.join(W, "report_on", "REPORT.md")
md = open(p, errors="replace").read() if os.path.exists(p) else ""
i = md.find("## Wait loops"); e = md.find("\n## ", i + 5)
print(md[i:e if e > 0 else i + 3500][:3500] if i >= 0 else "no Wait loops section")
L = open(os.path.join(W, "runs", "skip", "port.log"), errors="replace").read().splitlines()
print("switch-on replay:"); print("\n".join(l.strip()[:140] for l in L if "wait loop" in l))
rc, o = run(["py", "-3.12", "port/tools/nativiser_wait.py", "scan", "--json", os.path.join(W, "scan_df.json")] + [x for d in cd for x in ("--c-dir", d)])
print("scan DF:", o.strip()[:700])
bm = os.path.join("C:\\", "dpx", "SaturnBomberman", "auto", "port", "build")
ds = sorted(d for d in glob.glob(os.path.join(bm, "*", "c")) if glob.glob(os.path.join(d, "*.c")))
print("Bomberman c dirs:", [os.path.basename(os.path.dirname(d)) for d in ds])
rc, o = run(["py", "-3.12", "port/tools/nativiser_wait.py", "scan", "--json", os.path.join(W, "scan_bm.json")] + [x for d in ds for x in ("--c-dir", d)])
print("scan Bomberman:", o.strip()[:900])
