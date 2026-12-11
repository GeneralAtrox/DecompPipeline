"""Slot copies of the master Ghidra project without superseded database versions (config "ghidra_slot_current_only",
default true in config.json; false copies every file, as before 2026-11-29).

Nearest existing: core/ghidra.py _refresh_copy - its caller, but ghidra.py is at its size cap, so the copy lives here.

A Ghidra file is a folder ~XXXXXXXX.db holding one db.N.gbf per saved version. Ghidra reads only the newest:
db/Database.java scanFiles ("keep current version only": currentVersion is the highest N, and with repair it deletes
the others) and LocalManagedBufferFile's constructor opens bfManager.getBufferFile(getCurrentVersion()). An older one
is left behind only when Windows cannot delete it at save time (still open); the next save's scanFiles(true) removes
it. So a slot copy skips every db.N.gbf below the highest N in its folder: 47.5 MB a slot on Tech Romancer, whose
master held db.3.gbf and db.4.gbf. Nothing else is left out (index, .prp, change and version files are copied).

Built-in check: after the copy, each .db folder of the master must have its newest db.N.gbf in the slot at the same
size. If not, the slot is deleted and copied in full, with an error line on stderr: never a slot run on a broken copy.

Linked database files (config "ghidra_slot_link": default on Linux, off on Windows; true/false forces it): each
db.N.gbf is a hard link to the master's instead of a copy (review round 2, K6: a 64-core server ramping its slots copied
every database serially under the master). Ghidra never writes a version file in place: a save writes db.N+1.gbf and
removes db.N.gbf (Database.scanFiles above), which on a link removes only that folder's name; a slot server opens the
project -readOnly. Everything else (index, .prp, change and lock files Ghidra rewrites at open) is still copied. A link
that fails (another file system) is a copy. Off on Windows: a JVM keeps a version file open without delete sharing, so
the master's save could not remove a version a slot JVM reads.
"""
import os
import pathlib
import re
import shutil
import sys

LOCKS = shutil.ignore_patterns("*.lock", "*.lock~")
_DB = re.compile(r"db\.(\d+)\.gbf$")


def on(cfg):
    return bool((cfg or {}).get("ghidra_slot_current_only", True))


def linked(cfg):
    v = (cfg or {}).get("ghidra_slot_link")
    return os.name != "nt" if v is None else bool(v)


def _link_or_copy(src, dst):
    if _DB.match(os.path.basename(src)):
        try:
            os.link(src, dst)
            return dst
        except OSError:
            pass
    return shutil.copy2(src, dst)


def _versions(names):
    return {n: int(m.group(1)) for n in names if (m := _DB.match(n))}


def _ignore(d, names):
    out = set(LOCKS(d, names))
    if str(d).endswith(".db"):
        v = _versions(names)
        if v:
            top = max(v.values())
            out |= {n for n, k in v.items() if k < top}
    return out


def _check(src, dst):
    """None when every master .db folder's newest version is in the slot at the same size, else what is wrong."""
    src, dst = pathlib.Path(src), pathlib.Path(dst)
    for db in src.rglob("*.db"):
        v = _versions(p.name for p in db.iterdir()) if db.is_dir() else {}
        if not v:
            continue
        name = max(v, key=v.get)
        got = dst / db.relative_to(src) / name
        if not got.is_file() or got.stat().st_size != (db / name).stat().st_size:
            return f"{got} missing or not the master's size"
    return None


def copy(src, dst, cfg=None):
    """shutil.copytree of the master into a slot; with the switch on, without superseded db.N.gbf files."""
    fn = _link_or_copy if linked(cfg) else shutil.copy2
    if not on(cfg):
        shutil.copytree(src, dst, ignore=LOCKS, copy_function=fn)
        return
    shutil.copytree(src, dst, ignore=_ignore, copy_function=fn)
    bad = _check(src, dst)
    if bad:
        print(f"ghidra_slot_current_only: slot copy {dst} failed its check ({bad}); copying it in full",
              file=sys.stderr, flush=True)
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, ignore=LOCKS)


def clone_overlay_base(cfg, dst_dir, dst_name, root):
    """If cfg['overlay_clone'] points at an already-analyzed base workspace whose binary name matches cfg['binary_path'],
    copy its master Ghidra project (.gpr + .rep, newest db versions only) into dst_dir as dst_name and return
    (overlay_file_path, load_address_hex); else None (caller falls back to a full -import)."""
    import json
    clone = cfg.get("overlay_clone")
    if not isinstance(clone, dict):
        return None
    base_ws = pathlib.Path(clone.get("base_workspace") or "")
    ov_file = (pathlib.Path(root) / str(clone.get("overlay_file") or "")).resolve()
    load_addr = str(clone.get("load_address") or "").strip()
    if not (base_ws.is_dir() and (base_ws / "project.json").is_file() and ov_file.is_file() and load_addr):
        return None
    base_cfg = json.loads((base_ws / "project.json").read_text(encoding="utf-8"))
    if pathlib.Path(base_cfg.get("binary", "")).name != cfg["binary_path"].name:
        return None
    base_name = base_cfg.get("ghidra_name")
    from . import paths as _paths
    base_dir = _paths.ghidra_base_for(base_ws, base_cfg) / "ghidra"
    src_gpr, src_rep = base_dir / f"{base_name}.gpr", base_dir / f"{base_name}.rep"
    if not (src_gpr.is_file() and src_rep.is_dir()):
        return None
    dst_dir = pathlib.Path(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst_gpr, dst_rep = dst_dir / f"{dst_name}.gpr", dst_dir / f"{dst_name}.rep"
    shutil.copy2(src_gpr, dst_gpr)
    shutil.copytree(src_rep, dst_rep, ignore=_ignore if on(cfg) else LOCKS)
    return ov_file, load_addr
