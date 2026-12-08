"""Listed hardware ops (project.json "hw_ops"): a function whose only parts C cannot express are single hardware
operations, each listed with its evidence, is judged on everything else (TcHw.java models each listed op).

  "hw_ops": {"8c04f4c0": {"ops": ["read a05f689c", "ldc gbr"],
                          "evidence": "Disp_ApplyMode: reads SB_SBREV once (8c04f514), sets GBR (8c04f536)"}}

One entry in "ops" per instruction:
  read R      a load from the hardware register R (8 hex digits, as the pool constant holds it); the value is the
              target's (target.json "hw_reads": {R: [value, evidence]}); the C reads it with tc_hw_read32(R)
              A register narrower than 4 bytes gives its width third: {R: [value, evidence, 1 or 2]} (Saturn's FRT
              FTCSR, a byte at 0xfffffe11); the C reads it with tc_hw_read8(R) / tc_hw_read16(R). Only widths the
              target's runtime serves (target.json "hw_read_sizes", default [4]) are accepted
  ldc gbr     a write of GBR (sh4_ldc_gbr); stc gbr: a read of it (sh4_stc_gbr). GBR is state, compared at exit
  ldc sr.bl   an SR write that sets SR.BL (exceptions blocked); the C writes SR with sh4_ldc_sr as any SR write
  write R     a store to the hardware register R: logged and compared as a memory write (as the P4 cache-array
              stores, tc_p4.c); the C stores with tc_hw_write32(R, v) or tc_hw_write16(R, v)
  ocbi, ocbp, ocbwb   a cache block op: a no-op on both sides (memory is modelled coherent; sh4_ocbi etc. in C)
  read area5  a load from area 5 (external devices: 0x14000000..0x17ffffff in each P0..P3 view) returns 0, as on a
              retail Dreamcast where nothing answers there (Flycast sh4_mem.cpp ReadMem_extdev_T). The C reads it
              with rd8/rd16/rd32 as any load (the runners serve 0: vectors.txt header line y). Opt-in, never global:
              random input pointers land in area 5 about one time in eight, and serving those would change the
              vectors of every function that reads through one. Stores there stay writes outside RAM (refused).
              Power Stone 2 8c0454a0 indexes a pad table with its own r15 and reads area 5 in every vector
  read vram   a load from the PVR video memory window the P2 view 0xa5000000..0xa57fffff shows (physical
              0x05000000, the 64-bit area; 8 MB). The window's contents are a fixed function of the address (the
              word at a 4-aligned address A is ((A >> 2) & 0x1fffff) * 0x9e3779b1 + 0x7f4a7c15, little endian), the
              same in the oracle (TcBase.vramWord), the raw runner (tc_rt_internal.h tcrt_vram_word) and the
              readable runner (rd_veh.c fills a page with it on the first read). Opt-in, never global, as area 5.
              A console shows whatever was drawn there; a function reading one frame-buffer pixel (Toy
              Commander 8c0923e0 Lib_ScreenReadPixel: mov.w @r4,r6 with r4 = 0xa5000000 | offset) is judged on how it
              computes the address and expands the pixel, not on what the frame holds. Stores there stay refused.
              One entry per window base constant the function loads (0xa5000000 is a hardware-looking pool constant:
              the catalog counts it as a hw_ref, and the listing covers it; TcHw.check does not name it)

Opt-in per address, as "spin_waits": the catalog (TcCatalog) counts the function's hardware ops, and the queue stops
excluding it (core/orch.tier) only when the listing covers every one it counts: hw_refs no more than the listed reads
and writes, sys_ops exactly the listed GBR moves and cache ops (SR moves are TcCatalog's sr_ops; a catalog older than sr_ops counts them as
sys_ops and must be rebuilt). TcPrepare checks the body instruction by instruction (TcHw.check): an op the listing
does not name leaves the function unsupported.

Automatic (target.json "hw_auto": true, the Dreamcast): a function the catalog counts hardware ops in and the project
lists none is no longer excluded; TcPrepare gets "auto:" and the target's "hw_reads" (arg) and derives the listing from
the body itself (TcHw.derive: target-named register reads, the register blocks the port keeps as storage, GBR and VBR
moves, ocbp/ocbwb). A body with any other op is prepared as before the listing existed: its runs fault there."""
import json
import os
import re

KINDS = ("read", "write", "ldc gbr", "stc gbr", "ldc sr.bl", "ocbi", "ocbp", "ocbwb", "read area5", "read vram")
_READ = re.compile(r"read ([0-9a-f]{8})")
_WRITE = re.compile(r"write ([0-9a-f]{8})")
CACHE = ("ocbi", "ocbp", "ocbwb")


def width(cfg, reg):
    """The byte width of the listed hardware register reg (target.json "hw_reads" entry [value, evidence] or
    [value, evidence, width]): 4 unless given. A width the target's runtime does not serve (target.json
    "hw_read_sizes", default [4]), or a value wider than the register, is refused (ValueError)."""
    e = {k.lower(): v for k, v in (cfg.get("hw_reads") or {}).items()}[reg.lower()]
    w = e[2] if len(e) > 2 else 4
    if w not in (cfg.get("hw_read_sizes") or [4]):
        raise ValueError(f'"hw_reads" {reg}: a {w}-byte register, which this target does not serve '
                         f'(target.json "hw_read_sizes": {cfg.get("hw_read_sizes") or [4]})')
    if int(e[0], 16) >> (8 * w):
        raise ValueError(f'"hw_reads" {reg}: value {e[0]} does not fit its {w} byte(s)')
    return w


def listed(cfg):
    """{addr: ops} of project.json "hw_ops", each entry checked: known ops, a known register for each read, evidence.
    A malformed entry is refused (ValueError), never silently ignored."""
    hw = cfg.get("hw_ops") or {}
    if not isinstance(hw, dict):
        raise ValueError('project.json "hw_ops" must map each address to {"ops": [...], "evidence": "..."}')
    regs = {k.lower() for k in (cfg.get("hw_reads") or {})}
    out = Listed()
    out.auto = bool(cfg.get("hw_auto"))
    for addr, e in hw.items():
        if not isinstance(e, dict) or not isinstance(e.get("evidence"), str) or not e["evidence"].strip():
            raise ValueError(f'project.json "hw_ops" {addr}: no evidence (say where each op is and what it does)')
        ops = e.get("ops")
        if not isinstance(ops, list) or not ops:
            raise ValueError(f'project.json "hw_ops" {addr}: "ops" must list each hardware op')
        for op in ops:
            m = _READ.fullmatch(str(op).lower())
            if not m and not _WRITE.fullmatch(str(op).lower()) and op not in KINDS[2:]:
                raise ValueError(f'project.json "hw_ops" {addr}: unknown op {op!r} (one of: read R, write R, '
                                 + ", ".join(KINDS[2:]) + ")")
            if m and m.group(1) not in regs:
                raise ValueError(f'project.json "hw_ops" {addr}: register {m.group(1)} has no value in target.json '
                                 '"hw_reads" (add it there with its evidence)')
            if m:
                width(cfg, m.group(1))
        out[addr.lower()] = [str(op).lower() for op in ops]
    return out


class Listed(dict):
    """listed()'s {addr: ops}; auto: the target derives a listing for the rest (target.json "hw_auto")."""
    auto = False


def excluded(f, listed):
    """Whether f (a catalog entry) stays out of the queue for its hardware ops: counted, not covered by a listing, and
    the target derives none (core/orch.tier, core/coverage.excluded_functions)."""
    return bool(f.get("hw_refs") or f.get("sys_ops")) and not getattr(listed, "auto", False) \
        and not covered((listed or {}).get(f.get("addr")), f)


def covered(ops, f):
    """Whether the listed ops cover every hardware op the catalog counts for f (a catalog entry)."""
    if ops is None:
        return False
    regs = sum(bool(_READ.fullmatch(op) or _WRITE.fullmatch(op)) or op == "read vram" for op in ops)  # a window constant is one hw_ref
    sys_ops = sum(op in ("ldc gbr", "stc gbr", *CACHE) for op in ops)
    return f.get("hw_refs", 0) <= regs and f.get("sys_ops", 0) == sys_ops


def arg(cfg, addr):
    """TcPrepare's script arg 11: "-" for a function hw_ops does not list, else "hw:" and "_"-separated items
    (TcHw.parse): "r" + register + "." + value per register read (2 hex digits per byte of the register's width: 8
    for the default 4), "w" + register per register stored to, "gbr", "bl", "cache", "z5" (area-5 reads return 0), "zv" (video memory window reads).
    No ",;= ": analyzeHeadless.bat splits arguments at them."""
    ops = listed(cfg).get(addr.lower())
    vals = {k.lower(): v for k, v in (cfg.get("hw_reads") or {}).items()}
    if ops is None and cfg.get("hw_auto") and _counted(addr.lower()):  # TcHw.derive: the body's own ops
        items = [f"r{r}.{int(vals[r][0], 16):0{2 * width(cfg, r)}x}" for r in sorted(vals)]
        return "auto:" + "_".join(items) if items else "auto"
    if ops is None:
        return "-"
    items = [f"r{r}.{int(vals[r][0], 16):0{2 * width(cfg, r)}x}"
             for r in sorted({m.group(1) for m in map(_READ.fullmatch, ops) if m})]
    items += [f"w{r}" for r in sorted({m.group(1) for m in map(_WRITE.fullmatch, ops) if m})]
    items += ["gbr"] * any(op.endswith("gbr") for op in ops) + ["bl"] * ("ldc sr.bl" in ops)
    items += ["cache"] * any(op in CACHE for op in ops) + ["z5"] * ("read area5" in ops) + ["zv"] * ("read vram" in ops)
    return "hw:" + "_".join(items)


_CAT = {}


def _counted(addr):
    """Whether the workspace catalog counts hardware ops (hw_refs, sys_ops) in the function at addr."""
    from . import paths
    p = paths.CATALOG
    try:
        key = (str(p), os.stat(p).st_mtime_ns)
    except OSError:
        return False
    if _CAT.get("key") != key:
        cat = json.loads(p.read_text(encoding="utf-8"))
        fs = cat.get("functions", []) if isinstance(cat, dict) else cat
        _CAT.clear()
        _CAT.update(key=key, hw={f["addr"] for f in fs if f.get("hw_refs") or f.get("sys_ops")})
    return addr in _CAT["hw"]
