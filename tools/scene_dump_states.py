"""The scene dumps' save states left for closed U entries (U142, Dragon Force's USER_FEEDBACK.md).

Copy agent prompt writes <id>.state beside the dump's .json, .ptrec and .bmp (port/base/scene_dump.c), so a fix card can
load the user's moment in seconds. The state is for the fix only: once the dump's U entry is closed (fixed and live, or
closed as not a fault) the card that closes it runs this with --delete. The .json, .ptrec and .bmp (or .png) stay as the
record. A state named by any entry that is still open is kept, and a state no entry names is listed, never deleted.

An entry is a "### Unnn" section of the repo's docs/USER_FEEDBACK.md; the dumps it names are the ids in its text
(YYYYMMDD-HHMMSS, or _N for a second dump in one second). It is closed when its last "- Status:" line starts with Done,
Live, Fixed or Closed (not "Done for ..." with "Partly", "Queued", "In progress", "Answered" and so on).

Closing an entry is not done until this has run: a state stays only while its report is open (the user, 2026-11-23:
"Its important we remove save states after: 1. We can pile them up with attached requests 2. We remove them so they dont
clutter/litter"). One state is about 2 MB compressed (Dragon Force: 1.96 MB, 5.2 MB unpacked), so 20 open reports hold
about 40 MB; orphans (a state no entry names) are listed too and kept for a person to name or delete.

The states are looked for in the repo's docs/user-feedback/dumps, <repo>/data/scene_dumps, <repo>/.work/*/data/scene_dumps
(the onboarding project's data folder, where the launcher's game writes its dumps), <repo>/port/build/*/data/scene_dumps (a
Dreamcast game built in place), <repo>/../play/<repo name>/data/scene_dumps (a Dreamcast game run by its console's launch.py),
Phangrade's own userdata (Base/dist/Games/<id>/userdata/scene_dumps, the id the one whose folder or repository in
Base/data/catalogue.json is the repo's name, found above the repo) and each --dumps DIR.

usage: python tools/scene_dump_states.py --repo <game repo> [--dumps DIR ...] [--delete]
Prints one line per state (closed, open or unnamed, and its size), then a total; exit code 0.
Nearest existing: tools/build_prune.py - it prunes superseded build folders by age and variant, not dump evidence by a ledger's entries.
"""
import argparse
import json
import pathlib
import re
import sys

DUMP_ID = re.compile(r"\b(\d{8}-\d{6}(?:_\d+)?)\b")
CLOSED = re.compile(r"^(?:Done|Live|Fixed|Closed)\b", re.I)


def entries(ledger):
    """{U id: (closed, {dump ids})} from a USER_FEEDBACK.md"""
    out, cur, text = {}, None, []

    def close():
        if cur:
            status = [ln.split(":", 1)[1].strip() for ln in text if ln.lstrip().startswith("- Status:")]
            last = status[-1] if status else ""
            out[cur] = (bool(CLOSED.match(last)) and not re.match(r"^partly", last, re.I), set(DUMP_ID.findall("\n".join(text))))

    for line in ledger.splitlines():
        m = re.match(r"^###\s+(U\d+)\b", line)
        if m or line.startswith("## "):
            close()
            cur, text = (m.group(1), []) if m else (None, [])
        elif cur:
            text.append(line)
    close()
    return out


def state_dirs(repo, extra):
    dirs = [repo / "docs" / "user-feedback" / "dumps", repo / "data" / "scene_dumps"]
    work = repo / ".work"
    if work.is_dir():
        dirs += sorted(p / "data" / "scene_dumps" for p in work.iterdir() if p.is_dir())
    build = repo / "port" / "build"
    if build.is_dir():
        dirs += sorted(p / "data" / "scene_dumps" for p in build.iterdir() if p.is_dir())
    dirs += [repo.parent / "play" / repo.name / "data" / "scene_dumps"] + launcher_dirs(repo)
    dirs += [pathlib.Path(d) for d in extra]
    seen, keep = set(), []
    for d in dirs:
        if d.is_dir() and d.resolve() not in seen:
            seen.add(d.resolve())
            keep.append(d)
    return keep


def launcher_dirs(repo):
    """Phangrade's userdata scene_dumps for this game: the catalogue above the repo names its id"""
    for up in repo.resolve().parents:
        cat = up / "Base" / "data" / "catalogue.json"
        if cat.is_file():
            try:
                games = json.loads(cat.read_text(encoding="utf-8")).get("games", [])
            except (OSError, ValueError):
                return []
            return [up / "Base" / "dist" / "Games" / g["id"] / "userdata" / "scene_dumps" for g in games
                    if repo.name in (g.get("folder"), g.get("repository")) and g.get("id")]
    return []


def survey(repo, extra=()):
    """[(path, verdict, entries)] for every <id>.state: verdict 'closed' (every entry naming it is closed), 'open' or 'unnamed'"""
    ledger = repo / "docs" / "USER_FEEDBACK.md"
    es = entries(ledger.read_text(encoding="utf-8")) if ledger.exists() else {}
    rows = []
    for d in state_dirs(repo, extra):
        for st in sorted(d.glob("*.state")):
            named = sorted(u for u, (_, ids) in es.items() if st.stem in ids)
            if not named:
                verdict = "unnamed"
            elif all(es[u][0] for u in named):
                verdict = "closed"
            else:
                verdict = "open"
            rows.append((st, verdict, named))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True, help="the game's repository (holds docs/USER_FEEDBACK.md)")
    ap.add_argument("--dumps", action="append", default=[], help="another folder of scene dumps")
    ap.add_argument("--delete", action="store_true", help="delete the states of closed entries")
    a = ap.parse_args(argv)
    repo = pathlib.Path(a.repo)
    if not (repo / "docs" / "USER_FEEDBACK.md").exists():
        print(f"no docs/USER_FEEDBACK.md in {repo}")
        return 2
    rows = survey(repo, a.dumps)
    gone = freed = 0
    for st, verdict, named in rows:
        size = st.stat().st_size
        act = ""
        if verdict == "closed" and a.delete:
            st.unlink()
            gone, freed, act = gone + 1, freed + size, " deleted"
        print(f"{verdict:8} {','.join(named) or '-':12} {size / 1e6:6.2f} MB {st}{act}")
    closed = sum(1 for _, v, _ in rows if v == "closed")
    orphans = sum(1 for _, v, _ in rows if v == "unnamed")
    total = sum(st.stat().st_size for st, _, _ in rows if st.exists()) + freed
    print(f"{len(rows)} state(s), {total / 1e6:.2f} MB: {closed} for closed entries, {orphans} named by no entry (orphans: "
          f"name their dump in an entry, or delete them by hand)" + (f"; {gone} deleted ({freed / 1e6:.2f} MB)" if a.delete else
                                                                     "; run with --delete to remove the closed ones" if closed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
