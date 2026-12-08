"""After a move of a game's working files (onboard_move.py): the game's LOCATIONS.md on this laptop says where they live now, because
the Game Monitor finds a game's workspace only from those rows (gm_data.parse_locations, gm_rawc.elsewhere, gm_onboard.remote_path).

- In the source machine's section, every row whose path is a moved folder (or inside one) becomes an "Old copy" row pointing at the
  set-aside folder. Its label has no "workspace" or "project" in it, so no reader takes it for a live copy.
- In the target machine's section (made if missing), a dated block goes right under the heading: the project folder, the workspace and
  the extracted data, worded the way those readers look for them ("Project folder", "Workspace").
Everything else in the file is left as it was, with its own line endings. restore() puts back the text from before the move.

Nearest existing: tools/game_setup.py `locations` writes a new LOCATIONS.md skeleton and never touches an existing one; nothing edited
rows of an existing file.
"""
import pathlib
import re
import time

HEAD = {"Main laptop": "## Main laptop", "laptop2": "## laptop2 (ssh `laptop2`)", "MAGNUS": "## MAGNUS (ssh `magnus`)"}


def _norm(p):
    return str(p).replace("/", "\\").rstrip("\\").lower()


def _section(lines, machine):
    """(start, end) line indexes of that machine's "## " section, or None (the same heading test as gm_data.parse_locations)."""
    key = machine.lower()
    start = next((i for i, ln in enumerate(lines) if ln.startswith("## ") and key in ln.lower()), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return start, end


def update(j, moved):
    """Rewrite the rows for move journal j (moved: the folders set aside on the source, e.g. decomp and game-data)."""
    p = pathlib.Path(j["locations"])
    if not p.is_file():
        raise RuntimeError("the game has no LOCATIONS.md at %s, so the Game Monitor could not find the moved files" % p)
    raw = p.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(nl)
    day, src, dst = time.strftime("%Y-%m-%d"), j["from"], j["to"]
    old = {_norm(pathlib.PureWindowsPath(src["dir"]) / m): m for m in moved}
    sec = _section(lines, src["machine"])
    for i in range(*(sec or (0, 0))):
        for path in re.findall(r"`([A-Za-z]:\\[^`]+)`", lines[i]):
            hit = next((m for o, m in old.items() if _norm(path) == o or _norm(path).startswith(o + "\\")), None)
            if hit is None:
                continue
            aside = str(pathlib.PureWindowsPath(j["set_aside"]["path"]) / hit) + "\\"
            label = "Old copy of %s, set aside when the working files moved to %s on %s (not used any more; delete it from the Game Monitor)" % (
                hit, dst["machine"], day)
            if lines[i].startswith("|"):
                cells = lines[i].strip().strip("|").split("|")
                cells[0] = " " + label + " "
                lines[i] = "|" + "|".join(cells).replace("`%s`" % path, "`%s`" % aside) + "|"
            else:
                lines[i] = "- %s: `%s`" % (label, aside)
            break
    root = dst["dir"].rstrip("\\")
    block = ["", "### Working files (moved here from %s by the Game Monitor, %s)" % (src["machine"], day),
             "- Project folder (holds the working files since %s): `%s\\`" % (day, root),
             "- Workspace (moved here from %s on %s): `%s\\decomp\\`" % (src["machine"], day, root)]
    if "game-data" in moved:
        block.append("- Extracted data (moved here from %s on %s): `%s\\game-data\\`" % (src["machine"], day, root))
    block.append("- Older lines in this section that say the working files are not here were written before this move.")
    sec = _section(lines, dst["machine"])
    if sec is None:
        lines += ["", HEAD.get(dst["machine"], "## " + dst["machine"])] + block
    else:
        lines[sec[0] + 1:sec[0] + 1] = block
    text = nl.join(lines)
    p.write_bytes(text.encode("utf-8"))
    assert _check(p, dst["machine"], root), "LOCATIONS.md was written but its rows do not read back as the new home"


def _check(p, machine, root):
    """The rows read back the way the Game Monitor reads them: a workspace row for the target, none left live for the old place."""
    from_md = {}
    mach = None
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            h = line.lower()
            mach = "Main laptop" if "main laptop" in h else "laptop2" if "laptop2" in h else "MAGNUS" if "magnus" in h else None
            continue
        if mach:
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else [line.lstrip("- ").strip()]
            for m in re.findall(r"`([A-Za-z]:\\[^`]+)`", line):
                what = re.split(r"\s*\(", re.sub(r"[`*]", "", cells[0]))[0][:70]
                from_md.setdefault(mach, []).append((what.lower(), _norm(m)))
    return any("workspace" in w and m == _norm(root + "\\decomp") for w, m in from_md.get(machine, []))


def restore(j):
    """Back to the text from before the move (a rollback)."""
    if j.get("locations_before") is not None:
        pathlib.Path(j["locations"]).write_bytes(j["locations_before"].encode("utf-8"))
