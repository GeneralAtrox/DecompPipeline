"""Two builds (or one build with two sets of switches) against each other: every frame and the sound, over whole recordings.

A swap behind a switch is proven by this: run --old and --new from the same recordings, on the fixed clock with no window, and
compare a hash of every frame and of the sound. It resumes from results.jsonl in --out, skips a recording that is only the start
of a longer one, and stops at the first difference with both run folders kept (logs and the names of the frames that differ;
frames are hashed by the game itself by default (--frame-hashes; with --png-frames they are PNGs hashed and deleted as
the run writes them) (the kit's
--dump-hashes: no image is written, and on a difference each side runs again to its first differing frames with
--dump-frames, which are kept as pictures in <side>/pictures)). Exit 0 all same, 4 a difference, 5 budget reached
(run it again to go on), 6 a run hit --run-seconds before its end, 7 the game could not write a frame or the sound (another
process held the file; run it again) or, with --frame-hashes, its frame hashes and the frames it dumped differ in number
(an exe older than --dump-hashes), the two sides' hashes are of different versions (--hash-v), a kept old side (--keep-sides DIR) did not match a fresh run of it (replay_keep.py), or a run stopped at its first differing frame
(--stop-early, replay_watch.py) failed its built-in check. A proof is not done until a planted fault in the new build has been shown to make this exit 4.

    py -3.12 port/tools/replay_compare.py --disc game.cue --out proof --old a/port.exe --old-env DP_ARM_FAST=0 --new c/port.exe \
        --replays recordings_dir [--new-arg=--pvr-yuv --new-arg=simd]

Nearest existing: port/tools/regress.py compares against goldens at a few chosen frames, not two builds at every frame; this is
docs/proofs/tc-movie-fast/replay_compare.py with one game's paths and scripts taken out.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import time

import replay_keep
import replay_watch


def pad_bytes(data):
    """The recording's pad stream: what decides whether one recording is the start of another."""
    header = struct.unpack("<I", data[8:12])[0]
    at = 12 + header
    n = struct.unpack("<I", data[at:at + 4])[0]
    return data[at + 4:at + 4 + n]


def last_vblank(data):
    """The vertical blank the recording ends at: after the header and four sections come the pad reads and it. A fifth
    section (players 2..8 and the right sticks) may follow, so it is not the file's last word (base/session.c)."""
    at = 12 + struct.unpack("<I", data[8:12])[0]
    for _ in range(4):
        at += 4 + struct.unpack("<I", data[at:at + 4])[0]
    return struct.unpack("<I", data[at + 4:at + 8])[0]


def sections(data):
    """A recording's four sections after the header (pad, timer, rtc, saves), its two closing counts (pad reads, vertical blanks),
    the players 2..8 section when there is one (others) and anything past that (extra), as session.c writes them."""
    at = 12 + struct.unpack("<I", data[8:12])[0]
    out = {}
    for name in ("pad", "timer", "rtc", "saves"):
        n = struct.unpack("<I", data[at:at + 4])[0]
        out[name], at = data[at + 4:at + 4 + n], at + 4 + n
    out["reads"], out["vblanks"] = struct.unpack("<II", data[at:at + 8])
    at += 8
    out["others"] = b""  # players 2..8 and the right sticks: an optional fifth section after the counts (session_other.c)
    if len(data) >= at + 4 and at + 4 + struct.unpack("<I", data[at:at + 4])[0] <= len(data):
        n = struct.unpack("<I", data[at:at + 4])[0]
        out["others"], at = data[at + 4:at + 4 + n], at + 4 + n
    out["extra"] = data[at:]
    return out


def inputs_only(data):
    """Why a recording holds more than inputs and timing, or "" when it does not: save files read (whole, in the saves section) or
    bytes past its closing counts. A recording committed to a game's repository as a check's input must pass this."""
    if data[:8] != b"PORTREC1":
        return "not a session recording"
    s = sections(data)
    return ", ".join(([f"{len(s['saves'])} bytes of save files"] if s["saves"] else []) + ([f"{len(s['extra'])} bytes past the end"] if s["extra"] else []))


def pick_recordings(paths):
    """Longest first; one whose pad stream starts a longer one adds nothing."""
    loaded = sorted(((p, p.read_bytes()) for p in paths), key=lambda r: last_vblank(r[1]), reverse=True)
    keep, skipped = [], []
    for p, data in loaded:
        pads = pad_bytes(data)
        longer = next((k for k in keep if k[2].startswith(pads)), None)
        if longer:
            skipped.append((p.name, longer[0].name))
        else:
            keep.append((p, last_vblank(data), pads))
    return sorted(((p, stop) for p, stop, _ in keep), key=lambda r: r[1]), skipped  # shortest first: a difference shows soonest


def blake(path):
    return hashlib.blake2b(path.read_bytes(), digest_size=12).hexdigest()


def done_rows(rows, pair):
    """results.jsonl's rows by recording, those of this pair of builds and switches only."""
    return {r["job"]: r for r in rows if r.get("pair") == pair}


def differs(row, tail):
    """A row that is a difference: frames, frame count past --tail, sound, exit code, or no frames at all."""
    return bool(row["differ"] or abs(row["frames_old"] - row["frames_new"]) > tail or not row["wav_same"]
                or row["old"]["exit"] != row["new"]["exit"] or not row["frames_old"])


def hash_frames(path):
    """--frame-hashes: {frame_NNNNNN.png: "WxH HASH"} from a side's frames.txt (gfx_capture.c dump_hash writes "name WxH
    hash" a line: two 64-bit FNV-1a hashes of the frame's pixels), each frame named as the PNG route names it, so rows,
    differing frame names and --dump-frames read alike; a line still being written is left out."""
    try:
        lines = path.read_text(errors="replace").splitlines(keepends=True)
    except OSError:
        return {}
    return {p[0] + ".png": p[1] + " " + p[2] for p in (ln.split() for ln in lines if ln.endswith("\n")) if len(p) == 3}


def kill_tree(child):
    if os.name == "nt":  # its whole tree, by its own PID
        subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True, timeout=60)
    child.kill()


def run_side(args, folder, exe, env_items, extra, recording, stop, watch=None):
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    env = dict(os.environ)
    env.update(item.split("=", 1) for item in env_items)
    hashes = folder / "frames.txt"
    cmd = [exe, "--disc", args.disc, "--log", str(folder / "port.log"), "--data-directory", str(folder / "data"),
           "--dump-dir", str(folder), "--headless", "--fixed-clock", "1", "--seconds", str(args.run_seconds),
           "--size", "640x480", "--record", "off", "--present", "tick", "--stop-at", str(stop), "--dump-every", "1"]
    cmd += (["--dump-hashes", str(hashes)] + (["--dump-hash-v", "2"] if args.hash_v == 2 else []) if args.hashes else []) + ["--audio-dump", "a.wav", "--replay", str(recording)] + extra
    begun = time.time()
    frames = {}

    def take(final):
        # Hashed and deleted while the run goes, so a whole recording never sits on disk (a long one is tens of GB of frames).
        # gfx_capture.c writes a frame's files on the game thread in order: once a later frame's appear, the earlier ones are whole.
        names = [p for p in folder.rglob("frame*") if p.is_file()]
        if not final:
            last = max((p.name[6:12] for p in names), default=None)
            names = [p for p in names if p.name[6:12] != last]
        for p in names:
            frames[p.name] = blake(p)
            try:
                p.unlink()
            except OSError:  # a scanner holding it; the next pass deletes it
                pass

    with open(folder / "out.txt", "w") as out:
        # Bounded by the game's own watchdog (--seconds) and this timeout; a child that outlives both is an error, not a pass.
        child = subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        if watch:  # --stop-early: the watcher may stop it, by its PID tree
            watch.started(child)
        while child.poll() is None:
            if time.time() - begun > args.run_seconds + 120:
                kill_tree(child)
                child.wait()
                raise subprocess.TimeoutExpired(cmd, args.run_seconds + 120)
            if args.hashes:  # no files to take: wait on the child itself, under the same bound
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                continue
            time.sleep(2)
            take(False)
        code = child.returncode
    if args.hashes:
        frames.update(hash_frames(hashes))
    else:
        take(True)
    wav = folder / "a.wav"
    sound = blake(wav) if wav.exists() else None
    sound_bytes = wav.stat().st_size if wav.exists() else 0
    if wav.exists():
        wav.unlink()
    log = (folder / "port.log").read_text(errors="replace").splitlines()
    dumped = sum(1 for ln in log if ln.startswith("gfx: frame ") and " dumped " in ln)
    return dict(exit=code, frames=frames, check=(len(frames), dumped) if args.hashes else None, wav=sound, wav_bytes=sound_bytes, exit_line=[l for l in log if l.startswith("EXIT")][-1:],
                faults=[l[:160] for l in log if "out of step" in l or "FAULT" in l][:4],
                unwritten=[l[:160] for l in log if "cannot write" in l][:4],
                kept=[l[:240] for l in log if any(k in l for k in args.keep_log)][:200], seconds=round(time.time() - begun),
                **({"stopped": True} if watch and watch.stop.is_set() else {}))


def pictures(args, folder, exe, env_items, extra, recording, names, log):
    """--frame-hashes writes no image: on a difference the side runs again to the last of the first differing frames with
    the kit's --dump-frames, so they are kept as pictures in <side>/pictures (frame_NNNNNN.png, as the PNG route names
    them). log: the port.log whose "frame N dumped (vblank V)" lines give the stop point (the new side's for a kept side)."""
    vb = {int(n): int(v) for n, v in re.findall(r"gfx: frame (\d+) dumped \(vblank (\d+)\)", log)}
    nums = [int(n[6:12]) for n in names]
    if not nums or max(nums) not in vb:
        return []
    pic = folder / "pictures"
    shutil.rmtree(pic, ignore_errors=True)
    pic.mkdir(parents=True)
    env = dict(os.environ)
    env.update(item.split("=", 1) for item in env_items)
    cmd = [exe, "--disc", args.disc, "--log", str(pic / "port.log"), "--data-directory", str(pic / "data"), "--dump-dir", str(pic),
           "--headless", "--fixed-clock", "1", "--seconds", str(args.run_seconds), "--size", "640x480", "--record", "off",
           "--present", "tick", "--stop-at", str(vb[max(nums)]), "--dump-frames", ",".join(map(str, nums)),
           "--replay", str(recording)] + extra
    child = subprocess.Popen(cmd, cwd=pic, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        child.wait(timeout=args.run_seconds + 120)
    except subprocess.TimeoutExpired:
        kill_tree(child)
        child.wait()
    return sorted(p.name for p in pic.glob("frame_*.png"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", required=True)
    ap.add_argument("--out", required=True, help="results.jsonl and the run folders")
    ap.add_argument("--old", required=True, help="exe of the old path")
    ap.add_argument("--new", required=True, help="exe of the new path")
    ap.add_argument("--old-env", action="append", default=[], metavar="K=V")
    ap.add_argument("--new-env", action="append", default=[], metavar="K=V")
    ap.add_argument("--old-arg", action="append", default=[], metavar="ARG")
    ap.add_argument("--new-arg", action="append", default=[], metavar="ARG")
    ap.add_argument("--replays", help="folder of .ptrec")
    ap.add_argument("--replay", action="append", default=[], help="one .ptrec; may repeat")
    ap.add_argument("--stop-at", type=int, help="stop every run here instead of at the recording's end (a planted-fault check)")
    ap.add_argument("--tail", type=int, default=0, help="frames one side may have past the other's last: --present interp counts a frame at its flip, --present tick when it is shown, so a run stopped between them differs by one")
    ap.add_argument("--run-seconds", type=int, default=1500, help="one run's bound")
    ap.add_argument("--budget", type=int, default=3300, help="seconds before this stops starting recordings")
    ap.add_argument("--frame-hashes", action="store_true", help="each side hashes its own frames (the kit's --dump-hashes, "
                    "frames.txt): no PNG is written or read back (the default)")
    ap.add_argument("--hash-v", type=int, choices=(1, 2), default=1, help="the in-game hash's version: 2 hashes the mapped "
                    "frame with no copy (gfx_capture.c --dump-hash-v); used only when both exes have it, else 1 (said so)")
    ap.add_argument("--png-frames", action="store_true", help="every frame a PNG, hashed here and deleted (an exe without --dump-hashes)")
    ap.add_argument("--keep-sides", metavar="DIR", help="keep the old side's result in DIR by a key of all it reads, and "
                    "next time run only the new side (replay_keep.py)")
    ap.add_argument("--verify-kept", action="store_true", help="run a kept old side again; it must equal the kept one")
    ap.add_argument("--keep-log", action="append", default=[], metavar="TEXT", help="log lines holding TEXT go in each side's row (kept); may repeat")
    ap.add_argument("--stop-early", action=argparse.BooleanOptionalAction, default=True, help="frame hashes only: stop both "
                    "runs at the first differing frame (replay_watch.py); --no-stop-early runs both to the end")
    args = ap.parse_args()
    if args.frame_hashes and args.png_frames:
        ap.error("--frame-hashes or --png-frames, not both")
    if args.stop_early and args.png_frames:
        ap.error("--stop-early reads the frame hashes as they are written: not with --png-frames")
    keep = replay_keep.Keep(args.keep_sides, args.verify_kept) if args.keep_sides else None
    args.hashes = not args.png_frames

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    paths = [pathlib.Path(p) for p in args.replay]
    if args.replays:
        paths += sorted(pathlib.Path(args.replays).glob("*.ptrec"))
    jobs, skipped = pick_recordings(paths)
    if not jobs:
        print("no recordings")
        return 2
    print("start of a longer recording, not run:", skipped, flush=True)
    # A row counts only for the same two builds and switches: --out reused for another pair once resumed the old pair's
    # rows and said ALL SAME without running anything.
    sides = [blake(pathlib.Path(args.old)), blake(pathlib.Path(args.new)), args.old_env, args.new_env, args.old_arg, args.new_arg]
    # The capability probe: an exe that parses --dump-hash-v holds its name (gfx_capture.c); one built before it does not.
    if args.hashes and args.hash_v == 2 and not all(b"--dump-hash-v" in pathlib.Path(e).read_bytes() for e in (args.old, args.new)):
        print("frame hash version 1: an exe has no --dump-hash-v (built before it); both sides hash with version 1", flush=True)
        args.hash_v = 1
    elif args.hashes and args.hash_v == 2:
        print("frame hash version 2: both exes have --dump-hash-v", flush=True)
    if not args.hashes:
        args.hash_v = 1

    def pair_of():  # the frame mode too: a row made from PNG files is never resumed as a frame-hash row, or the other way
        return hashlib.sha256(json.dumps(sides + [args.stop_at] + (["frame-hashes"] if args.hashes else [])
                                         + (["hash-v2"] if args.hash_v == 2 else [])).encode()).hexdigest()[:16]
    pair = pair_of()
    rows = [json.loads(l) for l in results.read_text().splitlines()] if results.exists() else []
    done = done_rows(rows, pair)
    if len(done) < len(rows):
        print(len(rows) - len(done), "row(s) in", results, "from other builds or switches: run again", flush=True)
    begun = time.time()
    queue = list(jobs)
    while queue:
        recording, stop = queue.pop(0)
        name = recording.stem
        stop = args.stop_at or stop
        if name in done:
            r = done[name]
            # A resumed row is recorded again for this run (cached: true), so results.jsonl shows the verdict of every run, as a fresh one does.
            with open(results, "a") as h:
                h.write(json.dumps(dict(r, cached=True, cached_at=time.time())) + "\n")
            if differs(r, args.tail):
                print(name, "differed when it ran (results.jsonl): DIFFERENCE", flush=True)
                return 4
            continue
        if time.time() - begun > args.budget:
            print("budget reached, run again to go on", flush=True)
            return 5
        k = replay_keep.key(args, args.old, args.old_env, args.old_arg, recording, stop) if keep else None
        kept = keep.load(k) if keep else None
        rerun = kept is not None and keep.due()  # the built-in check: the kept side runs again and must come out the same
        watch = (replay_watch.Watch(hash_frames, out / (name + "_old") / "frames.txt", out / (name + "_new") / "frames.txt",
                                    kill_tree, kept["frames"] if kept and not rerun else None) if args.stop_early else None)
        with cf.ThreadPoolExecutor(2) as pool:
            if watch:
                watch.thread.start()
            a = None if kept and not rerun else pool.submit(run_side, args, out / (name + "_old"), args.old, args.old_env,
                                                             args.old_arg, recording, stop, watch)
            b = pool.submit(run_side, args, out / (name + "_new"), args.new, args.new_env, args.new_arg, recording, stop, watch)
            a, b = (a.result() if a else dict(kept, seconds=0, kept=k)), b.result()
            if watch:
                watch.done.set()
        stopped = bool(watch and watch.stop.is_set())
        if rerun and not a.get("stopped"):
            bad = keep.check(k, kept, a)
            if bad:
                print(name, "the kept old side", k, "differs from a fresh run in", bad, "- deleted; run again", flush=True)
                return 7
        fa, fb = dict(a.pop("frames")), dict(b.pop("frames"))
        why = replay_watch.first_check(watch, fa, fb) if stopped else None
        if why:  # the built-in check: a stopped compare reports what a whole run would
            print(name, "--stop-early check failed:", why, "- run again with --no-stop-early", flush=True)
            return 7
        if any("watchdog" in " ".join(side["exit_line"]) for side in (a, b)):
            # A run cut off by its bound proves nothing, and its last frame and sound are cut short. No row: the next try runs it again.
            print(name, "stop", stop, "reached --run-seconds", args.run_seconds, "before the end:", len(fa), len(fb), "frames; raise it", flush=True)
            return 6
        if a["unwritten"] or b["unwritten"]:
            # A frame or the sound the game could not write (another process held the file) is the harness's fault, not the game's. No row.
            print(name, "a dump was not written, run it again:", a["unwritten"][:1], b["unwritten"][:1], flush=True)
            return 7
        checks = [a.pop("check"), b.pop("check")]
        if args.hashes and not stopped and any(not c[0] or c[0] != c[1] for c in checks):
            # frames.txt's lines against port.log's "frame N dumped": an exe built before the kit had --dump-hashes writes
            # neither, and would read as a side with no frames (a difference). No verdict, no row.
            print(name, "frame hashes and frames dumped differ (old, new):", checks, "- an exe without --dump-hashes? "
                  "--png-frames compares it", flush=True)
            return 7
        versions = {v.split()[-1].split(":")[0] if ":" in v else "1" for v in list(fa.values()) + list(fb.values())} if args.hashes else set()
        if args.hash_v == 2 and versions != {"2"}:
            # The built-in check: version 2 was asked of both and is used only when both sides' tags say 2. Any doubt: version 1, run again.
            print(name, "frame hash version 1: version 2 was asked but the sides' tags are", sorted(versions), "- both run again with version 1", flush=True)
            args.hash_v = 1
            pair = pair_of()
            done = done_rows(rows, pair)
            queue.insert(0, (recording, stop))
            continue
        if len(versions) > 1:
            # A version-1 side against a version-2 side would differ at every frame: refused, no row.
            print(name, "the two sides' frame hashes are of different versions", sorted(versions), "- build both with the same "
                  "kit, or compare with --png-frames", flush=True)
            return 7
        if keep and not stopped and "kept" not in a:  # a whole, checked run: kept for next time
            keep.save(k, dict(a, frames=fa, check=checks[0]))
        differ = [n for n in sorted(set(fa) & set(fb)) if fa[n] != fb[n]]
        row = dict(job=name, pair=pair, stop=stop, frames_old=len(fa), frames_new=len(fb), distinct=len(set(fa.values())), differ=len(differ),
                   first=differ[:3], wav_same=a["wav"] == b["wav"], old=a, new=b,
                   **({"stopped_early": True} if stopped else {}))
        with open(results, "a") as h:
            h.write(json.dumps(row) + "\n")
        print(name, "stop", stop, "frames", len(fa), len(fb), "distinct", row["distinct"], "differ", len(differ), "sound bytes",
              a["wav_bytes"], "same" if row["wav_same"] else "DIFFERENT", "exit", a["exit"], b["exit"], a["exit_line"], a["faults"][:1],
              "seconds", a["seconds"], b["seconds"], *(["stopped early at", differ[0]] if stopped else []), flush=True)
        if differs(row, args.tail):
            if args.hashes and differ:  # the first differing frames as pictures, as the PNG route could show them
                logs = {s: (out / (name + s) / "port.log") for s in ("_old", "_new")}
                text = {s: f.read_text(errors="replace") if f.exists() else "" for s, f in logs.items()}
                with cf.ThreadPoolExecutor(2) as pool:
                    got = [pool.submit(pictures, args, out / (name + s), exe, env, arg, recording, differ[:3], text[s] or text["_new"])
                           for s, exe, env, arg in (("_old", args.old, args.old_env, args.old_arg), ("_new", args.new, args.new_env, args.new_arg))]
                    print("differing frames as pictures:", [g.result() for g in got], flush=True)
            print("DIFFERENCE: stopped; folders kept:", name, flush=True)
            return 4
        shutil.rmtree(out / (name + "_old"), ignore_errors=True)
        shutil.rmtree(out / (name + "_new"), ignore_errors=True)
    print("ALL SAME", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
