"""ws_fingerprint.py: a local workspace's state for tools/jobreg.py's job key (matched/, harness/, ledger, project.json).

ws_fingerprint(ws) gives the same value as the os.walk + os.stat walk it replaced in jobreg.py (the same files, order,
relative paths, sizes, mtimes and link handling), so registry keys made before still match. It walks with os.scandir
and takes a regular file's size and mtime from the listing, which on Windows needs no stat call per file: on a
26,941-file GameCube workspace 2.9-4.8 s became about 1.3 s, on every `jobreg.py run/check` naming --project/--ws.
One difference is possible on NTFS: a file changed through another hard link can show its old size and mtime in this
folder's listing until that name is opened, where os.stat read the new ones.

Nearest existing: tools/jobreg.py's own _ws_fingerprint - moved here, since jobreg.py is at its line allowance.
"""
import hashlib
import os
import pathlib


def file_digest(p):
    try:
        return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
    except OSError:
        return "-"


def ws_fingerprint(ws):
    """'<sha256> (N files)' over matched/ and harness/ (relative path, size, mtime), state/ledger.json and project.json."""
    h, n, ws = hashlib.sha256(), 0, pathlib.Path(ws)
    todo = [r for r in (ws / "harness", ws / "matched") if r.is_dir()]  # popped from the end: matched/ first
    while todo:
        try:
            with os.scandir(todo.pop()) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:  # os.walk skips a folder it cannot list
            continue
        dirs = []
        for e in entries:
            try:
                if e.is_dir():  # follows links, as os.walk sorts a link to a folder into its folders
                    dirs.append(e.path)
                    continue
            except OSError:  # os.walk counts an entry it cannot classify as a file
                pass
            try:
                st = e.stat()  # through a link, as os.stat; any other reparse point is stat'ed by path
                st = os.stat(e.path) if getattr(st, "st_reparse_tag", 0) else st
            except OSError:
                continue
            h.update(f"{os.path.relpath(e.path, ws)} {st.st_size} {st.st_mtime_ns}\n".encode())
            n += 1
        todo += [d for d in reversed(dirs) if not os.path.islink(d)]  # a folder's files first, then its subfolders
    for f in ("state/ledger.json", "project.json"):
        h.update(f"{f} {file_digest(ws / f)}\n".encode())
    return f"{h.hexdigest()} ({n} files)"
