"""Configure Kamui 1 at boot from matched SDK roles and the boot binary.

Nearest existing: libmatch names the SDK functions, but does not relocate the
guest word holding Kamui's per-list write pointers.
"""
import json
import os
from pathlib import Path

import libmatch
from core import joined, xmatch

SCENE = {"kmSetSystemConfiguration", "kmRender", "kmFlipFrameBuffer"}


def literal(img, pc):
    """The value and destination register of a SH-4 PC-relative mov.l."""
    if not img.in_image(pc):
        return None
    op = img.u16(pc)
    ref = (pc & ~3) + 4 + 4 * (op & 255)
    if op >> 12 == 0xD and img.in_image(ref, 4):
        return img.u32(ref), (op >> 8) & 15


def stores_list_word(img, start, end, reg):
    """Find a store through the literal's register across nearby setup loads and stores."""
    for pc in range(start + 2, min(end, start + 18), 2):
        if not img.in_image(pc):
            return False
        op = img.u16(pc)
        if op & 0xF00F == 0x2002:  # mov.l Rm,@Rn
            if (op >> 8) & 15 == reg:
                return True
        elif op >> 12 == 1 or op == 0x0009:  # mov.l Rm,@(disp,Rn) or nop
            continue
        elif op >> 12 != 0xD or (op >> 8) & 15 == reg:
            return False  # anything outside this straight-line sequence, including an overwrite
    return False


def list_word(img, names, bodies):
    """Find the RAM word both vertex-offset routines use and the setup writes."""
    if not SCENE | {"kmGetCurrentVertexOffset", "kmChangeVertexOffset"} <= names.keys():
        return None
    get, change = (names[n] for n in ("kmGetCurrentVertexOffset", "kmChangeVertexOffset"))
    load, changed = literal(img, get), literal(img, change)
    if not load or not changed or load[0] != changed[0]:
        return None
    word, reg = load
    if not xmatch.is_guest_addr(word) or word & 3 or not img.in_image(get, 10):
        return None
    # The getter shifts the list index by two, loads the table, and indexes it.
    pc = get + 4
    if img.u16(pc) == 0x6543:  # the compiler saved the shifted index in r5
        pc += 2
    if (img.u16(get + 2), img.u16(pc), img.u16(pc + 2) & 0xF0FF) != (0x4408, 0x6002 | reg << 4, 0x004E):
        return None
    setup = f"{names['kmSetSystemConfiguration']:08x}"
    for lo, hi in bodies.get(setup, ()):
        for pc in range(lo, hi, 2):
            load = literal(img, pc)
            if load and load[0] == word and stores_list_word(img, pc, hi, load[1]):
                return word


def configure(ws, game):
    """Fill the detected list word in a starter config, preserving explicit SDK choices."""
    game = Path(game)
    if not game.is_file():
        return None
    cfg = json.loads(game.read_text(encoding="utf-8"))
    if cfg.get("kamui1") or any(Path(m).stem.startswith(("kamui1_", "kamui2_")) for m in cfg.get("sdk", [])):
        return None
    names = {libmatch.name_of(row): int(addr, 16) for addr, row in libmatch.registry(ws).items()}
    if not SCENE <= names.keys() or {"kmBeginScene", "kmBeginPass"} & names.keys():
        return None
    try:
        ranges = (Path(ws) / "state" / "function_bodies.txt").read_text(encoding="utf-8")
        word = list_word(xmatch.Image(ws), names, joined.read_bodies(ranges))
    except FileNotFoundError:
        return None
    if word is None:
        return None
    cfg["kamui1"] = {"list_word": f"{word:08x}"}
    tmp = game.with_name(f".{game.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, game)
    return f"Kamui 1 detected: list table word {word:08x}, flip routine {names['kmFlipFrameBuffer']:08x}"
