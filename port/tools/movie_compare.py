"""A movie change proven without a window: two builds play the same recording's movies, every frame and the sound compared.

A check run keeps a movie on the emulated renderer, so a change to the kit's own movie picture (gfx_movie.c, the Core
media library) was never in a compare. This runs replay_compare.py with the kit's picture forced on both sides
(--movie-native always) and the movie check on (--movie-check on), then reads each side's log lines back from
results.jsonl and refuses a pass unless movies really played: each side must log "picture by the kit (native)" and at
least --min-movies "movie-check: movie N taken down" lines with pictures, the same movies, frames and pictures on both
sides, no near-black frame, and black bars beside the movie in a wide frame (--size W x H with --aspect fit; a run without --aspect stays 4:3). Exit: replay_compare's (0 same, 4 a difference, 5, 6, 7), or 8 when the frames match
but the movies did not play as required (the pass would prove nothing about them).

    py -3.12 port/tools/movie_compare.py --disc game.cue --out proof --old live/port.exe --new build/port.exe \
        --replay boot.ptrec --stop-at 3000 [--new-arg=--movie-convert --new-arg=plant]

Every other argument goes to replay_compare.py as it is. A proof is not done until a planted fault has made this exit 4.

Nearest existing: port/tools/replay_compare.py - it compares whatever the runs draw and deletes their logs on a pass, so
it cannot say whether a movie played or by which renderer; this adds the two switches and that verdict, and runs it.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

TAKEN = re.compile(r"movie-check: movie (\d+) taken down at vertical blank (\d+): (\d+) frame\(s\) shown, (\d+) near-black "
                   r".*?(\d+) picture\(s\)(?:, (\d+) with bars not black)?")
KEEP = ("movie-check: movie", "movie: picture by", "movie: colour conversion", "media: ")
FORCED = ["--movie-native", "always", "--movie-check", "on"]


def movies(kept):
    """What one side's kept log lines say: (movie, blank, frames shown, near-black, pictures) per movie, and whether
    every movie's picture was the kit's."""
    taken = [tuple(int(x or 0) for x in m.groups()) for m in map(TAKEN.search, kept) if m]
    by = [l for l in kept if "movie: picture by" in l]
    return taken, bool(by) and all("the kit (native)" in l for l in by)


def verdict(row, min_movies):
    """(ok, lines) for one recording's row."""
    old, old_native = movies(row["old"].get("kept", []))
    new, new_native = movies(row["new"].get("kept", []))
    why = []
    if not (old_native and new_native):
        why.append("a side did not draw its movies with the kit's picture")
    if len(new) < min_movies or len(old) < min_movies:
        why.append(f"movies played: old {len(old)}, new {len(new)}; at least {min_movies} needed")
    if old != new:
        why.append(f"the sides' movie lines differ: old {old[:4]} new {new[:4]}")
    if any(m[4] == 0 for m in old + new):
        why.append("a movie showed no picture")
    if any(m[5] for m in old + new):
        why.append("a movie's bars were not black (everything outside its screen must be; a wide frame needs --aspect fit)")
    if any(m[3] for m in old + new):
        why.append("near-black frames were shown where the picture is not black")
    lines = [f"{row['job']}: {len(new)} movie(s), {sum(m[2] for m in new)} frame(s) shown with a movie on, "
             f"{sum(m[4] for m in new)} picture(s); frames compared {row['frames_new']}, differing {row['differ']}, "
             f"sound {'same' if row['wav_same'] else 'DIFFERENT'}"]
    lines += [l for l in row["new"].get("kept", []) if "colour conversion" in l or "media: clip" in l][:8]
    return not why, lines + ["  NOT PROVEN: " + w for w in why]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-movies", type=int, default=1, help="movies each side must play in each recording")
    args, rest = ap.parse_known_args()
    out = pathlib.Path(args.out)
    cmd = [sys.executable, "-B", str(pathlib.Path(__file__).with_name("replay_compare.py")), "--out", str(out)] + rest
    for a in FORCED:
        cmd += ["--old-arg=" + a, "--new-arg=" + a]
    for k in KEEP:
        cmd += ["--keep-log", k]
    code = subprocess.run(cmd, stdin=subprocess.DEVNULL).returncode  # bounded by replay_compare's own --run-seconds and --budget
    results = out / "results.jsonl"
    rows = [json.loads(l) for l in results.read_text().splitlines()] if results.exists() else []
    rows = [r for r in rows if "kept" in r.get("old", {})]  # this tool's rows
    ok = bool(rows)
    for row in rows:
        good, lines = verdict(row, args.min_movies)
        ok = ok and good
        print("\n".join(lines), flush=True)
    if code:
        print("MOVIE COMPARE: replay_compare exit", code, flush=True)
        return code
    print("MOVIE COMPARE:", "ALL SAME, movies played on both sides" if ok else "frames match but NOT PROVEN for movies", flush=True)
    return 0 if ok else 8


if __name__ == "__main__":
    sys.exit(main())
