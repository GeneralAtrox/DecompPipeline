"""Translator C the judge could not test, in a play build: game.json translator_c "unproven": true.

tx_port.judged gives the port only PASS rows. A function whose test inputs never ran it to the end (a main loop that
never returns, inputs the oracle could not make) gets verdict FAIL with no test that disagreed: nothing says its C is
wrong, but the port left it out, so a boot stopped at its logging stub (Dynamite Cop, 2026-12-06: its main
"more than 4096 calls" in every input, was a STUB line and 35 more such functions were called from built C). With the
key on, those files are compiled too: the judged text as written (its sha256 must still match its row), its glue
logging one line the first time it is called, `UNPROVEN ADDR: ...`, so the game log says which unproven C ran. A row
with any failing test, a lint, build or translate failure stays out, as before. A function with no row because the
oracle made no test inputs for it in its time (no_inputs) is taken too, its translated file as written, logged so; so
is one whose row says so (no_vectors: dp_judge's NOVECTORS, built and with the file's sha256, or an older judge's
ERROR FileNotFoundError for the missing vectors.txt; Dynamite Cop, 2026-12-08: its C start's BSS clear had that row,
so it was neither judged nor taken, and the boot stopped at its stub). Off (the default): the build is as
before. A "PASS at cap" row (core/cap_mode: every test agreed up to a fixed number of calls, a main loop that never
returns; Crazy Taxi, 2026-12-07: its main loop was a STUB line, the entry returned after 0 vertical blanks) is taken
the same way, logged as passed at its cap. A no_vectors row whose C loads from the operand-cache address array
(0xf4......) is taken too (oca_reader): the SH-4 oracle faulted every such load until 2026-12-11, so it could never get
inputs, and a stub of it returns without its epilogue (Marvel vs. Capcom 2: Shinobi's cache purge, tail-jumped into,
left r14 unrestored and the GD-ROM request id wrong); re-preparing it under today's oracle judges it. A no_vectors row the translate stage left as NEEDS_INPUTS (needs_inputs:
the oracle made its inputs, but every one was invalid - a read that faults, a jump out of its body - so nothing was
compared) is taken too: Soul Calibur, 2026-12-11, a draw helper entered inside its caller's frame with its arguments on
that frame's stack, so every made input faulted; called 965 times by the title screen, it was its one stub line.
AutoOnboard's Dreamcast boot stage turns it on for the games it set up (onboard_dc_boot.starter).

Nearest existing: tx_port.judged - it is the PASS gate every translator build uses and stays so; this adds the one
class a play build may also take, behind its own key, and marks it in the glue tx_port.inbound writes.
"""
import json
import re

import sha_stat
import tx_port

CHOSEN = {}  # {addr: why} of this gen_port run (choose); tx_port.inbound marks their glue, gen_inputs keys on it
ANCHOR = "    u32 sp = port_tx_enter("
WHY = "could not test (no test input ran it to the end; none disagreed)"
WHY_CAP = "passed at its call cap (every test agreed up to a fixed number of calls; after that untested)"
CAPPED = {}  # {addr: True} of the chosen functions whose row is "PASS at cap"
WHY_NO_INPUTS = "could not test (the oracle made no test inputs in its time; not judged)"
WHY_OCA = "could not test (its loads from the cache address array faulted in the oracle; not judged)"
OCA = {}  # {addr: True} of the chosen functions taken by oca_reader
OCA_SET = re.compile(r"\b(r\d+) = 0xf4[0-9a-f]{6}u;")  # a register given an address array address
OCA_LOAD = re.compile(r"\brd(?:8|16|32)\(([^;]*)")  # a load and the rest of its statement
NO_INPUTS = {}  # {addr: True} of the chosen functions with no judge row (no_inputs)
WHY_NEEDS = "could not test (every test input the oracle made was invalid; nothing compared)"
NEEDS = {}  # {addr: True} of the chosen functions taken by needs_inputs


def could_not_test(row):
    """A judged row that is FAIL only for want of a finished test, or a PASS at its call cap: the compare stage, no
    failing test, no diff."""
    return (row.get("verdict") in ("FAIL", "PASS at cap") and row.get("stage") == "compare" and not row.get("failing")
            and not row.get("diff") and not row.get("run_error") and bool(row.get("sha256")))


def choose(tx_dir, why):
    """{addr: path} of the left-out rows (why: tx_port.judged's) that could not be tested and whose file still has the
    judged sha256; sets CHOSEN to them. The rows are read as tx_port.judged reads them (a later results file wins)."""
    rows = {}
    NO_INPUTS.clear()
    CAPPED.clear()
    OCA.clear()
    NEEDS.clear()
    for f in sorted(tx_dir.glob("results_translated_sp_*.json"), key=lambda p: (p.stat().st_mtime_ns, "_all" in p.name)):
        for r in json.loads(f.read_text(encoding="utf-8")):
            rows[r["addr"]] = (r, tx_port.RESULTS.fullmatch(f.name).group(1))
    out, st = {}, sha_stat.Cache(tx_dir)
    for a in sorted(why):
        r, game = rows.get(a, ({}, ""))
        p = tx_dir / "translated_sp" / game / f"{a}.c"
        if could_not_test(r) and (st.sha(p) or "-") == r["sha256"]:
            out[a] = p
            if r.get("verdict") == "PASS at cap":
                CAPPED[a] = True
    unjudged = {}  # translated files with no judge row
    for p in tx_dir.glob("translated_sp/*/*.c"):
        if p.stem not in rows or no_vectors(rows[p.stem][0], p, st):
            unjudged.setdefault(p.stem, []).append(p)
    for a, ps in sorted(unjudged.items()):
        if len(ps) == 1 and no_inputs(tx_dir.parent / "harness" / a / "meta.json"):
            out[a], NO_INPUTS[a] = ps[0], True
        elif len(ps) == 1 and a in rows and buildable(ps[0]) and oca_reader(ps[0]):
            out[a], OCA[a] = ps[0], True
        elif len(ps) == 1 and a in rows and buildable(ps[0]) and needs_inputs(rows[a][0]):
            out[a], NEEDS[a] = ps[0], True
    st.save()
    CHOSEN.clear()
    CHOSEN.update({a: WHY_NO_INPUTS if a in NO_INPUTS else WHY_OCA if a in OCA else WHY_NEEDS if a in NEEDS
                   else WHY_CAP if a in CAPPED else WHY for a in out})
    return out


def no_vectors(row, path, st):
    """A judge row that only says the harness had no vectors.txt: NOVECTORS whose sha256 is the file's, or an older
    judge's ERROR FileNotFoundError (raised by the vectors read, after the lint and build). no_inputs still decides."""
    if row.get("verdict") == "NOVECTORS":
        return (st.sha(path) or "-") == row.get("sha256")
    return row.get("verdict") == "ERROR" and "FileNotFoundError" in (row.get("why") or "")


def buildable(path):
    """False for a translated file the translator could not type (an UNSUPPORTED parameter or return): it would not
    compile, so a no_vectors row of it stays a stub."""
    try:
        return "UNSUPPORTED" not in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def needs_inputs(row):
    """A no_vectors row whose harness has no vectors.txt because the translate stage's oracle found every input it
    made invalid (its NEEDS_INPUTS row): the C was translated and built, and no test ran to disagree with it."""
    return row.get("verdict") == "NOVECTORS" and "NEEDS_INPUTS" in (row.get("why") or "")


def oca_reader(path):
    """A translated file that loads through an operand-cache address array address (0xf4000000..0xf4ffffff), or a
    register given one: the old oracle faulted on every such load (TcFold.getChunk now reads 0 there)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    regs = set(OCA_SET.findall(text))
    for m in OCA_LOAD.finditer(text):
        if re.search(r"\b0xf4[0-9a-f]{6}u", m.group(1)) or regs & set(re.findall(r"\br\d+\b", m.group(1))):
            return True
    return False


def no_inputs(meta_path):
    """A prepared function the oracle made no test inputs for in its time (meta "unsupported": vector generation did
    not finish): the translator wrote its C, the judge has no row for it, and no test disagreed. Dynamite Cop,
    2026-12-06: its C start clears its BSS with a count read from its own literal pool, which the oracle's
    inputs vary, so no input ran it to the end and the boot stopped at the entry's logging stub."""
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return "vector generation did not finish" in (meta.get("unsupported") or "")


def mark(addr, text, prefix=""):
    """The glue text of an unproven function with its first-call log line; any other text as it is. An overlay
    unit's glue (prefix) is never marked: its addresses are another program's."""
    if prefix or addr not in CHOSEN:
        return text
    if ANCHOR not in text:
        raise tx_port.GlueError("tx_unproven: the glue has no port_tx_enter line to mark")
    line = (f'    {{ static int once; if (!once) {{ once = 1; port_log("UNPROVEN {addr}: first call of translated C '
            f'the judge {CHOSEN[addr]}\\n"); }} }}\n')
    head, tail = text.split(ANCHOR, 1)
    return head.replace("#pragma warning(disable : 4702)\n", "#pragma warning(disable : 4702)\n"
                        "void port_log(const char *fmt, ...);\n", 1) + line + ANCHOR + tail
