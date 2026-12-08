"""Sends the one XDK kit a game's symbols stage needs to a queue machine that has no disc bucket, from this laptop's kits folder, by the
route the game's disc takes (onboard_remote: one ssh call per step, scp for the files). The Game Monitor's queue calls send() in
gm_srvjob.prepare once the kit checkout, the disc and the machine's settings are there (onboard_machinecfg.send names the machine's kits
folder). With a disc bucket nothing here runs: the symbols stage fetches the kit there itself (onboard_xdklib.fetch_kit).

Which build. The machine's own disc stage reads the game's library table (a .7z is unpacked there, never on this laptop): send() runs it
alone first (autoonboard.py --here --only disc, one bounded ssh call; the job's disc stage then reuses the finished unpack), and its
verdict's number BUILD[console] (the original Xbox: "XDK build", onboard_xbox.xdk_build) is the build wanted. The kit is the one
libselect.Kits.nearest (targets/<target>/tools/libselect.py) puts first among this laptop's kits, for a console whose matcher takes a
neighbour kit (onboard_xdklib.CONSOLE "near"); else that build exactly (xdkfp.build_folder). The choice runs in a child python with only the
target's tools on its path: the Game Monitor's own process may hold another console's libselect and xdkfp under the same names.

What goes. The kit's library folder (xdkfp.lib_dir: <kit>/lib or lib/xbox) into the same place under the machine's kits folder. A file
already there with the same size is not sent again; all of them there is "already there", nothing sent. The Xbox 360 has no row in BUILD:
its disc stage names no build yet, so nothing changes for it (a row and that one number would serve it).

Nearest existing: onboard_machinecfg.py - sets the machine's kits folder but sends no files; onboard_xdklib.fetch_kit - fills it from a
disc bucket by the machine's own AWS role, so a machine with no bucket got no kit (it was copied by hand).
"""
import json
import os
import pathlib
import posixpath
import subprocess
import sys
import time
from types import SimpleNamespace

import onboard_remote
import onboard_xdklib as XL

BUILD = {"xbox": "XDK build"}  # console: the number of its disc verdict that names the game's XDK build
DISC_S = 2100  # the disc stage alone there: onboard_xbox.UNPACK_S (1800) and the reading
SEND_S = 1800
MARK = "ONBOARD-KIT "

PICK = r'''
import json, pathlib, sys
P = json.loads(sys.argv[1])
sys.path.insert(0, P["tools"])
import xdkfp
if P["near"]:
    import libselect
    kits = libselect.Kits(P["root"], None)
    order = kits.nearest(P["build"])
    kit = kits.held[order[0]] if order else None
else:
    kit = xdkfp.build_folder(P["root"], P["build"])
lib = None
if kit is not None:
    lib = xdkfp.lib_dir(kit) if hasattr(xdkfp, "lib_dir") else xdkfp.ci(pathlib.Path(kit) / "lib" / "xbox")
print(json.dumps({"kit": str(kit) if kit else None, "lib": str(lib) if lib else None}))
'''

LIST = r'''
import json, os
P = json.loads(PARAMS)
os.makedirs(P["dir"], exist_ok=True)
print("ONBOARD-KIT " + json.dumps({e.name: e.stat().st_size for e in os.scandir(P["dir"]) if e.is_file()}))
'''


def pick(tool, c, root, build):
    """{"kit": the chosen kit folder here, "lib": its library folder} (None each when no kit fits)."""
    params = {"tools": str(pathlib.Path(tool) / c["target"] / "tools"), "near": c["near"], "root": str(root), "build": build}
    r = subprocess.run([sys.executable, "-I", "-c", PICK, json.dumps(params)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120, creationflags=0x08000000 if os.name == "nt" else 0)
    if r.returncode:
        raise ValueError("choosing the XDK kit failed: " + (r.stderr or r.stdout).strip()[-300:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def listing(host, dest):
    got = onboard_remote._ssh(host, LIST, {"dir": dest}, MARK, 120)
    if "_fail" in got:
        raise ValueError("the XDK kit folder on %s could not be read: %s" % (host, got["_fail"]))
    return got


def build_there(host, kit, rproj, console, name, disc):
    """(the build the machine's disc stage names, None) or (None, why not)."""
    r = onboard_remote.run(host, kit, rproj, ["--only", "disc", "--console", console, "--name", name, "--disc", disc], DISC_S)
    v = (r.get("verdicts") or {}).get("disc") or {}
    build = (v.get("numbers") or {}).get(BUILD[console])
    if v.get("status") != "ok" or not isinstance(build, int):
        return None, "the disc stage on %s named no XDK build (%s)" % (host, r.get("error") or str(v.get("message") or "no verdict")[:200])
    return build, None


def send(host, console, tool, kit, rproj, folders, disc, name, say=print):
    """'' when this console needs no kit sent (or no disc went); else the run log's line naming the kit and what was sent. Raises
    ValueError when the kit's files could not be sent (the job would run without its kit)."""
    c = XL.CONSOLE.get(console)
    if not (c and console in BUILD and disc):
        return ""
    there = (folders or {}).get(c["key"])
    if not there:
        return 'XDK kit not sent: %s has no "%s" folder (its settings were not sent)' % (host, c["key"])
    root, how = XL.kits_folder(SimpleNamespace(console=console, tool=pathlib.Path(tool)))
    if root is None:
        return "XDK kit not sent: " + how
    say("Reading the game's XDK build on %s (its disc stage) ..." % host)
    t0 = time.monotonic()
    build, why = build_there(host, kit, rproj, console, name, disc)
    if why:
        return "XDK kit not sent: " + why
    disc_s = round(time.monotonic() - t0)
    got = pick(tool, c, root, build)
    if not got.get("lib"):
        return "XDK kit not sent: no kit for XDK build %d in %s" % (build, root)
    kdir, lib = pathlib.Path(got["kit"]), pathlib.Path(got["lib"])
    b = int(kdir.name.split(".")[0])
    which = "%d (exact)" % b if b == build else "%d (nearest held for %d)" % (b, build)
    files = sorted(f for f in lib.iterdir() if f.is_file())
    assert files, "%s holds no files, yet libselect/xdkfp took it for a kit" % lib
    size = {f.name: f.stat().st_size for f in files}
    dest = posixpath.join(str(there).replace("\\", "/"), kdir.name, *lib.relative_to(kdir).parts)
    need = [f for f in files if listing(host, dest).get(f.name) != size[f.name]]
    mb = sum(size.values()) / 2**20
    if not need:
        return "XDK kit %s already there on %s: %d files, %.0f MB, not sent again (build %d from its disc stage, %d s)" % (
            which, host, len(files), mb, build, disc_s)
    say("Sending XDK kit %s to %s ..." % (which, host))
    t1 = time.monotonic()
    err = onboard_remote._scp(host, need, dest + "/", SEND_S)
    if err:
        raise ValueError("XDK kit %s could not be sent to %s: %s" % (which, host, err))
    after = listing(host, dest)
    bad = [n for n, s in size.items() if after.get(n) != s]
    if bad:
        raise ValueError("XDK kit %s on %s differs from this laptop's after sending: %s" % (which, host, ", ".join(bad[:5])))
    return "XDK kit %s sent to %s: %d files, %.0f MB in %d s (build %d from its disc stage, %d s)" % (
        which, host, len(need), sum(size[f.name] for f in need) / 2**20, round(time.monotonic() - t1), build, disc_s)
