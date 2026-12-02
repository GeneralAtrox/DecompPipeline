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
"""
import pathlib
import re
import shutil
import sys

LOCKS = shutil.ignore_patterns("*.lock", "*.lock~")
_DB = re.compile(r"db\.(\d+)\.gbf$")


def on(cfg):
    return bool((cfg or {}).get("ghidra_slot_current_only", True))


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
    if not on(cfg):
        shutil.copytree(src, dst, ignore=LOCKS)
        return
    shutil.copytree(src, dst, ignore=_ignore)
    bad = _check(src, dst)
    if bad:
        print(f"ghidra_slot_current_only: slot copy {dst} failed its check ({bad}); copying it in full",
              file=sys.stderr, flush=True)
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, ignore=LOCKS)
