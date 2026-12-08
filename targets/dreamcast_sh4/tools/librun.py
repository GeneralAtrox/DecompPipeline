"""The api tier of the library matcher: a library object no source holds code of, named by its functions' order in a
reference map and by the argument counts of the functions a kit SDK module defines.

A run of consecutive functions in a source's order (a link map's, or a named workspace's) of one library family
(ADXF_/adxf_, gdFs..., km...: liborder.family) that holds at least API_MIN functions a kit module defines (port/sdk:
the module's prototype gives each one's argument count) is laid along the game's functions in address order. A
place where it fits is a stretch of RUN_MIN or more catalog functions in a row, none named yet, where every kit
function of the run lands on a place whose prepared signature (harness meta.json) reads no more argument registers than
the prototype has (an argument the code never reads is not seen), API_MIN of them exactly as many, and whose
sizes rise and fall with the source's (correlation of the logarithms at least CORR_MIN: a newer library build is
larger, its functions in proportion). A run that fits at two places, or two sources that give one place different
names, names nothing there. Every name records the source, the run, the argument counts that agreed and the size
correlation.

Dynamite Cop (ADXF 5.42, December 1998): no source holds ADXF code (Power Stone 2 names its ADXF functions only in
game.json, the maps give names and order only), and the newer builds' code is too different for the similarity
signal (0.47 to 0.67), so neither the unique tier nor the order pass reached its ADXF object; the object's 29
functions line up with the Crazy Taxi map's adxf_wait_1ms .. ADXF_GetFileRange (its ADXF_Open reads one argument
register of the kit's two).

Nearest existing: liborder.propagate - order between named anchors, each place with one more signal from a source's
code; an object no source holds code of has neither anchors nor that signal.
"""
import collections
import json
import math
import re

import liborder

API_MIN = 6       # kit functions in a run, each agreeing in argument count
RUN_MIN = 12      # functions in a run
CORR_MIN = 0.85   # size correlation (logarithms of instruction counts)


def arity(proto):
    """The number of parameters of a C prototype, None for a variadic one."""
    inner = proto.rsplit(")", 1)[0].split("(", 1)[-1].strip()
    if "..." in inner:
        return None
    if inner in ("", "void"):
        return 0
    depth, n = 0, 1
    for ch in inner:
        depth += ch == "("
        depth -= ch == ")"
        n += ch == "," and depth == 0
    return n


def game_arity(img, addr):
    """The prepared signature's argument count (harness meta.json), None when the function was never prepared."""
    try:
        meta = json.loads((img.ws / "harness" / addr / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return arity(meta.get("signature") or "")


def corr(xs, ys):
    xs = [math.log(max(1, v)) for v in xs]
    ys = [math.log(max(1, v)) for v in ys]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    sy = math.sqrt(sum((b - my) ** 2 for b in ys))
    return sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / (sx * sy) if sx and sy else 0.0


def runs(rows, groups, taken, kit):
    """[(j0, j1)] of the source's rows: consecutive named rows of one family, no name taken, API_MIN kit functions."""
    out, j = [], 0
    while j < len(rows):
        fam = liborder.family(rows[j][1]) if rows[j][1] else None
        k = j
        while k < len(rows) and rows[k][1] and liborder.family(rows[k][1]) == fam and groups.of(rows[k][1]) not in taken:
            k += 1
        if fam and k - j >= RUN_MIN and sum(groups.of(rows[x][1]) in kit for x in range(j, k)) >= API_MIN:
            out.append((j, k))
        j = max(k, j + 1)
    return out


def best_window(rows, s, e, d, ar, sizes, groups, kit):
    """The longest stretch inside rows s..e on diagonal d (then the best correlated) with RUN_MIN functions, API_MIN
    exact argument counts and sizes correlating CORR_MIN: (i0, j0, length, agreeing, correlation) or None. The run's
    ends often hold functions of another build (an Init the older library keeps elsewhere)."""
    exact = [groups.of(rows[x][1]) in kit and ar[x + d] == kit[groups.of(rows[x][1])] for x in range(s, e)]
    best = None
    for a in range(s, e - RUN_MIN + 1):
        for b in range(a + RUN_MIN, e + 1):
            n = sum(exact[a - s:b - s])
            if n < API_MIN:
                continue
            c = corr([sizes[x + d] for x in range(a, b)], [rows[x][2] for x in range(a, b)])
            if c >= CORR_MIN and (best is None or (b - a, c) > (best[2], best[4])):
                best = (a + d, a, b - a, n, round(c, 3))
    return best


def segments(rows, j0, j1, seq, free, ar, sizes, groups, kit):
    """{(i0, j0, length, kit agreeing, correlation)}: stretches on one diagonal where the run fits."""
    by_ar = collections.defaultdict(list)
    for i, a in enumerate(ar):
        if free[i] and a is not None:
            by_ar[a].append(i)
    diags = {i - j for j in range(j0, j1) if groups.of(rows[j][1]) in kit
             for k in range(kit[groups.of(rows[j][1])] + 1) for i in by_ar.get(k, ())}
    out = set()
    for d in diags:
        j, start, agree = j0, None, 0
        while j <= j1:
            i = j + d
            ok = j < j1 and 0 <= i < len(seq) and free[i]
            g = groups.of(rows[j][1]) if j < j1 else None
            if ok and g in kit and (ar[i] is None or ar[i] > kit[g]):  # an argument never read is not seen
                ok = False
            if ok:
                start = j if start is None else start
                agree += g in kit and ar[i] == kit[g]
            else:
                if start is not None and j - start >= RUN_MIN and agree >= API_MIN:
                    best = best_window(rows, start, j, d, ar, sizes, groups, kit)
                    if best:
                        out.add(best)
                start, agree = None, 0
            j += 1
    return out


def name_objects(img, pl, named, orders, groups, kit_protos):
    """Adds the api tier's names to named; returns how many. kit_protos: {name: prototype} (libwrite.kit_protos)."""
    kit = {groups.of(n): arity(p) for n, p in kit_protos.items() if arity(p) is not None}
    seq = sorted(img.functions, key=lambda a: int(a, 16))
    free = [a in pl and a not in named for a in seq]
    ar = [game_arity(img, a) if free[i] else None for i, a in enumerate(seq)]
    sizes = [int(img.functions[a]["bytes"]) // 2 for a in seq]
    taken = {groups.of(r["name"]) for r in named.values()}
    said = collections.defaultdict(dict)  # place -> {name: [evidence]}
    for label, rows in orders.items():
        for j0, j1 in runs(rows, groups, taken, kit):
            segs = segments(rows, j0, j1, seq, free, ar, sizes, groups, kit)
            per_run = collections.defaultdict(list)
            for s in segs:
                per_run[s[1]].append(s)
            for start, ss in per_run.items():
                if len({s[0] for s in ss}) != 1:  # the same stretch fits at two places: nothing named
                    continue
                i0, j, n, agree, c = max(ss, key=lambda s: s[2])
                why = (f"{label} {rows[j][0]}..{rows[j + n - 1][0]} ({rows[j][1]} .. {rows[j + n - 1][1]}): "
                       f"{n} functions in order, {agree} kit functions agree in argument count, sizes correlate {c}")
                for k in range(n):
                    said[seq[i0 + k]].setdefault(groups.of(rows[j + k][1]), []).append(why)
    owner = collections.Counter(next(iter(ns)) for ns in said.values() if len(ns) == 1)
    added = 0
    for a, ns in sorted(said.items()):
        if len(ns) != 1:
            continue
        g, why = next(iter(ns.items()))
        if owner[g] != 1 or g in taken:
            continue
        named[a] = {"name": g, "tier": "api", "variant": None, "agree": 1, "evidence": {"api": sorted(set(why))}}
        taken.add(g)
        added += 1
    return added
