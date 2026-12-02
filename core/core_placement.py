"""Where a served Ghidra JVM runs (config "ghidra_core_placement", default false: left as started).

On a hybrid CPU (laptop2: i9-13900H, 6 P cores with 2 threads, 8 E cores) about half the Ghidra JVMs' time ran on E cores
at 0.51 to 0.53 of a lone P core's work while P cores sat 72 to 75% idle (.work review 2026-11-29, section C). Values:
  "normal"  the server's own process tree (cmd, java) at normal priority instead of the caller's (a below-normal job
            passes its class on to every child)
  "pcore"   "normal", and slot k (1..) pinned to the first logical CPU of the k-th P core while k <= the P-core count;
            later slots unpinned
The CPU layout is read from Windows (GetLogicalProcessorInformationEx, each core's EfficiencyClass), never from a fixed
list; when it cannot be read, or every core has the same class, nothing is pinned and that is said once. Only the
process tree this server started is touched (by its PID), never another process. It changes no harness byte, so it is
in no stamp and not in the server's key. Needs psutil (as core/ghidra_broker); without it, nothing is placed.
Trial 2026-11-29, laptop2, 8 slots, 60 Tech Romancer functions, bench script seconds summed: off 976.3, "pcore" 1,159.5
(+18.8%, slower: a JVM's compiler and GC threads share its one CPU); harnesses 58 of 58 equal and steps 132,136,038 in
both; with it off the JVMs already ran at normal priority, so "normal" changes nothing there. Default stays off.

Nearest existing: tools/machine_size.py - counts cores and busy cores for a plan, but reads no efficiency class and
places no process; core/ghidra_server.py is near its 400-line limit, so the placement lives here.
"""
import ctypes
import os
import sys

NORMAL = 0x20  # NORMAL_PRIORITY_CLASS
_said = set()


def _say(msg):
    if msg not in _said:
        _said.add(msg)
        print(f"core_placement: {msg}", file=sys.stderr, flush=True)


def p_cores():
    """[[logical CPUs of one P core], ...] in CPU order, from Windows; [] when not hybrid or not readable."""
    if os.name != "nt":
        return []
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    n = ctypes.c_uint32(0)
    k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(n))  # RelationProcessorCore: the size first
    if not n.value:
        return []
    buf = ctypes.create_string_buffer(n.value)
    if not k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(n)):
        return []
    raw, off, cores = buf.raw, 0, []
    while off < n.value:
        size = int.from_bytes(raw[off + 4:off + 8], "little")
        eff, groups = raw[off + 9], int.from_bytes(raw[off + 30:off + 32], "little")
        cpus = []
        for g in range(groups):  # GROUP_AFFINITY: 8-byte mask, 2-byte group, 6 reserved, from offset 32
            base = off + 32 + 16 * g
            mask, grp = int.from_bytes(raw[base:base + 8], "little"), int.from_bytes(raw[base + 8:base + 10], "little")
            cpus += [grp * 64 + i for i in range(64) if mask >> i & 1]
        cores.append((eff, cpus))
        if size <= 0:
            break
        off += size
    top = max((e for e, _ in cores), default=0)
    if not cores or all(e == top for e, _ in cores):
        return []
    return sorted((c for e, c in cores if e == top), key=lambda c: c[0])


def place(cfg, slot, proc):
    """Applies the placement to proc (a server's Popen) and its children. Returns what was done, or None."""
    mode = (cfg or {}).get("ghidra_core_placement") or False
    if not mode:
        return None
    if mode not in ("normal", "pcore"):
        _say(f"unknown value {mode!r}: left alone")
        return None
    try:
        import psutil
    except ImportError:
        _say("psutil missing: left alone")
        return None
    try:
        root = psutil.Process(proc.pid)
        tree = [root, *root.children(recursive=True)]
    except psutil.Error:
        return None
    pin = None
    if mode == "pcore":
        try:
            pcs = p_cores()
        except (OSError, AttributeError, ValueError):
            pcs = []
        if not pcs:
            _say("CPU layout not readable or not hybrid: priority only, nothing pinned")
        elif 1 <= slot <= len(pcs):
            pin = [pcs[slot - 1][0]]
    for p in tree:
        try:
            p.nice(NORMAL if os.name == "nt" else 0)
            if pin:
                p.cpu_affinity(pin)
        except psutil.Error:
            pass
    return {"slot": slot, "mode": mode, "pin": pin, "pids": [p.pid for p in tree]}
