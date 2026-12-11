"""Game Monitor: a machine he added may carry a "disc bucket" (bucket name + key prefix, machines.json, no keys: the server's own AWS role
gives the access). When it does, the queue's "send the disc" step makes the SERVER download the disc straight from the bucket instead
of this laptop sending it over ssh (gm_srvjob.prepare calls fetch() before the kit sync; the sync then finds the files there by size
and sends none). This laptop never calls AWS: it maps the disc's path under Integrations\\DreamCast to the key
<prefix>/<same relative path>, sends the commands, and the server answers "not in the bucket" when the disc is not there, then the
disc goes from this laptop as before. Every other fault (no role, access denied, no room, a file that differs from this laptop's copy)
falls back the same way, with the reason said.

Which way a disc went is said plainly and kept: "fetched from the bucket in N s" / "sent from this laptop in N s" / "already on the
server" (finish(), sentence()); it goes in the run's record (disc_way) and in <game folder>\\.work\\gm-runs\\disc_way.json there, which
tools/run_timing.py puts into the run's timing record.

A disc kept as a .7z in the bucket (the laptop's own copy is a .cue/.gdi) is unpacked on the server with 7-Zip. When this laptop's disc is
itself an archive ("Add several games" queues a packed disc as it is for a machine with a bucket), the server fetches that archive,
checks its size and SHA-256 against this laptop's (archive_sha: computed once, cached beside the queue data), unpacks it and the run
reads the sheet it holds; the laptop never unpacks it.

GM_CLOUD_DRYRUN=1 (and the command line's `plan`): nothing is sent; the exact ssh call and every aws command are printed.
Usage: py -3.12 gm_bucket.py plan --bucket B [--prefix dreamcast] [--region R] --disc "<disc .cue/.gdi path under Integrations\\DreamCast>"

Nearest existing: gm_cloud.py (the aws CLI run from this laptop on his press, dry-run switch) - this laptop makes no AWS call at all, the
server does; onboard_remote.sync (sends the disc over scp) is still the fallback and is reused for the file list and for the copy.
"""
import argparse
import base64
import gzip
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_hosts  # noqa: E402
import gm_bucketrun  # noqa: E402
import gm_srvcons  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[2] / "AutoOnboard"))
from remote_os import rjoin  # noqa: E402  (a folder on the server joined on its own separator: Windows text as before, Linux "/")

BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
PREFIX = re.compile(r"[A-Za-z0-9._ /-]{0,120}")
AO = Path(__file__).resolve().parents[2] / "AutoOnboard"
FETCH_S = 3600  # the whole fetch ends within this (the server's own steps are bounded inside it)
STATUS_WAIT = 40  # seconds one STATUS call may wait on the server for a change
ARCHIVES = (".7z",)
SHEETS = {f: q["sheets"] for f, q in gm_srvcons.QUEUE.items()}  # Integrations folder -> a disc's own files (a 360 archive: its .iso; an Arcade package has no suffix, plan "stfs")
ARC = "<work>\\arc.7z"  # placeholder in an aws argument: where the archive goes in the server's fetch folder (fetch() puts its real path in)


def dry():
    import gm_cloud
    return gm_cloud.dry()


def settings(name, bucket, prefix):
    """His disc bucket for a machine he added (Server settings). A blank bucket takes it off. The plain line."""
    bucket, prefix = str(bucket or "").strip(), str(prefix or "").strip().strip("/")
    if not gm_hosts.is_added(name):
        raise ValueError("Only a machine you added can have a disc bucket.")
    if not bucket:
        gm_hosts.update(name, disc_bucket=None, disc_prefix=None)
        return "No disc bucket: discs are sent from this laptop."
    if not BUCKET.fullmatch(bucket):
        raise ValueError("The bucket name looks like phangrade-discs-123456789012 (lower case letters, digits, dots and dashes).")
    if not PREFIX.fullmatch(prefix) or ".." in prefix:
        raise ValueError("The prefix is a folder name in the bucket, for example dreamcast (letters, digits, spaces and . _ - /).")
    gm_hosts.update(name, disc_bucket=bucket, disc_prefix=prefix or None)
    return "Saved. When %s has a game's disc under %s, the server downloads it from the bucket; otherwise it is sent from this laptop." % (
        bucket, (prefix + "/") if prefix else "the top")


def root():
    import gm_data
    return Path(gm_data.INTEG) / "DreamCast"


def console_root(disc, rootdir=None):
    """The Integrations folder of the console this disc is under (DreamCast, Xbox360), else the Dreamcast one (plan then says the disc is not under it)."""
    import gm_data
    d = Path(disc).resolve()
    for name in SHEETS:
        top = (Path(gm_data.INTEG) / name).resolve()
        if not rootdir and (d == top or top in d.parents):
            return top
    return Path(rootdir) if rootdir else root()


def key_pre(prefix, top):
    """The key's leading folders: his prefix as it is for the Dreamcast; for another console the prefix without its trailing 'dreamcast',
    then the console's folder in lower case (prefix 'dreamcast' -> xbox360/<same relative path>)."""
    if Path(top).name == "DreamCast":
        return [prefix] if prefix else []
    head = prefix.split("/")
    head = head[:-1] if head[-1].lower() == "dreamcast" else head
    return [x for x in ["/".join(head).strip("/"), Path(top).name.lower()] if x]


def _files(project, disc):
    sys.path.insert(0, str(AO))
    import onboard_remote
    return onboard_remote.disc_files(project, disc, SHEETS[console_root(disc).name])


def _aws(*a, region=""):
    return ["aws", *a] + (["--region", region] if region else [])


def plan(bucket, prefix, region, disc, files, dest, rootdir=None, listed=None):
    """{ls, folder_key, expect, cp, archives, sheet, sheet_sha256, dest}: every aws command as the list of arguments the server runs.
    ValueError when the disc is not under Integrations\\DreamCast. listed {name: size}: a disc only in the bucket (no copy here), its sizes
    from the server's last listing and no SHA-256 to check against."""
    d = Path(disc).resolve()
    top = console_root(disc, rootdir)
    try:
        rel = d.relative_to(Path(top).resolve()).parts
    except ValueError:
        raise ValueError("the disc is not under %s, so there is no place for it in the bucket" % " or ".join("Integrations\\" + f for f in SHEETS)) from None
    pre = key_pre(prefix, top)
    folder = rel[:-1]
    fkey = "/".join(pre + list(folder)) + "/"
    dest = dest.rstrip("\\/")
    expect = [{"name": f.name, "size": listed[f.name] if listed else f.stat().st_size} for f in files]
    cp = [{"name": e["name"], "size": e["size"], "argv": _aws("s3", "cp", "s3://%s/%s%s" % (bucket, fkey, e["name"]), rjoin(dest, e["name"]), "--only-show-errors", region=region)} for e in expect]
    archives, packed = [], len(files) == 1 and files[0].suffix.lower() in ARCHIVES
    if packed:  # this laptop holds only the .7z: the server fetches it, checks size and SHA-256 and unpacks it (gm_bucketrun FETCH)
        expect = expect[:1]
        cp[0]["argv"][cp[0]["argv"].index(rjoin(dest, expect[0]["name"]))] = ARC
    elif folder:  # the laptop has a sheet: the bucket may keep the same disc as one .7z beside its folder, or inside it
        name = folder[-1] + ".7z"
        for k in ("/".join(pre + list(folder[:-1]) + [name]), "/".join(pre + list(folder) + [name])):
            archives.append({"key": k, "head": _aws("s3api", "head-object", "--bucket", bucket, "--key", k, "--query", "ContentLength", "--output", "text", region=region),
                             "cp": _aws("s3", "cp", "s3://%s/%s" % (bucket, k), ARC, "--only-show-errors", region=region)})
    sheets = SHEETS.get(Path(top).name, SHEETS["DreamCast"])
    sheet = files[0] if files and files[0].suffix.lower() in (".cue", ".gdi") else None  # a .iso is checked by its size (no 8 GB read here)
    return {"ls": _aws("s3api", "list-objects-v2", "--bucket", bucket, "--prefix", fkey, "--delimiter", "/", "--query", "Contents[].[Key,Size]", "--output", "json", region=region),
            "folder_key": fkey, "expect": expect, "cp": cp[:1] if packed else cp, "archives": archives,
            "sheet": sheet.name if sheet else None, "sheet_sha256": hashlib.sha256(sheet.read_bytes()).hexdigest() if sheet and not listed else None, "dest": dest,
            "sheets": list(sheets), "stfs": bool(gm_srvcons.QUEUE.get(Path(top).name, {}).get("magic")), "unpack": packed, "archive_sha256": archive_sha(files[0]) if packed and not listed else None}


LISTS = "bucket-%s.json"  # GM_DATA/srvqueue/: the server's last listing of his bucket, kept while the server is off


def listing(machine):
    """At the server's check (gm_hostjobs.check): the bucket's [key, size] under his prefix, listed by the server (its role reads it), kept
    with its time. A failure keeps the last list. None when the machine has no bucket."""
    m = gm_hosts.get(machine) or {}
    if not m.get("disc_bucket") or dry():
        return None
    import gm_remote
    pre = (m.get("disc_prefix") or "").strip("/")
    objs = []
    for p in gm_srvcons.prefixes(pre):  # one listing per console the queue takes (dreamcast/, xbox360/)
        argv = _aws("s3api", "list-objects-v2", "--bucket", m["disc_bucket"], "--prefix", p, "--query", "Contents[].[Key,Size]",
                    "--output", "json", region=m.get("aws_region") or "")
        r = gm_remote.ssh(gm_hosts.host_of(machine), gm_bucketrun.LIST, {"argv": argv}, 300)
        if "_fail" in r or r.get("error"):
            return None
        objs += [[k, int(s)] for k, s in r.get("objects") or []]
    d = {"at": time.time(), "bucket": m["disc_bucket"], "prefix": pre, "objects": objs}
    f = gm_hosts.DATA / "srvqueue" / (LISTS % machine)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(f) + ".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(f)
    return d


def listed(machine):
    """The last listing kept for this machine ({at, bucket, prefix, objects}), or None (never listed, or the bucket changed since)."""
    m = gm_hosts.get(machine) or {}
    try:
        d = json.loads((gm_hosts.DATA / "srvqueue" / (LISTS % machine)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if m.get("disc_bucket") == d.get("bucket") and (m.get("disc_prefix") or "").strip("/") == d.get("prefix") else None


def in_bucket(machine, disc):
    """(files, {name: size}) for a disc with no copy here, from the server's last listing of its folder in the bucket; None when absent.
    The sheet (.gdi before .cue) comes first; a .7z key is the one file."""
    d = listed(machine)
    if not d:
        return None
    try:
        top = console_root(disc)
        rel = Path(disc).resolve().relative_to(top.resolve()).as_posix()
    except ValueError:
        return None
    key = "/".join(key_pre(d["prefix"], top) + [rel])
    folder = key.rsplit("/", 1)[0] + "/"
    sizes = {k[len(folder):]: s for k, s in d["objects"] if k.startswith(folder) and "/" not in k[len(folder):]}
    if Path(rel).name not in sizes:
        return None
    if packed(disc):
        return [Path(Path(rel).name)], sizes
    names = sorted(sizes, key=lambda n: (n != Path(rel).name, n.lower()))
    return [Path(n) for n in names], sizes


def archive_sha(path):
    """The SHA-256 of this laptop's packed disc, computed once and kept beside the queue data (GM_DATA/srvqueue/archive_sha256.json),
    keyed by path, size and time: the laptop keeps no unpacked copy to check the server's against."""
    p = Path(path)
    st = p.stat()
    key, f = "%s|%d|%d" % (str(p.resolve()).lower(), st.st_size, int(st.st_mtime)), gm_hosts.DATA / "srvqueue" / "archive_sha256.json"
    try:
        known = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    if key not in known:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
        known[key] = h.hexdigest()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(f) + ".tmp")
        tmp.write_text(json.dumps(known, indent=1), encoding="utf-8")
        tmp.replace(f)
    return known[key]


def packed(disc):
    return bool(disc) and str(disc).lower().endswith(ARCHIVES)


def show(p, host="<server>"):
    """The exact remote commands, for review (dry run)."""
    q = subprocess.list2cmdline
    print("ssh %s py -3.12 -I -   (stdin: LAUNCH, then fetch.py (+ aws_cli_setup.ps1 on Windows) + plan.json written to <game folder>\\.work\\fetch, started detached; STATUS polled)" % host)
    print("  no shell on the server: each line below is one program started with exactly these arguments")
    print("  [list]    " + q(p["ls"]))
    for c in p["cp"]:
        print("  [file]    " + q(c["argv"]))
    for a in p["archives"]:
        print("  [archive] " + q(a["head"]))
        print("  [archive] " + q(a["cp"]).replace(ARC, rjoin(p["dest"], ".work", "fetch", "arc.7z")) + "   then: 7z x -y -o<work>\\x <work>\\arc.7z, the listed files moved into " + p["dest"])
    if p.get("unpack"):
        print("  [verify]  the archive: %d bytes, SHA-256 %s; then 7z x on the server, the sheet's folder moved into %s" % (p["expect"][0]["size"], p["archive_sha256"], p["dest"]))
        return
    print("  [verify]  %d files, %d bytes, SHA-256 of %s = %s" % (len(p["expect"]), sum(e["size"] for e in p["expect"]), p["sheet"], p["sheet_sha256"]))


def _blobs(machine):
    """fetch.py, and on a Windows server aws_cli_setup.ps1 (a Linux server never runs it: machine_setup.sh installs aws there)."""
    pack = lambda t: base64.b64encode(gzip.compress(t.encode("utf-8"), 9)).decode("ascii")
    b = {"fetch.py": pack(gm_bucketrun.FETCH)}
    if gm_hosts.os_of(machine) != "linux":
        b["aws_cli_setup.ps1"] = pack((AO / "aws_cli_setup.ps1").read_text(encoding="utf-8"))
    return b


def plain(err):
    low = (err or "").lower()
    if "accessdenied" in low or "403" in low or "forbidden" in low:
        return "the server's AWS role may not read that bucket"
    if "unable to locate credentials" in low or "nocredentials" in low:
        return "the server has no AWS role attached"
    if "nosuchbucket" in low:
        return "the bucket does not exist"
    return (err or "no reason given")[-200:]


def fetch(machine, disc, project, rproj, say=lambda t: None):
    """The way the disc goes: {"way": "bucket", seconds, files, bytes, source} when the server fetched it and it matched this laptop's copy,
    else {"way": "laptop", "why": ""} (the caller sends it). ValueError when the server cannot be followed."""
    m = gm_hosts.get(machine) or {}
    if not m.get("disc_bucket") or not disc:
        return {"way": "laptop", "why": ""}
    only = None if Path(disc).exists() else in_bucket(machine, disc)  # no copy here: the server's last listing of the bucket
    try:
        files = only[0] if only else _files(project, disc)
        p = plan(m["disc_bucket"], m.get("disc_prefix") or "", m.get("aws_region") or "", disc, files, rproj, listed=only and only[1])
    except (ValueError, LookupError, OSError) as e:
        return {"way": "laptop", "why": str(e)}
    host = gm_hosts.host_of(machine)
    if dry():
        print("DRY RUN, not sent:", flush=True)
        show(p, host)
        return {"way": "bucket", "seconds": 0, "files": len(p["expect"]), "bytes": sum(e["size"] for e in p["expect"]), "source": "dry run"}
    import gm_remote
    d = rjoin(rproj, ".work", "fetch")
    for argv in [a["cp"] for a in p["archives"]] + [c["argv"] for c in p["cp"]]:
        if ARC in argv:
            argv[argv.index(ARC)] = rjoin(d, "arc.7z")
    r = gm_remote.ssh(host, gm_bucketrun.LAUNCH, {"dir": d, "blobs": _blobs(machine), "plan": p}, 120)
    if "_fail" in r or r.get("error"):
        raise ValueError(r.get("_fail") or r["error"])
    t0, fails, last = time.time(), 0, None
    while time.time() - t0 < FETCH_S:
        s = gm_remote.ssh(host, gm_bucketrun.STATUS, {"dir": d, "wait": STATUS_WAIT, "last": last}, STATUS_WAIT + 60)  # the server waits for news, so no sleep here
        if "_fail" in s:
            time.sleep(2)
            fails += 1
            if fails >= 6:
                raise ValueError("lost touch with %s while it fetched the disc (it carries on there; press the step again): %s" % (machine, s["_fail"]))
            continue
        fails, st = 0, s.get("st") or {}
        state = st.get("state")
        last = [state, st.get("note")]
        if state in ("downloading", "unpacking", "installing", "checking", "verifying"):
            say("The server is fetching the disc from the bucket: %s." % (st.get("note") or state))
        if state in ("done", "not_in_bucket", "mismatch", "error"):
            break
        if s.get("alive") is False and state not in (None, "done"):
            return {"way": "laptop", "why": "the download stopped on the server"}
    else:
        raise ValueError("the bucket fetch on %s took longer than %d minutes" % (machine, FETCH_S // 60))
    if state == "done" and only and not st.get("disc"):
        st["disc"] = rjoin(rproj, p["sheet"])  # its path there: nothing was sent from here to name it
    if state == "done":
        return {"way": "bucket", "seconds": round(st.get("seconds", time.time() - t0)), "files": st.get("files"), "bytes": st.get("bytes"), "source": st.get("source"),
                **({"disc": st["disc"]} if st.get("disc") else {})}  # a packed disc: the sheet it was unpacked to, there
    why = {"not_in_bucket": "this disc is not in the bucket", "mismatch": "the bucket's copy differs from this laptop's (%s)" % "; ".join(st.get("bad") or []),
           "error": plain(st.get("error"))}[state]
    return {"way": "laptop", "why": why}


def finish(way, got):
    """The disc's way with the seconds of a laptop send (onboard_remote.sync's disc_s) or 'already there'. None when this step has no disc."""
    if way is None:
        return None
    if way["way"] == "bucket":
        return way
    ds = (got or {}).get("disc_s")
    return dict(way, seconds=ds) if ds is not None else dict(way, way="present")


def sentence(way):
    if not way:
        return ""
    if way["way"] == "bucket":
        return "Disc: fetched from the bucket in %s s (%s files, %.1f GB%s)." % (way["seconds"], way.get("files"), (way.get("bytes") or 0) / 2**30,
                                                                              ", unpacked from a .7z" if way.get("source") == "archive" else "")
    if way["way"] == "present":
        return "Disc: already on the server." + (" (Bucket not used: %s.)" % way["why"] if way.get("why") else "")
    return "Disc: sent from this laptop in %s s.%s" % (way["seconds"], " The bucket was not used: %s." % way["why"] if way.get("why") else "")


def register(gm_routes, all_):
    gm_routes.POST["/api/cloud/bucket"] = lambda d: dict(all_(), said=settings(str(d.get("name", "")), d.get("bucket"), d.get("prefix")))


def main():
    ap = argparse.ArgumentParser(description="Prints the exact remote commands for fetching one disc from the bucket (nothing is sent).")
    ap.add_argument("cmd", choices=("plan",))
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--prefix", default="dreamcast")
    ap.add_argument("--region", default="")
    ap.add_argument("--disc", required=True)
    ap.add_argument("--root", default="", help="the Dreamcast Integrations folder when this kit copy has no machines.local.json")
    ap.add_argument("--dest", default=r"<Phangrade>\Integrations\DreamCast\<Game>",
                    help="the game folder on the server: a placeholder until it is given")
    a = ap.parse_args()
    try:
        disc = Path(a.disc)
        show(plan(a.bucket, a.prefix.strip("/"), a.region, a.disc, _files(disc.parent, a.disc), a.dest, a.root or None))
    except (ValueError, LookupError, OSError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
