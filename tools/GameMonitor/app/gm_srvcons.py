"""Game Monitor: the consoles a machine's queue takes, as one table (QUEUE), and what follows from a row of it. "Add several games"
(gm_srvbatch.py), the disc bucket (gm_bucket.py) and the queue's job (gm_srvjob.py) read the console from here instead of naming the
Dreamcast: another console is one more row, once the onboarding tool knows it (onboard_stages.CONSOLES), as the original Xbox is.

A row, keyed by the console's folder under Integrations (the bucket keeps a console under that folder's name in lower case):
  sheets   a disc's own file, the first one preferred (a Dreamcast .gdi lists its tracks; an Xbox 360 game is one .iso)
  aside    a folder of symbol sets that also holds retail discs
  opens    packed discs the tool's own disc stage unpacks on the machine it runs on (onboard_x360pkg.py): never unpacked on this laptop
  magic    a disc file with no suffix, known by its first bytes (an Xbox Live Arcade package)
  loose    a packed disc directly in the console's folder is a game (its project folder is named after it)
  job_env  {name: folder under the console's bucket prefix}: s3:// places the job on the server may fetch from (onboard_xdklib.py: XDK kits)

Nearest existing: gm_srvbatch.py and gm_bucket.rows_for listed Dreamcast discs only, by name; gm_bucket.SHEETS held the suffixes. The
bucket rows moved here from gm_bucket.py (at its 400-line limit) and take the console as an argument.
"""
import os
import re
import time
from pathlib import Path

import gm_hosts

QUEUE = {
    "DreamCast": {"sheets": (".gdi", ".cue"), "aside": "PDBs"},
    "Xbox360": {"sheets": (".iso", ".xex"), "opens": (".7z",), "magic": (b"LIVE", b"PIRS", b"CON "), "loose": True, "job_env": {"DP_XDK_KITS_FROM": "xdk-kits"}},
    "Xbox": {"sheets": (".iso", ".xbe"), "opens": (".7z",), "loose": True, "job_env": {"DP_XBOX_XDK_KITS_FROM": "xdk-kits"}},  # under xbox/
    "GameCube": {"sheets": (".iso", ".gcm", ".rvz", ".wia", ".ciso"), "loose": True},
}


def folder_of(console):
    """The table's key for a console given by its display name ("Xbox 360"), the tool's key ("xbox360") or its Integrations folder, else None."""
    import gm_data
    c = str(console or "").lower().replace(" ", "")
    return next((f for f in QUEUE if c in (f.lower(), gm_data.CONSOLE_NAME.get(f.lower(), "").lower().replace(" ", ""))), None)


def of(console):
    return QUEUE.get(folder_of(console), {})


def opens(console, path):
    """True for a packed disc this console's own disc stage opens on the machine: it goes there as it is."""
    return bool(path) and str(path).lower().endswith(tuple(of(console).get("opens", ())))


def package(console, path):
    """True for a disc file with no suffix that this console knows by its first bytes."""
    magic = of(console).get("magic")
    if not magic or "." in os.path.basename(str(path)):
        return False
    try:
        with open(path, "rb") as fh:
            return fh.read(4) in magic
    except OSError:
        return False


def _top(folder):
    import gm_data
    return Path(gm_data.INTEG) / folder


def prefixes(prefix):
    """Each console's key prefix in his bucket, for the server's listing (his own prefix is the first console's: gm_bucket.key_pre)."""
    import gm_bucket
    out = []
    for f in QUEUE:
        p = "/".join(gm_bucket.key_pre(prefix, _top(f)))
        p = p + "/" if p else ""
        assert p == "" or p.endswith("/"), p  # a folder boundary: "xbox/" never takes "xbox360/" keys, nor the reverse
        if not any(p.startswith(o) for o in out):
            out.append(p)
    return out


def job_env(machine, g):
    """The s3:// places a job of this game may fetch from on a machine with a disc bucket ({} without one): the server's own role reads them."""
    import gm_bucket
    m, f = gm_hosts.get(machine) or {}, folder_of(g.get("console"))
    env = QUEUE.get(f, {}).get("job_env")
    if not env or not m.get("disc_bucket"):
        return {}
    pre = "/".join(gm_bucket.key_pre((m.get("disc_prefix") or "").strip("/"), _top(f)))
    out = {k: "s3://%s/%s%s" % (m["disc_bucket"], pre + "/" if pre else "", sub) for k, sub in env.items()}
    return dict(out, **({"AWS_DEFAULT_REGION": m["aws_region"]} if m.get("aws_region") else {}))


def _dir(top, title):
    return str(top / re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 _-]", "", title)).strip())


def loose_rows(con, rows, row, games, taken):
    """Rows for the packed discs lying directly in the console's folder (QUEUE "loose"): each is a game, its project folder named after it."""
    from gm_srvbatch import SKIP, _title
    q, top = QUEUE[con["folder"]], _top(con["folder"])
    if not q.get("loose"):
        return
    loose_exts = tuple(q.get("opens", ())) or (".7z",)
    try:
        found = sorted((e.path for e in os.scandir(top) if e.is_file() and e.name.lower().endswith(loose_exts)), key=str.lower)
    except OSError:
        return
    for path in found:
        t = _title(Path(path).stem)
        d = _dir(top, t)
        g = next((x for x in games if x["dir"].lower() == d.lower() or x["name"].lower() == t.lower()), None)
        d = g["dir"] if g else d
        if SKIP.search(Path(path).name) or not t or any(r["group"] == d.lower() for r in rows):
            continue
        row("l:" + path.lower(), g["name"] if g else t, path, d, g["id"] if g else None, d.lower())
        rows[-1]["aside"] = not g  # no project yet: its folder is made when it is added


def bucket_rows(con, rows, row, games, taken):
    """Rows for the discs of this console his bucket holds that this laptop has no copy of, from each server's last listing
    (gm_bucket.listed; kept while the server is off, shown "as of" its time). Each goes only to that server. A disc with a copy here
    keeps its own row."""
    import gm_bucket
    import gm_data
    from gm_srvbatch import RETAIL, SKIP, _human, _region, _title
    cat = {gm_data.norm(x["name"]): x for x in __import__("gm_routes").GAMES() if x["console"] == con["name"] and not x.get("dir")}  # catalogue games with no folder here
    q, top = QUEUE[con["folder"]], _top(con["folder"])
    have = {r["path"].lower() for r in rows} | {r["group"] for r in rows}
    others = {f.lower() for f in QUEUE if f != con["folder"]}
    for m in gm_hosts.added_names():
        d = gm_bucket.listed(m)
        if not d:
            continue
        pre = "/".join(gm_bucket.key_pre(d["prefix"], top))
        pre = pre + "/" if pre else ""
        sizes, discs = {}, {}
        for k, s in d["objects"]:
            if not k.startswith(pre):
                continue
            folder, _, name = k[len(pre):].rpartition("/")
            loose_exts = tuple(q.get("opens", ())) or (".7z",)
            if folder.split("/")[0].lower() in others or (not folder and not (q.get("loose") and name.lower().endswith(loose_exts))):
                continue
            key = folder or "/" + name  # a packed disc at the top of the console's prefix is a game by itself
            sizes[key] = sizes.get(key, 0) + s
            if name.lower().endswith(tuple(q["sheets"]) + (".7z",)):
                discs.setdefault(key, []).append(name)
        for key, names in sorted(discs.items(), key=lambda kv: (_region(kv[0]), kv[0].lower())):  # one disc a game: Europe, USA, World, then Japan
            parts, name = ([] if key.startswith("/") else key.split("/")), sorted(names, key=lambda n: (not n.lower().endswith(q["sheets"][0]), n.lower()))[0]
            aside = bool(parts) and bool(q.get("aside")) and parts[0].lower() == q["aside"].lower()
            if SKIP.search(key + " " + name) or any(p.startswith("[") for p in parts) or (aside and not RETAIL.search(key)):
                continue
            path = str(top.joinpath(*parts, name))
            t = _title(Path(name).stem) or (parts[-1] if parts else name)
            gd = _dir(top, _title(parts[1] if aside and len(parts) > 1 else parts[0] if parts else Path(name).stem))
            g = next((x for x in games if x["dir"].lower() == gd.lower() or x["name"].lower() == t.lower()), None)
            cg = None if g else next((cat[k] for k in [gm_data.norm(t)] + [gm_data.norm(p) for p in parts[:2]] if k in cat), None)
            gd = g["dir"] if g else _dir(top, cg["name"]) if cg else gd  # a catalogue game: its folder made here is listed under its catalogue id
            if Path(path).exists() or path.lower() in have or gd.lower() in have or (not (g or cg) and t.lower() in taken):
                continue
            have.add(gd.lower())
            row("s:" + m.lower() + ":" + path.lower(), (g or cg or {}).get("name") or t, path, gd, (g or cg or {}).get("id"), gd.lower())
            r = rows[-1]
            r.update(bucket=m, aside=not (g or cg), packed=name.lower().endswith(".7z"), size=sizes[key], catalogue=bool(cg), mkdir=bool(cg))
            r["size_h"] = "%s, in %s's disc bucket only (list as of %s)" % (_human(r["size"]), m, time.strftime("%d %b %H:%M", time.localtime(d["at"])))
