"""The kit's per-function harness for an original Xbox workspace, written by the target's prepare (../xb_prepare.py)
instead of Ghidra's TcPrepare: harness/ADDR/vectors.txt (the function's job block: its instruction facts, then the
development vectors, then the hidden ones), expected.txt (the record of our own reference, xbref, on every vector),
expected_ghidra.txt (the Ghidra answer key's record, when a machine with Ghidra made one), meta.json and
oracle_summary.json; packets/ADDR/asm.txt is what an agent reads. state/xb_mem.bin is the scratch and stack image every
executor starts from.

oracle_files() names everything besides ghidra_scripts that decides a harness (xbref, the translator's walk, the slice
tools that write the job and the reference record, the prepare itself). The kit's oracle stamp hashes them
(core/oracle_fresh.Stamper through hooks.oracle_files), so an edit to any makes every harness stale, and meta.json's
"xb_oracle" is their hash alone, which the check (../xb_check.py) also compares.
"""
import hashlib
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
TARGET = HERE.parent
SIGNATURE = "void xb_fn_%s(XbCpu *c)"
ORACLE = ("xbref/*.py", "translator/xbx86/*.py", "tools/slice_translate.py", "tools/slice_ref.py",
          "tools/slice_compare.py", "tools/kit_harness.py", "tools/answer_key.py", "xb_prepare.py")


def oracle_files():
    """{path relative to the target: path} of the files that decide a harness's vectors and reference records."""
    return {p.relative_to(TARGET).as_posix(): p for g in ORACLE for p in sorted(TARGET.glob(g))}


def oracle_hash():
    """16 hex digits over oracle_files() (line endings folded: a checkout with other line endings is the same oracle)."""
    h = hashlib.sha256()
    for name, p in sorted(oracle_files().items()):
        text = p.read_bytes().replace(b"\r\n", b"\n")
        h.update(("%s %s\n" % (name, hashlib.sha256(text).hexdigest())).encode())
    return h.hexdigest()[:16]


def blocks(path):
    """{addr: text} of a job, ref, expected or got file: one block per F line."""
    out, cur, addr = {}, [], None
    with open(path, encoding="ascii") as fh:
        for ln in fh:
            if ln[0] == "F":
                if addr:
                    out[addr] = "".join(cur)
                addr, cur = ln.split()[1], []
            cur.append(ln)
    if addr:
        out[addr] = "".join(cur)
    return out


def subset(job_text, ids):
    """The job block with only the vectors whose index is in ids (a vector is its P, X and Y lines and its V line)."""
    head, out, pending = [], [], []
    for ln in job_text.splitlines():
        if not ln:
            continue
        if ln[0] in "FITS" and not out and not pending:
            head.append(ln)
        elif ln[0] == "V":
            if int(ln.split()[1], 16) in ids:
                out += pending + [ln]
            pending = []
        else:
            pending.append(ln)
    return "\n".join(head + out) + "\n"


def write(d, files):
    """files {name: text} into folder d (made fresh), each with "\\n" line ends."""
    d = pathlib.Path(d)
    d.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (d / name).write_text(text, encoding="utf-8", newline="\n")
