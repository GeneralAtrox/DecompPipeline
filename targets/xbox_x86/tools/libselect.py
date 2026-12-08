"""Chooses which XDK library files to fingerprint for an original Xbox game, from its XBE library table, and loads them.

A table row is (record name, build), e.g. ("XAPILIB", 4831). For each row the kit is the NEAREST HELD BUILD: the kit
of exactly that build when it is held, else the held build nearest to it (on a tie the older) whose files carry the
name. Every name from a kit that is not the row's own build carries "neighbour kit <kit> for <build>" in its
confidence, since the game's library may differ from it. In the kit, pick() maps the record name to files by what the
files hold (xdkfp.index), not by a fixed file-name rule:
  1 the files whose most frequent record is that name; 2 a file carrying it at all (VOICMAIL is in xvoice.lib);
  3 an LTCG name (D3D8LTCG, XGRAPHCL, XACTENLT: records are cut to 8 characters): the *ltcg.lib file, which holds no
    machine code (role "ltcg", reported), and its plain "twin" (the same source compiled without whole-program
    optimisation; what survives unchanged is matched);
  4 the file whose name is the record's name.
Debug and profile builds (d3d8d.lib, xactengi.lib) are left out while another file fits.
Then, as the linker does, a chosen library's calls to functions that no chosen library defines pull in the kit's file
that defines them ("implied": the table lists only libraries whose record object was linked; xonlines.lib calls into
xnets.lib). Among several files defining a function the one whose name ends like the caller's is taken (xonlines.lib
takes xnets.lib), then the shortest name.

Nearest existing: targets/xbox360_ppc/tools/libselect.py - the same choice for an XEX table (build stamps 2.0.<build>,
lib/xbox folders, stamp kits); it picks the nearest kit only after a stamp search that original Xbox kits do not need,
does not close over calls, and reads the PowerPC fingerprints.
"""
import base64
import collections
import re

import coff
import xdkfp

Fp = collections.namedtuple("Fp", "key name table lib role obj off n code cleared relocs near")


def rows(libs):
    """[(record name, build)] of an XBE library table (xbe.parse's "libs")."""
    return [(lib["name"], int(lib["ver"].split(".")[-1])) for lib in libs]


def is_variant(idx, f):
    """True for a debug or profile build of another file in the kit (xapilibd.lib, d3d8i.lib, xactengid.lib)."""
    m = re.match(r"(.*?)(?:i?d|i)\.lib$", f)
    return bool(m and m.group(1) + ".lib" in idx)


def top(e):
    return max(e["records"], key=e["records"].get) if e["records"] else None


def pick(idx, record, chosen=()):
    """[(file, role)] for a table name in one kit (the module docstring's ways 1-4)."""
    def keep(files):
        kept = [f for f in files if not is_variant(idx, f)] or files
        return sorted(kept, key=lambda f: (f not in chosen, idx[f]["size"]))[:1]

    own = keep([f for f, e in idx.items() if top(e) == record])
    if own:
        return [(own[0], "plain")]
    carry = keep([f for f, e in idx.items() if record in e["records"]])
    if carry:
        return [(carry[0], "plain")]
    for suffix in ("LTCG", "LT", "L"):
        base = record[:-len(suffix)]
        if record.endswith(suffix) and len(base) >= 3:
            plain = keep([f for f, e in idx.items() if top(e) == base] or
                         [f for f, e in idx.items() if top(e) and top(e).startswith(base) and "ltcg" not in f])
            ltcg = [p[:-4] + "ltcg.lib" for p in plain if p[:-4] + "ltcg.lib" in idx]
            if ltcg:
                return [(ltcg[0], "ltcg"), (plain[0], "twin")]
    return [(f, "plain") for f in keep([f for f in idx if f[:-4] == record.lower()])]


def _suffix(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


class Kits:
    """The held kits under one folder, with their indexes and fingerprint records loaded on demand."""

    def __init__(self, xdk, fp_dir):
        self.fp_dir, self.held = fp_dir, xdkfp.held(xdk)
        self._idx, self._rec, self._sets = {}, {}, {}

    def idx(self, b):
        if b not in self._idx:
            self._idx[b] = xdkfp.index(self.held[b], self.fp_dir)
        return self._idx[b]

    def rec(self, b, f):
        if (b, f) not in self._rec:
            self._rec[(b, f)] = xdkfp.load(xdkfp.lib_dir(self.held[b]) / self.idx(b)[f]["file"], self.fp_dir)
        return self._rec[(b, f)]

    def sets(self, b, f):
        """(functions the file defines, functions its code calls by name) of one kit file."""
        if (b, f) not in self._sets:
            rec = self.rec(b, f)
            syms = rec["symbols"]
            self._sets[(b, f)] = ({syms[fn[0]] for fn in rec["functions"]},
                                  {syms[r[2]] for fn in rec["functions"] for r in fn[6]
                                   if r[2] >= 0 and r[1] == coff.REL_REL32 and "\t" not in syms[r[2]]})
        return self._sets[(b, f)]

    def nearest(self, build):
        return sorted(self.held, key=lambda b: (b != build, abs(b - build), b))


def choose(table, kits):
    """[lib dict]: per table row and implied file, its kit, file and role (file None: nothing carries the name)."""
    out, chosen = [], collections.defaultdict(set)
    for record, build in table:
        for b in kits.nearest(build):
            files = pick(kits.idx(b), record, chosen[b])
            if files:
                break
        else:
            out.append({"table": record, "build": build, "file": None, "role": "no held kit has a file carrying this name"})
            continue
        for f, role in files:
            if any(o.get("file") == f and o["kit"] == b for o in out):
                continue
            chosen[b].add(f)
            out.append({"table": record, "build": build, "kit": b, "exact": b == build, "file": f, "role": role,
                        "implied": False})
    for b in sorted({o["kit"] for o in out if o.get("file")}):
        idx = kits.idx(b)
        pool = [f for f in idx if "ltcg" not in f and not is_variant(idx, f)]
        have = set()
        while True:
            mine = [o for o in out if o.get("kit") == b and o["role"] != "ltcg"]
            for o in mine:
                have |= kits.sets(b, o["file"])[0]
            want = {}
            for o in mine:
                for name in kits.sets(b, o["file"])[1] - have:
                    want.setdefault(name, o)
            new = {}
            for name, o in want.items():
                cands = [f for f in pool if f not in chosen[b] and name in kits.sets(b, f)[0]]
                if cands:
                    f = max(cands, key=lambda f: (_suffix(f[:-4], o["file"][:-4]), -len(f)))
                    new.setdefault(f, o)
            if not new:
                break
            for f, o in sorted(new.items()):
                chosen[b].add(f)
                out.append({"table": top(idx[f]) or f[:-4].upper(), "build": o["build"], "kit": b, "exact": o["exact"],
                            "file": f, "role": "plain", "implied": True, "by": o["file"]})
    return out


def fingerprints(table, kits, log=print):
    """([Fp], [lib dict]) for an XBE library table: every searchable function of every chosen file."""
    libs, fps = choose(table, kits), []
    for lib in libs:
        if not lib.get("file"):
            log(f"  {lib['table']:9s} {lib['build']}: {lib['role']}")
            continue
        rec, first = kits.rec(lib["kit"], lib["file"]), len(fps)
        near = "" if lib["exact"] else f"neighbour kit {lib['kit']} for {lib['build']}"
        syms = rec["symbols"]
        for sid, obj, off, n, code, cleared, relocs in rec["functions"]:
            if code:
                key = syms[sid]
                fps.append(Fp(key, key.split("\t")[0], lib["table"], rec["library"], lib["role"], rec["objects"][obj], off, n,
                              base64.b64decode(code), cleared,
                              [(o, t, coff.SELF if s == -2 else None if s < 0 else syms[s], a) for o, t, s, a in relocs],
                              near))
        lib.update({"members": rec["members"], "functions": len(rec["functions"]), "searched": len(fps) - first,
                    "skipped": rec["skipped"], "code_bytes": rec["code_bytes"], "first": first, "last": len(fps)})
        log(f"  {lib['table']:9s} {lib['kit']}/{rec['library']}: {len(rec['functions'])} functions, {lib['searched']} searched"
            f" [{lib['role']}{', implied by ' + lib['by'] if lib['implied'] else ''}{', ' + near if near else ''}]")
    return fps, libs
