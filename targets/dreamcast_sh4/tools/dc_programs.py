"""The SH-4 programs on a Dreamcast disc besides the boot file: which code-like files (gdrom.py scan's rows) are programs,
where each loads, which are Sega's or ACCESS's own system programs (not the game), and whether a symbol file (GNU ld
map or a .sym list) is of the same build as a program.

  python dc_programs.py classify FILE [FILE ...]          load address, kind and evidence of each file
  python dc_programs.py match PROGRAM BASE SYMFILE        the symbol file's match test against PROGRAM at BASE (hex)

Load address (find_base): SH-4 code reaches its callees and globals through absolute addresses in literal pools, so
a program's own function starts are the targets of many of its words. Every RAM word (P0 0x0c..., P1 0x8c..., P2 0xac...,
taken as physical) minus every prologue site (sts.l pr / mov.l r8-r14,@-r15 / add #-n,r15) votes for a base; the 64
best 16-byte windows of votes, rounded to 32-byte boundaries (loads are aligned), are the candidates. Each candidate is
then scored on all the file's words: how many of the words that fall inside the file at that base land where a function
starts, against the share chance gives (a z score). Accepted when z >= MIN_Z, AHEAD times the next candidate's and at
least MIN_HITS words (a large program), or z >= 6 and 2.5 times the next with 8 words (a small overlay); else the file
has no load address the kit can trust (a palette, a table, position-independent code or too little code to tell):
reported, never loaded. No wrong base passed on the files below; 18 of the 28 files of Spawn's overlay folder (1-12 KB) stay
unplaced (their best base is right but the evidence is thin). The link form (P0 or P1) is the form
most of its words use: Every program gets project.json "seed_functions" as for a boot file. Measured on Spawn's overlays, whose
addresses were found by hand (GGAM 8c558000, EFFMAIN 8c8e0000, SSTCH01 8c9c8000) and on boot files (8c010000).

System programs (SYSTEM): a program carrying one of these marks is Sega's or ACCESS's own, shipped on many discs: the
DreamPassport browser (2_DP.BIN), its loader (SG_DPLDR.BIN, MAIGO.BIN), ACCESS's ASK input libraries. Console-wide, not
one game's: Power Stone 2's 2_DP.BIN shares 5 of 1ST_READ's 756 4 KB blocks and none of its game strings (2026-12-04).

Symbol match (match): the share of a set's code symbols inside the program whose first instruction is a prologue word
(sts.l pr, mov.l r8-r14,@-r15, add #-n,r15) at the symbol's own address, against the same share one or two instructions
earlier and 0x20 to 0x10000 bytes away. Crazy Taxi's t.sym on its own t.bin (loaded at 8c020000): 54% at the address,
0% one instruction early, 3-4% far shifts: a match. NFL 2K's MAIN.MAP on the later MAIN.BIN in PDBs: 8% at the address,
9% at +-0x20: refused. (.work/nfl2k-check/RESULT.md measured the disc's MAIN.BIN at 3,065 of 5,215 with a looser test.) A set is applied only when it matches; otherwise the sentence says why it was refused.

Header-named overlays (header_base): code a game loads into a shared slot (Sonic Adventure 2: 60 files at 0x8c500000,
7 at 0x8c9c0000, each one of its stages, bosses or menus) often starts with its name, 8 ASCII bytes, then the addresses of
its entry functions. Those words place it: the base is the 64 KB boundary below the lowest of them, every one must land
past the 0x20-byte header and inside the file at that base, and one at least on a function start. A file find_base
cannot place (too few words) is placed this way; classify() records "header" (the name) and the evidence.

Nearest existing: gdrom.py scan - scores each file and checks only the boot base 0x8c010000 (P0 or P1), so an overlay
at another address shows no pointers and a DreamPassport browser looks like a second game; overlay_image.py builds an
image once the address is known, and finds none.
"""
import pathlib
import re
import struct
import sys

import numpy as np

LOAD, RAM_LO, RAM_HI = 0x8C010000, 0x0C000000, 0x0D000000  # physical main RAM: 16 MB
MIN_HITS, MIN_Z, AHEAD, SAMPLE, SPREAD, ALIGN = 12, 10.0, 1.25, 4000, 14, 32
SYSTEM = ((rb"DreamPassport", "Sega's DreamPassport web browser"), (rb"Avefront", "ACCESS's web browser engine"),
          (rb"MAIGO  Ver\.", "Sega's DreamPassport loader (MAIGO)"), (rb"ASK Copyright \(C\) ACCESS", "ACCESS's ASK input library"))
MATCH_MIN, MATCH_AHEAD, MATCH_N = 0.3, 2.0, 20
SHIFTS = (-2, -4, 0x20, -0x20, 0x40, -0x40, 0x1000, -0x1000, 0x10000, -0x10000)  # +2..+6 land on the same prologue: not told apart


def words16(data):
    return np.frombuffer(data[:len(data) // 2 * 2], dtype="<u2")


def prologue_words(w):
    """bool per 16-bit word: sts.l pr,@-r15; mov.l rN,@-r15 (r8..r14); add #-n,r15."""
    push = ((w & 0xFF0F) == 0x2F06) & (((w >> 4) & 0xF) >= 8)
    return (w == 0x4F22) | push | ((w >= 0x7F80) & (w <= 0x7FFF))


def starts(data):
    """bool per 2-byte offset: a prologue word in the four instructions from there (a function's first lines)."""
    p = prologue_words(words16(data))
    out = p.copy()
    for k in (1, 2, 3):
        out[:-k] |= p[k:]
    return out


def ram_words(data):
    """(physical addresses of the aligned 32-bit words that point into main RAM, how many are P0)."""
    v = np.frombuffer(data[:len(data) // 4 * 4], dtype="<u4")
    phys = v & 0x1FFFFFFF
    keep = (phys >= RAM_LO) & (phys < RAM_HI) & ((v >> 29) <= 5)
    return phys[keep].astype(np.int64), int(((v >> 29) == 0)[keep].sum())


def find_base(data):
    """{"base": P1 load address or None, "z", "hits", "of", "runner_up", "form": "P0"|"P1", "why"} for one file's bytes."""
    none = {"base": None, "z": 0.0, "hits": 0, "of": 0, "runner_up": 0.0, "form": ""}
    if len(data) > RAM_HI - RAM_LO - 0x10000:
        return {**none, "why": "larger than main RAM"}
    ptr, p0 = ram_words(data)
    w = words16(data)
    sites = np.flatnonzero((w == 0x4F22) | ((w & 0xFF0F) == 0x2F06) & (((w >> 4) & 0xF) >= 8)).astype(np.int64) * 2
    if len(ptr) < MIN_HITS or len(sites) < MIN_HITS:
        return {**none, "why": f"too few RAM words ({len(ptr)}) or prologues ({len(sites)})"}
    rng = np.random.default_rng(1)
    ptr = np.unique(ptr)
    ps = ptr if len(ptr) <= SAMPLE else rng.choice(ptr, SAMPLE, replace=False)
    ss = sites if len(sites) <= SAMPLE else rng.choice(sites, SAMPLE, replace=False)
    d = (ps[:, None] - ss[None, :]).ravel()
    d = d[(d >= RAM_LO) & (d + len(data) <= RAM_HI) & (d % 2 == 0)]
    if not len(d):
        return {**none, "why": "no base fits in RAM"}
    vals, cnt = np.unique(d, return_counts=True)
    # A function's first push may be its 1st..8th instruction, so its votes spread over base-14..base: the 64 best
    # 16-byte windows name the candidates, each rounded to the ALIGN boundaries around it.
    cum = np.concatenate(([0], np.cumsum(cnt)))
    score = cum[np.arange(1, len(vals) + 1)] - cum[np.searchsorted(vals, vals - SPREAD)]
    top = vals[np.argsort(-score)[:64]] // ALIGN * ALIGN
    cand = np.unique(np.concatenate([top, top + ALIGN]))
    st = starts(data)
    dens, res = float(st.mean()), []
    for b in cand:
        o = ptr - b
        o = o[(o >= 0) & (o < 2 * len(st)) & (o % 2 == 0)] // 2
        hits, exp = int(st[o].sum()), len(o) * float(st.mean())
        res.append(((hits - exp) / max(exp ** 0.5, 1.0), hits, len(o), int(b)))
    res.sort(reverse=True)
    z, hits, of, best = res[0]
    second = res[1][0] if len(res) > 1 else 0.0
    out = {"base": None, "z": round(z, 1), "hits": hits, "of": of, "runner_up": round(second, 1),
           "form": "P0" if p0 > (len(ptr) - p0) else "P1"}
    clear = z >= MIN_Z and z >= AHEAD * second and hits >= MIN_HITS  # a large program: many references
    small = z >= 6 and z >= 2.5 * second and hits >= 8  # a small overlay: fewer, but far ahead of any other base
    if not (clear or small):
        return {**out, "why": f"no clear load address (best {best | 0x80000000:08x}: z {z:.1f}, {hits} of {of} words "
                              f"there start a function; next z {second:.1f}; density {dens:.2f})"}
    return {**out, "base": best | 0x80000000, "why": ""}


HEADER_NAME = re.compile(rb"[A-Z0-9_][A-Z0-9_ -]{1,7}")
HEADER_LEN, HEADER_ALIGN = 0x20, 0x10000


def header_base(data):
    """{"base", "name", "why"} of a header-named overlay (module notes), or None."""
    if len(data) < 2 * HEADER_LEN or not HEADER_NAME.fullmatch(data[:8]):
        return None
    words = struct.unpack_from("<6I", data, 8)
    ptr = [w & 0x1FFFFFFF for w in words if w >> 29 in (0, 4, 5) and RAM_LO <= w & 0x1FFFFFFF < RAM_HI]
    if not ptr:
        return None
    b = min(ptr) // HEADER_ALIGN * HEADER_ALIGN
    if not all(b + HEADER_LEN <= q < b + len(data) and q % 2 == 0 for q in ptr):
        return None
    st = starts(data)
    on = sum(1 for q in ptr if st[(q - b) // 2])
    if not on:
        return None
    name = data[:8].decode("ascii").rstrip()
    return {"base": b | 0x80000000, "name": name,
            "why": f"header-named \"{name}\": {len(ptr)} entry address(es) past its header at {b | 0x80000000:08x}, "
                   f"{on} on a function start"}


def system_mark(data):
    """The plain name of the system program data is, or None."""
    for pat, what in SYSTEM:
        if re.search(pat, data):
            return what
    return None


def classify(data, boot_len=None):
    """find_base (or header_base when it finds none) plus "kind": system | program (loads at 0x8c010000, replacing the boot file) | overlay (elsewhere,
    beside the boot file) | overlaps (inside the boot file's bytes) | unplaced (no load address)."""
    r, h = find_base(data), header_base(data)
    if h and r["base"] in (None, h["base"]):  # the header names the base, or confirms find_base's
        r.update(base=h["base"], header=h["name"], evidence=h["why"], why="")
    r["system"] = system_mark(data)
    if r["system"]:
        r["kind"] = "system"
    elif r["base"] is None:
        r["kind"] = "unplaced"
    elif r["base"] == LOAD:
        r["kind"] = "program"
    elif boot_len is not None and r["base"] < LOAD + boot_len:
        r["kind"] = "overlaps"
    else:
        r["kind"] = "overlay"
    return r


PACKED = (".PRS",)  # Sega's PRS compression (prs.py): code the game decompresses into RAM before it runs it
PACKED_MAX = 8 << 20
HEAD_PROLOGUES = 6  # prologue words in a packed file's first 4 KB that make it worth decompressing whole


def packed_survey(disc, files, boot_len):
    """Entries for the disc's PRS files that hold SH-4 code (their decompressed bytes classified as any other file, with
    "packed": "prs", "unpacked": size): a file whose first 4 KB names a header-named overlay or holds HEAD_PROLOGUES
    prologue words is decompressed whole. Textures, models and sound decompress to no code and are left out."""
    out = []
    import prs
    for path, lba, size in files:
        if not path.upper().endswith(PACKED) or size > PACKED_MAX:
            continue
        raw = disc.read(lba, size)
        head = prs.head(raw)
        if head is None or not (HEADER_NAME.fullmatch(head[:8]) or
                                int(prologue_words(words16(head)).sum()) >= HEAD_PROLOGUES):
            continue
        data = prs.try_decompress(raw)
        if data is None:
            continue
        c = classify(data, boot_len)
        if c["base"] is None:
            continue
        out.append({"path": path, "size": size, "kind": c["kind"], "base": f"{c['base']:08x}", "form": c["form"],
                    "z": c["z"], "hits": c["hits"], "why": c["why"], "system": c["system"], "packed": "prs",
                    "unpacked": len(data), **({"header": c["header"], "evidence": c["evidence"]} if c.get("header") else {})})
    return out


def unpack(e, raw):
    """A survey entry's bytes as the game has them in RAM: decompressed when the disc keeps them packed."""
    if e.get("packed") == "prs":
        import prs
        return prs.decompress(raw)
    return raw


# -------------------------------------------------------------------------------------------------- symbol files
CODE_SECTIONS = (".boot", ".vector", ".bootstrap")


def read_symbols(path):
    """[(P1 address, name)] of a symbol file's code symbols: a GNU ld map (symbols listed under an input section whose
    name holds "text", or .boot/.vector/.bootstrap) or a .sym list ("ADDR TYPE NAME", type E = code). [] for others."""
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    out, sec = [], None
    sym_re = re.compile(r"^([0-9a-fA-F]{8}) ([A-Za-z]) (\S+)\s*$")
    if sum(1 for ln in text[:200] if sym_re.match(ln)) > 50:
        for ln in text:
            m = sym_re.match(ln)
            if m and m.group(2) == "E":
                out.append((int(m.group(1), 16) & 0x1FFFFFFF | 0x80000000, m.group(3)))
        return out
    pend = None
    for ln in text:
        m = re.match(r"^ (\.\S+)\s*$", ln)
        if m:
            pend = m.group(1)
            continue
        m = re.match(r"^ ?(\.\S+)?\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+\S", ln)
        if m and (m.group(1) or pend):
            sec, pend = m.group(1) or pend, None
            continue
        pend = None
        m = re.match(r"^\s+0x([0-9a-fA-F]+)\s+([A-Za-z_.$][\w.$@]*)\s*$", ln)
        if m and sec and ("text" in sec or sec in CODE_SECTIONS):
            out.append((int(m.group(1), 16) & 0x1FFFFFFF | 0x80000000, m.group(2)))
    return sorted(set(out))


def match(data, base, syms):
    """{"ok", "in", "of", "rate", "best_shift", "best_rate", "sentence"}: the symbol set's match test against a program."""
    st = prologue_words(words16(data))
    offs = np.array([a - base for a, _ in syms if base <= a < base + len(data) and a % 2 == 0], dtype=np.int64)

    def rate(shift):
        o = offs + shift
        o = o[(o >= 0) & (o < len(data))] // 2
        return float(st[o].mean()) if len(o) else 0.0
    r0 = rate(0)
    sh = {s: rate(s) for s in SHIFTS}
    bs = max(sh, key=sh.get)
    inside = len(offs) / max(len(syms), 1)
    ok = (len(offs) >= MATCH_N and inside >= 0.5 and r0 >= MATCH_MIN and r0 >= MATCH_AHEAD * max(sh[bs], 0.01)
          and r0 >= rate(2))
    if ok:
        why = (f"matches: {r0:.0%} of its {len(offs)} code symbols start a function at their address "
               f"(best other shift {bs:+#x}: {sh[bs]:.0%})")
    elif len(offs) < MATCH_N or inside < 0.5:
        why = (f"refused: only {len(offs)} of its {len(syms)} code symbols fall inside the program "
               f"({base:08x}-{base + len(data):08x}): it describes another program")
    elif sh[bs] > r0:
        why = (f"refused: a different build: {r0:.0%} of its {len(offs)} code symbols start a function at their address, "
               f"{sh[bs]:.0%} at shift {bs:+#x}")
    else:
        why = (f"refused: a different build: only {r0:.0%} of its {len(offs)} code symbols start a function at their "
               f"address (a match is {MATCH_MIN:.0%} or more, {MATCH_AHEAD:.0f}x any shift's {sh[bs]:.0%})")
    return {"ok": ok, "in": len(offs), "of": len(syms), "rate": round(r0, 3), "best_shift": bs,
            "best_rate": round(sh[bs], 3), "sentence": why}


def main(argv):
    if len(argv) >= 3 and argv[1] == "classify":
        for f in argv[2:]:
            r = classify(pathlib.Path(f).read_bytes())
            b = f"{r['base']:08x}" if r["base"] else "-"
            print(f"{pathlib.Path(f).name:20} {r['kind']:9} base {b} {r['form']:2} z {r['z']} ({r['hits']}/{r['of']}, "
                  f"next z {r['runner_up']}) {r['system'] or r['why']}")
        return 0
    if len(argv) == 5 and argv[1] == "match":
        data = pathlib.Path(argv[2]).read_bytes()
        syms = read_symbols(argv[4])
        print(f"{pathlib.Path(argv[4]).name}: {match(data, int(argv[3], 16) | 0x80000000, syms)['sentence']}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    assert struct.calcsize("<I") == 4
    sys.exit(main(sys.argv))
