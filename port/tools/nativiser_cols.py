"""The per-sample charge of the nativiser report (FR-D7): nativiser_report.scene's game-thread loop and
nativiser_threads.scene's every-thread loop, each with its column form (perf_cols.py). The column form runs bucket() or
place() once per distinct (section or thread, exe offset, system, busy, top of stack, host caller) and counts the samples;
stacks are charged once per distinct stack. DP_PERF_FAST_REPORT=0 runs the per-sample loops, moved here unchanged.

Nearest existing: nativiser_report.py and nativiser_threads.py - their scene() charges the samples, and both files are at the
400-line cap; the column helpers they share with perf_late.py are in perf_cols.py.
"""
import collections
import pathlib

import numpy as np

import perf_cols as pc
import perf_report as pr

D, C = collections.defaultdict, collections.Counter
WAITS = ("waiting", "descheduled")


def game_thread(path, mp):
    """(n, w, fn, incl, overlay, outside, call_pool, pool_by, hosts) of the game thread's samples (nativiser_report.scene)."""
    import nativiser_report as nr
    if pc.fast():
        return _game_cols(pc.Cols(path), mp, nr)
    smp = pr.read_samples(path)
    rows = [r for r in smp["rows"] if r[3] == 0]
    n = len({r[1] for r in rows}) or 1
    w = (rows[-1][0] - rows[0][0]) / 1000.0 / max(1, len(rows) - 1) if len(rows) > 1 else 0.0
    fn = collections.defaultdict(collections.Counter)  # addr: {class: ms total}
    incl, overlay, outside, call_pool, pool_by = collections.Counter(), {}, collections.Counter(), 0.0, collections.Counter()
    hosts = collections.defaultdict(collections.Counter)  # addr: {exe function charged to it outside its own body: ms}
    for r in rows:
        c, addr, ov = nr.bucket(r, smp["sections"], mp)
        if c in nr.CLASSES or c in ("own", "wait_poll"):
            if c == "call_dispatch":
                call_pool += w
                stack = r[7]
                pool_by[stack[-2] if len(stack) > 1 else addr] += w  # used only without counts
            elif addr is not None:
                fn[addr][c] += w
                e = mp.at(r[5]) if mp and c != "own" else None
                if e:
                    hosts[addr][f"{e['name']} ({pathlib.Path(str(e['object'] or '')).name or e['layer']})"] += w
            else:
                outside[c] += w
            for a in set(r[7]):
                incl[a] += w
            if ov:
                overlay[addr] = ov
        else:
            outside[c] += w
    return n, w, fn, incl, overlay, outside, call_pool, pool_by, hosts


def _game_cols(c, mp, nr):
    idx = np.flatnonzero(c.thread == 0)
    n = len(np.unique(c.tick[idx])) or 1
    w = (int(c.t[idx[-1]]) - int(c.t[idx[0]])) / 1000.0 / max(1, len(idx) - 1) if len(idx) > 1 else 0.0
    fn, hosts, incl, overlay, outside, pool_by, rep = D(C), D(C), C(), {}, C(), C(), pc.Rep()
    if not len(idx):
        return n, w, fn, incl, overlay, outside, 0.0, pool_by, hosts
    ids, first, cnt = pc.key(c.section[idx] << 32 | c.where[idx], c.top[idx])
    kind, labels, ovs = np.zeros(len(first), dtype=np.int8), [], {}  # kind: 1 charged, 2 the call path
    for k, i in enumerate(idx[first].tolist()):
        r = c.row(i)
        cl, addr, ov = nr.bucket(r, c.sections, mp)
        labs = []
        if cl in nr.CLASSES or cl in ("own", "wait_poll"):
            kind[k] = 2 if cl == "call_dispatch" else 1
            if cl == "call_dispatch":
                pass  # the call path is pooled per sample below (its caller is the stack's second frame)
            elif addr is not None:
                labs.append(("fn", (addr, cl)))
                e = mp.at(r[5]) if mp and cl != "own" else None
                if e:
                    labs.append(("hosts", (addr, f"{e['name']} ({pathlib.Path(str(e['object'] or '')).name or e['layer']})")))
            else:
                labs.append(("outside", (cl,)))
            if ov:
                ovs[k] = (addr, ov)
        else:
            labs.append(("outside", (cl,)))
        labels.append(labs)
    pc.fold({"fn": fn, "hosts": hosts, "outside": outside}, labels, cnt.tolist(), lambda *_: w, rep)
    ks = np.zeros(c.n, dtype=np.int8)
    ks[idx] = kind[ids]
    for (a,), k in pc.group(ks == 2, np.where(c.slen > 1, c.second, c.top)):
        pool_by[None if a < 0 else a] = rep(w, k)
    for (_th, a), k in pc.stack_counts(c, ks > 0).items():
        incl[a] = rep(w, k)
    last = np.full(len(first), -1, dtype=np.int64)
    np.maximum.at(last, ids, np.arange(len(idx)))
    for k in sorted(ovs, key=lambda k: last[k]):  # the last sample's overlay name stands, as it did
        overlay[ovs[k][0]] = ovs[k][1]
    return n, w, fn, incl, overlay, outside, rep(w, int((ks == 2).sum())), pool_by, hosts


def all_threads(path, mp, v0, v1, nspan):
    """nativiser_threads.scene's charge of every thread's samples in vertical blanks [v0, v1): (n, w, fn, helpers, hosts,
    outside, pool, pool_by, incl, parts, lib_fn, lib_kind, lib_by, gfx_where, gfx_fn, gfx_drv, entry, waited)."""
    import nativiser_threads as nt
    import perf_split as ps
    if pc.fast():
        return _threads_cols(pc.Cols(path), mp, v0, v1, nspan, nt, ps)
    smp = pr.read_samples(path)
    size = smp.get("image_size") or 0x7ffffff0
    rows, busy, hc = smp["rows"], smp["busy"], smp.get("callers") or []
    hc = hc if any(hc) else [None] * len(rows)  # a file from before the callers, or a 32-bit build
    n = nspan or len({r[2] for r in rows if v0 <= r[2] < v1}) or 1
    by_th = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_th[r[3]].append(i)
    w = {t: (rows[ix[-1]][0] - rows[ix[0]][0]) / 1000.0 / (len(ix) - 1) if len(ix) > 1 else 0.0 for t, ix in by_th.items()}
    fn, helpers, hosts = D(lambda: D(collections.Counter)), D(lambda: D(collections.Counter)), D(lambda: D(collections.Counter))
    outside, pool, pool_by, incl, parts = D(collections.Counter), collections.Counter(), D(collections.Counter), D(collections.Counter), D(collections.Counter)
    lib_fn, lib_kind, lib_by, gfx_where, gfx_fn, gfx_drv = (D(collections.Counter) for _ in range(6))
    entry, waited, last_th, game_waiting = D(collections.Counter), collections.Counter(), 1 << 30, False
    for i, (_t, _tick, vb, th, _sec, off, in_sys, stack) in enumerate(rows):
        if th <= last_th:
            game_waiting = False  # a new pass of the sampler: every thread once, in slot order
        last_th = th
        if not v0 <= vb < v1:
            continue
        wt = w[th]
        e = (mp.at(off) if off < size else None) or {"name": "(outside the exe)", "tier": nt.LIB, "kind": "system", "addr": None,
                                                    "object": "", "layer": "Core"}
        part = ps.part_of(e, in_sys, busy[i])
        parts[th][part] += wt
        if stack and len(stack) < 48:
            entry[th][stack[0]] += 1
        if th == nt.CRITICAL:
            game_waiting = part in ("waiting", "descheduled")
        elif game_waiting and part not in ("waiting", "descheduled"):
            waited[th] += wt
        top = stack[-1] if stack else None
        cls, addr, helper = nt.place(e, part, top)
        if part == "library":
            kind, ce = nt.host_caller(mp, hc[i], size)
            lib_fn[th][e["name"]] += wt
            lib_kind[th][kind] += wt
            if ce and not nt.ADDR_IN_SYM.match(ce["name"]) and (ce["tier"] == nt.RAW or "CPU instructions" in ce.get("kind", "")):  # an instruction helper's
                cls, helper = "vector_emulation" if nt.EMULATED_OP.match(ce["name"]) else "math_helper", ce["name"]
            if ce:
                lib_by[th][f"{ce['name']} ({kind})"] += wt
        if part == "graphics":
            obj = pathlib.Path(str(e.get("object") or "").rpartition(":")[2]).name or e.get("layer", "")
            gfx_where[th]["driver and system, called from the kit" if in_sys else obj] += wt
            (gfx_drv if in_sys else gfx_fn)[th][f"{e['name']} ({obj})"] += wt
        if cls == "call_dispatch":
            pool[th] += wt
            pool_by[th][stack[-2] if len(stack) > 1 else top] += wt
        elif cls in nt.OUTSIDE.values() or addr is None:
            outside[th][cls if cls in nt.OUTSIDE.values() else f"{cls} (no guest frame)"] += wt
        else:
            fn[th][addr][cls] += wt
            if helper:
                helpers[th][addr][helper] += wt
            if cls != "own":
                hosts[th][addr][f"{e['name']} ({pathlib.Path(str(e.get('object') or '')).name or e['layer']})"] += wt
        if busy[i] and part not in ("waiting", "descheduled"):
            for a in set(stack):
                incl[th][a] += wt
    return (n, w, fn, helpers, hosts, outside, pool, pool_by, incl, parts, lib_fn, lib_kind, lib_by, gfx_where, gfx_fn, gfx_drv,
            entry, waited)


def _entry(mp, off, size, lib):
    return (mp.at(off) if off < size else None) or {"name": "(outside the exe)", "tier": lib, "kind": "system", "addr": None,
                                                   "object": "", "layer": "Core"}


def _threads_cols(c, mp, v0, v1, nspan, nt, ps):
    size, th, rep = c.image_size or 0x7ffffff0, c.thread, pc.Rep()
    inr = (c.vblank >= v0) & (c.vblank < v1)
    n = nspan or len(np.unique(c.vblank[inr])) or 1
    w = {}
    for (t,), _k in pc.group(np.ones(c.n, dtype=bool), th):  # threads in the order of their first sample, as by_th was
        ix = np.flatnonzero(th == t)
        w[t] = (int(c.t[ix[-1]]) - int(c.t[ix[0]])) / 1000.0 / (len(ix) - 1) if len(ix) > 1 else 0.0
    roots = {k: D(lambda: D(C)) for k in ("fn", "helpers", "hosts")}
    roots.update({k: D(C) for k in ("outside", "pool_by", "incl", "parts", "lib_fn", "lib_kind", "lib_by", "gfx_where", "gfx_fn",
                                    "gfx_drv", "entry")})
    roots.update(pool=C(), waited=C())
    # the part of every sample (the game thread's wait is read from samples outside the stretch's order too)
    pid, pfirst, _ = pc.key(c.where << 1 | c.busy.astype(np.int64))
    pnames = [ps.part_of(_entry(mp, int(c.off[i]), size, nt.LIB), bool(c.insys[i]), bool(c.busy[i])) for i in pfirst.tolist()]
    part = np.array([0 if p == "library" else 1 if p in WAITS else 2 for p in pnames], dtype=np.int8)[pid]
    chains = [nt.host_caller(mp, None if c.unrecorded else ch, size) for ch in c.callers]
    reset = np.ones(c.n, dtype=bool)
    reset[1:] = th[1:] <= th[:-1]
    at = np.arange(c.n)
    pstart = np.maximum.accumulate(np.where(reset, at, 0)) if c.n else at
    lastc = np.maximum.accumulate(np.where(inr & (th == nt.CRITICAL), at, -1)) if c.n else at
    gw = (lastc >= pstart) & (part[np.maximum(lastc, 0)] == 1) if c.n else inr
    for (t,), k in pc.group(inr & (th != nt.CRITICAL) & gw & (part != 1), th):
        roots["waited"][t] = rep(w[t], k)
    idx = np.flatnonzero(inr)
    if not len(idx):
        return (n, w) + tuple(roots[k] for k in ("fn", "helpers", "hosts", "outside", "pool", "pool_by", "incl", "parts", "lib_fn",
                                                 "lib_kind", "lib_by", "gfx_where", "gfx_fn", "gfx_drv", "entry", "waited"))
    ids, first, cnt = pc.key(th[idx] << 1 | c.busy[idx].astype(np.int64), c.where[idx], c.top[idx],
                             np.where(part[idx] == 0, c.cid[idx], -1))
    flags, labels = np.zeros(len(first), dtype=np.int8), []  # bit 0: the call path, bit 1: its stack is charged (incl)
    for k, i in enumerate(idx[first].tolist()):
        _t, _tick, _vb, t, _sec, off, in_sys, stack = c.row(i)
        e, b = _entry(mp, off, size, nt.LIB), bool(c.busy[i])
        prt = ps.part_of(e, in_sys, b)
        labs = [("parts", (t, prt))]
        cls, addr, helper = nt.place(e, prt, stack[-1] if stack else None)
        if prt == "library":
            kind, ce = chains[c.cid[i]]
            labs += [("lib_fn", (t, e["name"])), ("lib_kind", (t, kind))]
            if ce and not nt.ADDR_IN_SYM.match(ce["name"]) and (ce["tier"] == nt.RAW or "CPU instructions" in ce.get("kind", "")):
                cls, helper = "vector_emulation" if nt.EMULATED_OP.match(ce["name"]) else "math_helper", ce["name"]
            if ce:
                labs.append(("lib_by", (t, f"{ce['name']} ({kind})")))
        if prt == "graphics":
            obj = pathlib.Path(str(e.get("object") or "").rpartition(":")[2]).name or e.get("layer", "")
            labs.append(("gfx_where", (t, "driver and system, called from the kit" if in_sys else obj)))
            labs.append(("gfx_drv" if in_sys else "gfx_fn", (t, f"{e['name']} ({obj})")))
        if cls == "call_dispatch":
            labs.append(("pool", (t,)))
            flags[k] |= 1
        elif cls in nt.OUTSIDE.values() or addr is None:
            labs.append(("outside", (t, cls if cls in nt.OUTSIDE.values() else f"{cls} (no guest frame)")))
        else:
            labs.append(("fn", (t, addr, cls)))
            if helper:
                labs.append(("helpers", (t, addr, helper)))
            if cls != "own":
                labs.append(("hosts", (t, addr, f"{e['name']} ({pathlib.Path(str(e.get('object') or '')).name or e['layer']})")))
        if b and prt not in WAITS:
            flags[k] |= 2
        labels.append(labs)
    pc.fold(roots, labels, cnt.tolist(), lambda _name, path: w[path[0]], rep)
    fs = np.zeros(c.n, dtype=np.int8)
    fs[idx] = flags[ids]
    for (t, a), k in pc.group(fs & 1 == 1, th, np.where(c.slen > 1, c.second, c.top)):
        roots["pool_by"][t][None if a < 0 else a] = rep(w[t], k)
    for (t, a), k in pc.stack_counts(c, fs & 2 == 2).items():
        roots["incl"][t][a] = rep(w[t], k)
    for (t, a), k in pc.group(inr & (c.slen > 0) & (c.slen < 48), th, c.bottom):
        roots["entry"][t][a] = k
    return (n, w) + tuple(roots[k] for k in ("fn", "helpers", "hosts", "outside", "pool", "pool_by", "incl", "parts", "lib_fn",
                                             "lib_kind", "lib_by", "gfx_where", "gfx_fn", "gfx_drv", "entry", "waited"))
