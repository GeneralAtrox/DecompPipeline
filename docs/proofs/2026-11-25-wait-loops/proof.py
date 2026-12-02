# Nearest existing: docs/proofs/2026-11-24-nativiser-report's jobs (uncommitted, Dragon Force .work) - this card's copy, kept so the proof can be rerun.
# ovl card MAGNUS job (send over stdin with args): fixed-clock replays of boot-to-battle on several exes, every frame hashed,
# work RAM dumped every STEP blanks and hashed, the sound written and hashed; frames deleted as hashed. Then compares each
# run with the first. usage: py -3.12 -I - <frames> <step> tag=exe_dir[|extra args] ...   (prints about 15 lines)
import array, hashlib, json, os, pathlib, shutil, subprocess, sys, concurrent.futures as cf
B = pathlib.Path(r"C:\dpx\DragonForce\wait-loops"); I = B / "in"; CUE = r"C:\dpx\DragonForce\auto\Dragon Force (USA).cue"
N, STEP = int(sys.argv[1]), int(sys.argv[2]); RUNS = [a.split("=", 1) for a in sys.argv[3:]]
env = dict(os.environ, TEMP=str(B / "tmp"), TMP=str(B / "tmp")); (B / "tmp").mkdir(exist_ok=True)
STACK = [(0x06000000, 0x06004000), (0x0022f000, 0x00230000), (0x060fc000, 0x06100000)]
def addr(o): return (0x00200000 + o) if o < 0x100000 else (0x06000000 + o - 0x100000)
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()[:16]
def run(tag, spec):
    exe, *extra = spec.split("|"); extra = extra[0].split() if extra else []
    d = B / "runs" / tag; shutil.rmtree(d, ignore_errors=True); (d / "data").mkdir(parents=True); (d / "sh").mkdir()
    shutil.copy2(I / "route_bup.bin", d / "bup.bin")
    dumps = ",".join(str(v) for v in range(STEP, N, STEP))
    cmd = [exe + r"\game.exe", "--image", exe + r"\image.bin", "--disc", CUE, "--replay", str(I / "boot-to-battle.ptrec"), "--fixed-clock", "1",
           "--present", "tick", "--headless", "--record", "off", "--save", str(d / "bup.bin"), "--data-directory", str(d / "data"),
           "--log", str(d / "port.log"), "--frames", str(N), "--seconds", "2400", "--shot", "1", str(d / "sh" / "s"), "--shot-every", "1",
           "--shot-max", str(N), "--dump-dir", str(d), "--dump-ram", "on", "--dump-frames", dumps, "--wav", str(d / "snd.wav")] + ([] if "--fallback" in extra else ["--fallback", "on"]) + extra
    p = subprocess.Popen(cmd, cwd=str(d), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try: rc = p.wait(2600)
    except subprocess.TimeoutExpired: subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True); rc = "timeout"
    fr = {int(f.stem.split("_")[-1]): sha(f) for f in (d / "sh").glob("*.png")}
    ram = {int(f.stem.split("_")[-1]): sha(f) for f in d.glob("ram_*.bin")}
    wav = sha(d / "snd.wav") if (d / "snd.wav").exists() else None
    log = (d / "port.log").read_text(errors="replace").splitlines() if (d / "port.log").exists() else []
    r = {"rc": rc, "frames": fr, "ram": ram, "wav": wav, "oos": [l[:160] for l in log if "out of step" in l][:3],
         "stubs": sum("STUB #" in l for l in log), "chk": [l.strip() for l in log if "FALLBACK CHECK DIFF" in l][:40], "cmp": [l.strip()[:300] for l in log if "call(s) compared" in l][-1:], "r0": sum("hands back r0" in l for l in log), "oosall": [l[:160] for l in log if "out of step" in l]}
    json.dump(r, open(d / "r.json", "w"))
    shutil.rmtree(d / "sh", ignore_errors=True); shutil.rmtree(d / "data", ignore_errors=True)
    return tag, r
with cf.ThreadPoolExecutor(len(RUNS)) as ex: R = dict(ex.map(lambda a: run(*a), RUNS))
ref = RUNS[0][0]
for tag, r in R.items():
    print(f"{tag}: rc {r['rc']} frames {len(r['frames'])} ram dumps {len(r['ram'])} wav {r['wav']} stubs {r['stubs']} oos {r['oos'][:1]} checkdiffs {len(r['chk'])} r0-only {r['r0']} oos-lines {len(r['oosall'])}")
    if r["cmp"]: print("   ", r["cmp"][0])
    for l in r["chk"][:5]: print("   ", l)
    if tag == ref: continue
    A, Bf = R[ref]["frames"], r["frames"]; ks = sorted(set(A) & set(Bf)); dif = [k for k in ks if A[k] != Bf[k]]
    rk = sorted(set(R[ref]["ram"]) & set(r["ram"])); rd = [k for k in rk if R[ref]["ram"][k] != r["ram"][k]]
    print(f"  vs {ref}: frames {len(dif)}/{len(ks)} differ, first {dif[:6]}; RAM dumps {len(rd)}/{len(rk)} differ (raw); wav same {R[ref]['wav'] == r['wav']}")
    bad = []
    for k in rd:
        wa = array.array("I", (B / "runs" / ref / f"ram_{k:06d}.bin").read_bytes()); wb = array.array("I", (B / "runs" / tag / f"ram_{k:06d}.bin").read_bytes())
        d = [addr(i * 4) for i in range(min(len(wa), len(wb))) if wa[i] != wb[i]]
        d = [a for a in d if not any(lo <= a < hi for lo, hi in STACK)]
        if d: bad.append((k, len(d), [f"{a:08x}" for a in d[:5]]))
    print(f"  RAM dumps differing outside dead stacks: {len(bad)} of {len(rk)}; first {bad[:3]}")
for tag in R:  # keep the RAM dumps around the first difference only
    for f in (B / "runs" / tag).glob("ram_*.bin"):
        f.unlink()
