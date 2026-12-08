"""Chooses which XDK library files to fingerprint for a game, from its XEX static-library table, and loads them.

A table row is (record name, build stamp). For each row, in this order (xdkfp.pick maps the record name to the files of
a kit by what the files hold, not by a fixed file-name rule):
  1 the kit of that build number, when held;
  2 "stamp kit": another held kit with a file stamped with that build (kit 20764.6 holds libcmt.lib and libcpmt.lib
    stamped 11886; the game's own kit first, then the kits nearest in build number, at most four are read);
  3 "neighbour kit": the nearest held build whose files carry the name at all. Its matches are marked in the
    confidence column, since the game's library may differ from it.
--force-build B reads every row from kit B only. Every candidate file of a row is fingerprinted and searched; the report
says which of them matched the most code ("won").
The C runtime (LIBCMT) is always searched: when the table has no row for it, one is added with the stamp of LIBCPMT (the
two are built together), else of XAPILIB, else of the first row, and marked "implied".
"""
import collections
import collections.abc
import pathlib
import time

import xdkfp

Fp = collections.namedtuple("Fp", "key name table lib role obj n hn k gh xh relocs near")
CRT = ("LIBCMT", "LIBCMTD")
NEAREST = 3  # kits read besides the game's own when looking for a stamp or a neighbour


def rows_with_crt(table, force_build=None):
    """[(record, stamp, implied)] for the table, with the C runtime added when it has none."""
    rows = [(n, b, False) for n, b in table]
    if not any(n in CRT for n, _ in table):
        stamp = next((b for want in ("LIBCPMT", "XAPILIB") for n, b in table if n == want), table[0][1] if table else None)
        if stamp is None and force_build:
            stamp = int(str(force_build).split(".")[0])
        if stamp is not None:
            rows.append(("LIBCMT", stamp, True))
    return rows


def main_build(table):
    """The XDK build a game was made with: XAPILIB's stamp, else the commonest in its table (None: an empty table)."""
    builds = collections.Counter(b for _, b in table)
    return next((b for n, b in table if n == "XAPILIB"), builds.most_common(1)[0][0] if builds else None)


def choose(record, stamp, xdk, fp_dir, held, main, cache, force_build=None):
    """(folder, [(file, role)], note) for one row; folder None when no file carries the name anywhere searched."""
    def idx(folder):
        if folder.name not in cache:
            cache[folder.name] = xdkfp.index(folder, fp_dir)
        return cache[folder.name]

    if force_build:
        folder = xdkfp.build_folder(xdk, force_build)
        return (folder, xdkfp.pick(idx(folder), record), "") if folder else (None, [], "no XDK folder for this build")
    folder = xdkfp.build_folder(xdk, stamp)
    if folder:
        files = xdkfp.pick(idx(folder), record)
        if files:
            return folder, files, ""
    near = [main] + sorted((b for b in held if b not in (stamp, main)), key=lambda b: abs(b - stamp))[:NEAREST]
    near = [b for b in near if b is not None and b != stamp]
    for b in near:
        files = xdkfp.pick(idx(xdkfp.build_folder(xdk, b)), record, stamp)
        if files:
            return xdkfp.build_folder(xdk, b), files, "stamp kit"
    for b in sorted(near, key=lambda b: abs(b - stamp)):
        files = xdkfp.pick(idx(xdkfp.build_folder(xdk, b)), record)
        if files:
            return xdkfp.build_folder(xdk, b), files, "neighbour kit"
    return None, [], "no XDK folder for this build" if folder is None and not near else "no library file carries this name"


def fingerprints(table, xdk, fp_dir, force_build=None, log=print):
    """([Fp], per-library facts) for a static-library table."""
    xdk = pathlib.Path(xdk)
    held = sorted({int(d.name.split(".")[0]) for d in xdk.iterdir() if d.is_dir() and xdkfp.ci(d / "lib" / "xbox").is_dir()})
    main = main_build(table)
    fps, libs, done, cache = [], [], set(), {}
    for record, stamp, implied in rows_with_crt(table, force_build):
        folder, chosen, note = choose(record, stamp, xdk, fp_dir, held, main, cache, force_build)
        why = "implied" if implied else ""
        if not chosen:
            libs.append({"table": record, "build": stamp, "library": None, "role": note or "no library file carries this name"})
            continue
        for fname, role in chosen:
            if (folder.name, fname) in done:
                continue
            done.add((folder.name, fname))
            t = time.time()
            rec = xdkfp.load(folder / "lib" / "xbox" / fname, fp_dir)
            syms, first = rec["symbols"], len(fps)
            for sid, obj, n, hn, k, gh, xh, _, rels in rec["functions"]:
                if xh:
                    key = syms[sid]
                    fps.append(Fp(key, key.split("\t")[0], record, fname, role, rec["objects"][obj], n, hn, k, gh, xh,
                                  [(i, t_, syms[s] if s >= 0 else None, a) for i, t_, s, a in rels], note == "neighbour kit"))
            libs.append({"table": record, "build": stamp, "folder": folder.name, "library": fname, "role": role,
                         "kit": note or "own kit", "implied": implied, "candidates": len(chosen),
                         "members": rec["members"], "functions": len(rec["functions"]), "searched": len(fps) - first,
                         "skipped": rec["skipped"], "code_bytes": rec["code_bytes"], "first": first, "last": len(fps)})
            log(f"  {record:9s} {folder.name}/{fname}: {len(rec['functions'])} functions ({time.time() - t:.1f} s)"
                f"{' [' + note + ']' if note else ''}{' [implied]' if why else ''}")
    return fps, libs


def mark_winners(libs):
    """Sets lib["won"] on the candidate file of each table row that matched the most code bytes (rows with several files)."""
    rows = collections.defaultdict(list)
    for lib in libs:
        if lib.get("library"):
            rows[(lib["table"], lib["build"])].append(lib)
    for files in rows.values():
        best = max(f["matched_bytes"] for f in files)
        for f in files:
            f["won"] = bool(best) and f["matched_bytes"] == best and f["role"] != "ltcg"
