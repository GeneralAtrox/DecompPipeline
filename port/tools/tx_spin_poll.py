"""Tight waits on one RAM word in Dreamcast translated C, found from the C on every build: no per-game list.

The port runs the game on one thread and the vertical blank's handlers run only when something waits for the blank
(port_wait_vblank). A loop whose whole pass is one read of a constant RAM address, compared with registers the loop
never writes, can only end when a handler changes that word, so on the port it spins for ever (Kamui's
kmStopDisplayFrameBuffer: `r4 = rd32(K); do { } while (r4 == rd32(K));` on the frame count its vertical-blank handler
steps). Each such read goes through tx_spin.c's port_tx_spin_poll, which hands back the value read and,
after 64 unchanged reads of the address within one vertical blank, waits for the next blank and reads it again: the
rule spin_read keeps for a word a game names. A loop that sees the word change never waits.

The shapes taken are do/while, while, and a label with a conditional backward jump. The pass may read a constant in
its test, directly or through a register, or load once in its body and test the result. A register used as the read
address must come from a constant plain RAM assignment on the path into the loop. As move_tables.apply, each wrapper whose C has one includes a
rewritten copy (out/tx_spin/ADDR.c); the judged file is not touched.

Nearest existing: nativiser_wait_flow.py - game.json "native": ["wait_loops"], opt-in, and it refuses a loop whose test
reads memory itself, which is this shape; project.json spin_waits / game.json port_spin_word - named by hand per game.
"""
import pathlib
import re

import nativiser_wait as nw

COND = r"(?P<cond>[^;{}]*?)"
BODY = r"(?P<body>[^;{}]*(?:;[^;{}]*)?)"
SHAPES = (
    re.compile(r"\bdo\s*\{" + BODY + r"\}\s*while\s*\(" + COND + r"\)\s*;"),
    re.compile(r"\bwhile\s*\(" + COND + r"\)\s*\{" + BODY + r"\}"),
    re.compile(r"\b(?P<label>L_[0-9a-f]{8}):;" + BODY + r"if\s*\(" + COND + r"\)\s*goto\s+(?P=label)\s*;"),
)
HEX = r"0x[0-9a-fA-F]+[uU]?"
READ = re.compile(rf"(?P<read>\brd(?P<size>8|16|32)\s*\(\s*(?P<addr>{HEX}|r\d+)\s*\))")
LOAD = re.compile(r"\s*(?P<dest>r\d+)\s*=\s*" + READ.pattern + r"\s*;\s*")
IDENT = re.compile(r"\b[A-Za-z_]\w*\b")
NUMBER = re.compile(rf"\b(?:{HEX}|\d+[uU]?)\b")
REG = re.compile(r"^(r\d+|t)$")
CALL = re.compile(r"\b[A-Za-z_]\w*\s*\(")
MUTATION = r"(?:\+\+|--|(?:[-+*/%&|^]|<<|>>)?=(?!=))"
DECL = "unsigned int port_tx_spin_poll(unsigned int addr, unsigned int value, unsigned int size); /* tx_spin.c */\n"


def condition_regs(cond):
    """Registers in a side-effect-free translated condition, or None."""
    if CALL.search(cond) or re.search(r"(?<![=!<>])" + MUTATION, cond):
        return None
    names = set(IDENT.findall(NUMBER.sub(" ", cond))) - nw.TYPES
    return names if all(REG.fullmatch(name) for name in names) else None


def leading_constant(code, start, reg):
    """Find the local register's last assignment on the straight-line path into the loop."""
    if not REG.fullmatch(reg):
        return reg
    if re.search(rf"(?<!&)&\s*{reg}\b", code):
        return None
    assignment = re.compile(rf"(?:u32\s+)?{reg}\s*=\s*({HEX})")
    changes_reg = re.compile(rf"\b{reg}\s*{MUTATION}|(?:\+\+|--|\bu32\s+)\s*{reg}\b")
    parts = re.split(r"([;{}])", code[:start])
    if parts[-1].strip():  # the loop is itself part of a statement (e.g. an unbraced if)
        return None
    for i in range(len(parts) - 2, 0, -2):
        stmt, end = parts[i - 1].strip(), parts[i]
        if end == "{":
            guard = re.fullmatch(r"if\s*\((.*)\)", stmt, re.S)
            if guard and condition_regs(guard[1]) is not None:
                continue
            break
        if end == "}" or re.search(r"[:#]|\b(?:goto|continue|break|return)\b", stmt):
            break
        match = assignment.fullmatch(stmt)
        if match:
            return match[1]
        if changes_reg.search(stmt):
            break
    return None


def loop_read(loop, code):
    """The read, its start in the file and its proven RAM address."""
    body, cond = loop["body"], loop["cond"]
    if not body.strip():
        reads = list(READ.finditer(cond))
        if len(reads) == 1:
            read = reads[0]
            addr = read["addr"]
            if REG.fullmatch(addr):  # `r4 = K; do { } while ((s32)rd32(r4) > 0);`: a countdown a vblank handler steps
                addr = leading_constant(code, loop.start(), addr)
            if addr and condition_regs(cond[:read.start()] + " 0 " + cond[read.end():]) is not None:
                return read, loop.start("cond") + read.start(), addr
    load = LOAD.fullmatch(body)
    if not load or load["dest"] == load["addr"] or load["dest"] not in (condition_regs(cond) or ()):
        return None
    label = loop.groupdict().get("label")
    if label and len(re.findall(rf"\bgoto\s+{label}\b", code)) != 1:
        return None
    addr = leading_constant(code, loop.start(), load["addr"])
    if addr:
        return load, loop.start("body") + load.start("read"), addr
    return None


def transform(text):
    """(text with each tight wait's read through port_tx_spin_poll, how many)."""
    code = nw.COMMENT.sub(lambda comment: " " * len(comment[0]), text)
    edits = []
    for shape in SHAPES:
        for loop in shape.finditer(code):
            found = loop_read(loop, code)
            if not found:
                continue
            read, at, addr = found
            if nw.classify(addr, "dreamcast"):
                continue
            size = read["size"]
            cast = {"8": "(u8)", "16": "(u16)", "32": ""}[size]
            end = at + len(read["read"])
            edits.append((at, end, f"{cast}port_tx_spin_poll({addr}, {text[at:end]}, {int(size) // 8}u)"))
    if not edits:
        return text, 0
    for lo, hi, new in sorted(set(edits), reverse=True):
        text = text[:lo] + new + text[hi:]
    m = re.search(r'^#include "tc_rt\.h"[^\n]*\n', text, re.M)
    at = m.end() if m else 0
    return text[:at] + DECL + text[at:], len(set(edits))


def apply(tx_texts, out, write_if_changed):
    """Points each wrapper in {addr: text} whose included C has a tight wait at its copy in out/tx_spin. Returns
    (functions, waits)."""
    from tx_sqfast import INCLUDE
    nfn = n = 0
    for addr, wrapper in sorted(tx_texts.items()):
        m = INCLUDE.search(wrapper)
        if not m or not re.fullmatch(r"[0-9a-f]{8}", addr):
            continue
        text = pathlib.Path(m.group(1)).read_text(encoding="utf-8", errors="replace")
        if "rd" not in text or not ("while" in text or "goto" in text):
            continue
        new, k = transform(text)
        if not k:
            continue
        copy = pathlib.Path(out) / "tx_spin" / f"{addr}.c"
        copy.parent.mkdir(parents=True, exist_ok=True)
        write_if_changed(copy, new)
        tx_texts[addr] = wrapper[:m.start(1)] + copy.as_posix() + wrapper[m.end(1):]
        nfn, n = nfn + 1, n + k
    return nfn, n
