"""Alias groups and the order-and-context pass of libmatch.py.

Alias groups: names two different sources (games or reference maps) give to the same function are one group, so a
place is neither ambiguous between them nor "wrong" under the other name. The same function means: equal masked words
and constants (libmatch's key), from two different sources (twins inside one program are two functions, never one),
the named callees agreeing at every slot both name (as groups, so Shc_DivLs and Shc_DivS32 callers join too), and at
least MIN_WORDS instructions, one callee that agrees or a hardware register constant (a 2-instruction stub that returns
0 is many functions; one that reads the TMU0 counter is one). A
group's name: one a kit SDK module defines (so the port uses the kit's), else one a reference map gives (Sega's own
spelling), else the one most sources use, else the first in order.

Order and context: Sega's library objects keep their relative order in every program linked with them (syHwInit,
syHwInit2, syHwFinish contiguous in all four named games; Sy_Timer*, syTmr*, syCache* one run below them). From the
places named so far, and the places whose masked code (HASH_MIN instructions or more) is unique in the game and in a
source (anchors by code alone: no name needed on either side), a place between two anchors gets the name a source holds
at the same rank between them, when the source holds as many functions between them as the game does (ORDER_SPAN at
most). Every
source that gives a name must give the same group, the group must be unnamed in the game, and at least one independent
signal must agree:
  sim     masked-word similarity (difflib, literal-pool displacements masked too) with a variant of the name, at least
          SIM_STRONG (SIM_MIN at level 3);
  callee  a callee the place calls is named with a name the group's variants call;
  caller  a named function that calls the place has variants that call the group;
  hw      the place's hardware register constants (0x005f..-0x009f.., P4 0xff..) equal a variant's, at least one;
  size    the instruction count within SIZE_TOL of a variant's (level 5 only: weak alone).
A place under MIN_WORDS instructions (a stub, a tail-jump thunk) counts only callee, caller and hw: its code says nothing.
A place whose named callees and the group's callees are both known and share none is refused. Levels (libmatch.py
check --level): 0 unique only, 1 + calls, 2 + order with sim>=SIM_STRONG/callee/caller/hw, 3 sim>=SIM_MIN, 4 + one
anchor (rank at most ONE_SIDE from it), 5 + size. Every name records its evidence. Leave-one-out over the four named
games (2026-12-06): level 2 627 right, 0 wrong; level 3 adds the first wrong (Spawn's Km_ResetVertexBuffers named
kmDiscardVertexBuffer at similarity 0.8), so the default is 2. A "moved pool" tier (code equal but for literal-pool
displacements, one agreeing callee) was tried and dropped: Kamui's callback setters differ only in the global they
store to, and it named three of them wrong. Between two anchors whose counts differ (a library build with a function
more or fewer there), a place is ranked by the one source row there whose code equals its own but for the
literal pool, when no other place there equals that row (Dynamite Cop's syHwInit: one function more before
syHwInit2 than the Memory Card Utility's object); the signals above still decide.

Nearest existing: libmatch.match - exact matches and the calls tier, no notion of order or near code; core/xmatch.match -
near matches by 4-grams between two projects, no names' order and no second signal.
"""
import collections
import difflib
import hashlib
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from core import xmatch  # noqa: E402

MIN_WORDS = 8
SIM_STRONG, SIM_MIN, SIZE_TOL = 0.9, 0.75, 0.25
ORDER_SPAN, ONE_SIDE = 24, 2
HASH_MIN = 4  # an anchor by code alone needs this many instructions (and to be unique on both sides)
DEFAULT_LEVEL = 2


def game_of(source):
    """The game (or reference) a source label belongs to: Spawn's main and ovl workspaces are one game."""
    return source.split("/", 1)[0]


def family(name):
    """A library name's family: the prefix before the first underscore (ADXF_Open and adxf_read_sj32 are adxf), else
    the leading lower-case letters (gdFsOpen: gd, kmSetVertex: km)."""
    head = name.split("_", 1)[0]
    if "_" in name and (head.isupper() or head.islower()):
        return head.lower()
    m = re.match(r"[a-z]+", name)
    return m.group(0) if m else head.lower()


def fn(slot):
    """A slot's address as the catalog keys functions: the cached (P1) form, whatever mirror the code wrote
    (Dynamite Cop calls through 0c0c0034, its catalog says 8c0c0034)."""
    return f"{(slot & 0x1FFFFFFF) | 0x80000000:08x}"


LAYOUT_MIN_WORDS, LAYOUT_SPAN = 4, 0x1000


def same_layout(a, place, v):
    """True when a short place's every address slot lies at the same distance from it as the source variant's slots
    from the source's address, within LAYOUT_SPAN (one library object) and none at the place itself: the code around it
    is laid out as in the source build. Dynamite Cop, 2026-12-08: Shc_QuickMoveWords and ...R3, 6 instructions each,
    load a jump table 0x160 bytes past themselves as Spawn's do; refused as stubs, they stayed logging stubs and the
    boot's struct copies never happened. A stub's slot points wherever its game put the target."""
    s, t = list(place[1]), list(v.get("slots") or ())
    if place[2] < LAYOUT_MIN_WORDS or not s or len(s) != len(t) or not v.get("addr"):
        return False
    pa, va = int(a, 16) & 0x1FFFFFFF, int(v["addr"], 16) & 0x1FFFFFFF
    return all(0 < abs((x & 0x1FFFFFFF) - pa) <= LAYOUT_SPAN and (x & 0x1FFFFFFF) - pa == (y & 0x1FFFFFFF) - va
               for x, y in zip(s, t))


def is_hw(v):
    p = v & 0x1FFFFFFF
    return v >= 0xFF000000 or (0x005F0000 <= p < 0x00A00000 and v >> 29 in (0, 4, 5))


class Groups:
    def __init__(self, variants, kit=frozenset(), min_words=MIN_WORDS):
        self.parent = {}
        by_key = collections.defaultdict(list)
        for v in variants:
            self.find(v["name"])
            by_key[(v["words"], tuple(map(tuple, v["consts"])))].append(v)
        for _ in range(3):
            for vs in by_key.values():
                for i, x in enumerate(vs):
                    for y in vs[i + 1:]:
                        if game_of(x["source"]) != game_of(y["source"]) and self.same(x, y, min_words):
                            self.union(x["name"], y["name"])
        members = collections.defaultdict(set)
        for n in list(self.parent):
            members[self.find(n)].add(n)
        uses = collections.Counter()
        refs = set()
        for v in variants:
            uses[v["name"]] += 1
            if v["source"].startswith("ref:"):
                refs.add(v["name"])
        self.name = {}
        for root, ns in members.items():
            best = sorted(ns, key=lambda n: (n not in kit, n not in refs, -uses[n], n))[0]
            for n in ns:
                self.name[n] = best
        self.members = {self.name[r]: sorted(ns) for r, ns in members.items()}

    def find(self, n):
        self.parent.setdefault(n, n)
        while self.parent[n] != n:
            self.parent[n] = self.parent[self.parent[n]]
            n = self.parent[n]
        return n

    def union(self, a, b):
        self.parent[self.find(a)] = self.find(b)

    def same(self, x, y, min_words):
        if x["name"] == y["name"]:
            return False
        agree = 0
        for i, cn in x["callees"].items():
            other = y["callees"].get(i)
            if other is not None:
                if self.find(cn) != self.find(other):
                    return False
                agree += 1
        hw = any(c[0] == 4 and is_hw(c[1]) for c in x["consts"])  # equal keys: equal constants
        return agree > 0 or hw or len(x["words"]) // 4 >= min_words

    def of(self, n):
        return self.name.get(n, n)

    def aliases(self, n):
        return self.members.get(self.of(n), [n])


def toks(hexwords):
    """Instruction words for the similarity, a PC-relative load's displacement masked too (mov.w/mov.l @(disp,PC),
    mova): where the literal pool sits moves with every build, and the value loaded is a constant or a slot already."""
    return [w[:2] + "00" if w[0] in "9d" or w[:2] == "c7" else w for w in (hexwords[i:i + 4]
                                                                          for i in range(0, len(hexwords), 4))]


class Facts:
    """What the sources say about each group: its variants' words, hardware constants and callees; who calls it."""

    def __init__(self, variants, groups):
        self.words = collections.defaultdict(list)
        self.hw = collections.defaultdict(list)
        self.calls = collections.defaultdict(set)
        for v in variants:
            g = groups.of(v["name"])
            self.words[g].append(v["words"])
            self.hw[g].append(frozenset(c[1] for c in v["consts"] if c[0] == 4 and is_hw(c[1])))
            self.calls[g] |= {groups.of(c) for c in v["callees"].values()}

    def sim(self, g, words):
        best, mine = 0.0, toks(words)
        for w in self.words.get(g, ()):
            if 0.5 <= len(w) / max(1, len(words)) <= 2:
                best = max(best, difflib.SequenceMatcher(None, toks(w), mine, autojunk=False).ratio())
        return best

    def same(self, g, words):
        """A variant of g whose code equals words but for its literal-pool displacements (and branch targets)."""
        mine = toks(words)
        return any(len(w) == len(words) and toks(w) == mine for w in self.words.get(g, ()))

    def size_ok(self, g, n):
        return any(abs(len(w) // 4 - n) <= SIZE_TOL * max(n, len(w) // 4) for w in self.words.get(g, ()))


def keyhash(words, consts):
    """A short hash of a masked key (words hex, consts), for order anchors that need no name."""
    return hashlib.sha1((words + repr([tuple(c) for c in consts])).encode()).hexdigest()[:12]


def order_rows(img, names, addrs=None):
    """[[addr, name or None, words, key hash or None]] of a program's functions in address order (no hash without code)."""
    rows = []
    for a in addrs if addrs is not None else sorted(img.functions, key=lambda x: int(x, 16)):
        got = xmatch.normalize(img, a) if img.data else None
        h = keyhash("".join(f"{w:04x}" for w in got[0]), got[1]) if got and len(got[0]) >= HASH_MIN else None
        rows.append([a, names.get(a), int(img.functions[a]["bytes"]) // 2, h])
    return rows


def signals(t, g, pl, named, callers, facts, groups, level):
    """{signal: detail} that agree for naming place t with group g, or None when its callees disagree."""
    key, slots, n = pl[t]
    out = {}
    mine = {groups.of(named[fn(s)]["name"]) for s in slots if fn(s) in named}
    theirs = facts.calls.get(g, set())
    if mine and theirs and not mine & theirs:
        return None
    if mine & theirs:
        out["callee"] = sorted(mine & theirs)
    up = sorted(groups.of(named[c]["name"]) for c in callers.get(t, ()) if c in named
                and g in facts.calls.get(groups.of(named[c]["name"]), ()))
    if up:
        out["caller"] = up
    hw = frozenset(c[1] for c in key[1] if c[0] == 4 and is_hw(c[1]))
    if hw and hw in facts.hw.get(g, ()):
        out["hw"] = [f"{x:08x}" for x in sorted(hw)]
    if n < MIN_WORDS:  # a stub or a thunk looks like many functions: only calls or constants tell them apart
        return out
    s = facts.sim(g, key[0])
    if s >= (SIM_MIN if level >= 3 else SIM_STRONG):
        out["sim"] = round(s, 3)
    if level >= 5 and facts.size_ok(g, n):
        out["size"] = n
    return out


def liborder_hash(place):
    key = place[0]
    return keyhash(key[0], key[1]) if place[2] >= HASH_MIN else None


def propagate(img, pl, named, cands, orders, groups, facts, level):
    """Names places by order and context (see the module docstring); adds to named, returns how many."""
    seq = sorted(img.functions, key=lambda a: int(a, 16))
    idx = {a: i for i, a in enumerate(seq)}
    callers = collections.defaultdict(set)
    for a, (_, slots, _) in pl.items():
        for s in slots:
            if fn(s) in idx:
                callers[fn(s)].add(a)
    mine = collections.Counter(liborder_hash(pl[a]) for a in pl)
    src = []
    for label, rows in orders.items():
        at, hs = collections.defaultdict(list), collections.Counter(r[3] for r in rows if len(r) > 3 and r[3])
        for i, r in enumerate(rows):
            if r[1]:
                at[groups.of(r[1])].append(i)
        by_hash = {r[3]: i for i, r in enumerate(rows) if len(r) > 3 and r[3] and hs[r[3]] == 1}
        hpos = {idx[a]: by_hash[liborder_hash(pl[a])] for a in pl
                if a in idx and mine[liborder_hash(pl[a])] == 1 and liborder_hash(pl[a]) in by_hash}
        src.append((label, rows, {g: p[0] for g, p in at.items() if len(p) == 1}, hpos))
    added = 0
    changed = True
    while changed:
        changed = False
        taken = {groups.of(r["name"]) for r in named.values()}
        anchor = {idx[a]: groups.of(r["name"]) for a, r in named.items() if a in idx}
        for t in seq:
            if t in named or t not in pl:
                continue
            i = idx[t]
            got, why, lo, hi = set(), [], None, None
            for label, rows, pos, hpos in src:
                def at(j):  # the source's position of the game's function j: by its name, else by its code alone
                    p = pos.get(anchor[j]) if j in anchor else None
                    return p if p is not None else hpos.get(j)
                lo = next((j for j in range(i - 1, max(-1, i - ORDER_SPAN), -1) if at(j) is not None), None)
                hi = next((j for j in range(i + 1, min(len(seq), i + ORDER_SPAN)) if at(j) is not None), None)
                sp = at(lo) if lo is not None else None
                sq = at(hi) if hi is not None else None
                if sp is not None and sq is not None and sq - sp == hi - lo:
                    r = sp + i - lo
                elif sp is not None and sq is not None and sq > sp and pl[t][2] >= MIN_WORDS:
                    # the game holds a function more or fewer between the anchors: the one source row there whose
                    # code equals this place's but for the literal pool, when no other place there equals it
                    m = [k for k in range(sp + 1, sq) if rows[k][1] and facts.same(groups.of(rows[k][1]), pl[t][0][0])]
                    if len(m) != 1 or sum(seq[j] in pl and facts.same(groups.of(rows[m[0]][1]), pl[seq[j]][0][0])
                                          for j in range(lo + 1, hi)) != 1:
                        continue
                    r = m[0]
                elif level >= 4 and sp is not None and i - lo <= ONE_SIDE and (sq is None or sq - sp > i - lo):
                    r = sp + i - lo
                elif level >= 4 and sq is not None and hi - i <= ONE_SIDE and (sp is None or sq - sp > hi - i):
                    r = sq - (hi - i)
                else:
                    continue
                if 0 <= r < len(rows) and rows[r][1]:
                    got.add(groups.of(rows[r][1]))
                    why.append(f"{label} {rows[r][0]} (between {rows[sp][0] if sp is not None else '-'} and "
                               f"{rows[sq][0] if sq is not None else '-'})")
            if len(got) != 1:
                continue
            g = next(iter(got))
            if g in taken or (t in cands and g not in {groups.of(v["name"]) for v in cands[t]}):
                continue
            sig = signals(t, g, pl, named, callers, facts, groups, level)
            if not sig:
                continue
            named[t] = {"name": g, "tier": "order", "variant": None, "agree": len(sig), "evidence": {"order": why, **sig}}
            taken.add(g)
            anchor[i] = g
            added += 1
            changed = True
    return added
