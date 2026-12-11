"""Which register each function of the executable returns its result in: r3 (an integer or pointer), f1 (a float),
or neither. DP's meta gives this for the functions it has harnesses for; for the rest a call site cannot tell from
its own code alone, since the generic form passes every argument register and so both r3 and f1 look read after
nearly every call.

The answer comes from each function's own body. Forward over its blocks, it tracks which of r3 / f1 its own code
wrote last: an instruction writing r3 makes it 'r', one writing f1 makes it 'f'. A call leaves only the callee's
result meaningful (the ABI's volatile registers are garbage after it), so it sets the state to the callee's own
answer ('r', 'f', or nothing for a void or unknown callee). The states that reach the returns decide:
  only 'r' (or nothing)  -> 'r'          only 'f' (or nothing)  -> 'f'
  nothing at all         -> 'v'          both 'r' and 'f'       -> '?' (the caller keeps its own rule)
A write leaves the other register's result standing: a path that ends with both holding one agrees with either answer,
and alone it takes the one written last.
Callees' answers feed their callers, so the whole executable is iterated until nothing changes. A value the caller
left untouched in r3 (an identity function) counts as nothing: the analysis never guesses a result that the
function's own code did not produce. A callee with no answer yet (one analysed later, or a recursion's other half)
holds its path back until it has one, rather than making it '?': Full Auto's pad reader 820d9e00 and 820da1d8 call each
other, each read the other's '?', and 820d9e00's float result was never handed back, so its title never saw Start.
The port kit also translates functions off the catalogue (a call target inside a catalogue function, or a leaf the
catalogue lacks); given their bodies (analyse's body_of), they join the rounds like any other function.
"""
import hashlib
import json
import os
import pathlib
import time

from .ir import CallS, Ret
from .translate import Clobber, FunctionTranslator, Signature, TranslateError

ROUNDS = 12


def summarise(blocks, port=False):
    """Per block: the events in order, ('w', 'r'|'f') for an own write or ('c', target address or None) for a call;
    then the successor labels and whether the block returns. port: the entry block only copies the argument registers
    in, which is not a write of a result (a constructor that leaves r3 alone is void; read as an 'f' function it made
    its caller's r3 zero). A jump table's default (a computed tail call for a value none of its cases name) is not
    summarised: the cases are this function's own labels, and its unknown call read as '?' in every case after it (Full
    Auto's 820d9e00, a float function, came out '?')."""
    out = {}
    for n, b in enumerate(blocks):
        ev = []
        sts = [] if port and n == 0 else list(b.stmts)
        for s in sts:
            if isinstance(s, CallS):
                t = s.target
                ev.append(("c", t.v & 0xFFFFFFFF if hasattr(t, "v") else None))
            elif not isinstance(s, Clobber):
                w = s.writes()
                if "r3" in w:
                    ev.append(("w", "r"))
                if "f1" in w:
                    ev.append(("w", "f"))
            if isinstance(s, Ret):
                ev.append(("ret", None))
        succ = list(b.term.succs())
        if isinstance(b.term, Ret):
            ev.append(("ret", None))
        out[b.label] = (ev, succ)
    return out


_BOTH = {"r": "rf", "f": "fr"}   # both registers hold a result; the key is the one written last


def _over(state, reg):
    """reg ('r' or 'f') written over state: the other register's result stays (an argument set up in r3 for a call that
    keeps f1 leaves f1's float the result: Full Auto's 820da1d8)."""
    other = "f" if reg == "r" else "r"
    return _BOTH[reg] if state in (other, _BOTH[other], _BOTH[reg]) else reg


def answer(summary, entry, kinds, keeps=None, pending=()):
    """The function's answer given its callees' current answers; pending: the functions analysed here (a call to one
    with no answer yet stops that path until a later round gives it one)."""
    state = {entry: {None}}
    work = [entry]
    rets = set()
    while work:
        lab = work.pop()
        ev, succ = summary[lab]
        cur = set(state[lab])
        for k, x in ev:
            if k == "w":
                cur = {_over(s, x) for s in cur} if cur else set()
            elif k == "c":
                c = kinds.get(x)
                if c is None and x in pending:
                    cur = set()
                    continue
                if keeps is not None:
                    if c == "v" and "r3" in keeps.get(x, ()):           # the port kit (keeps.py): r3 is what it was
                        continue
                    if c in (None, "?"):                                # a wrapper of an import or a pointer call may pass its result on: not void, the caller reads what it reads
                        cur = {"?"}
                        continue
                cur = {c if c in ("r", "f") else None}
            else:
                rets |= cur
        for s in succ:
            if s not in summary:
                continue
            old = state.get(s, set())
            if not cur <= old:
                state[s] = old | cur
                work.append(s)
    rets.discard(None)
    if "?" in rets:
        return "?"
    if not rets:
        return "v"
    sure = rets & {"r", "f"}            # a path where only one register holds a result decides; one holding both agrees with either
    if len(sure) == 1:
        return sure.pop()
    if sure:
        return "?"
    return {"rf": "r", "fr": "f"}[rets.pop()] if len(rets) == 1 else "?"


KEEP = 4  # cache files of each kind kept per cache folder (other checkouts' translator code may share the folder)
_CODE = []


def code_hash():
    """This translator's own code (every xenontranslate/*.py): a cache made by other code is never read."""
    if not _CODE:
        h = hashlib.sha256()
        for p in sorted(pathlib.Path(__file__).resolve().parent.glob("*.py")):
            h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
        _CODE.append(h.hexdigest()[:16])
    return _CODE[0]


def summaries_key(ws, port=False):
    """The executable, the function bodies, the target facts and the translator's code (and the port kit's reading of the entry block)."""
    return hashlib.sha256(pathlib.Path(ws.binary).read_bytes() + repr(ws.facts).encode() +
                          json.dumps(sorted(ws.bodies.items())).encode() + code_hash().encode() + (b"port" if port else b"")).hexdigest()[:16]


def summaries_path(ws, cache_dir, port=False):
    return pathlib.Path(cache_dir) / f"summaries_{summaries_key(ws, port)}.json"


def _write(path, data):
    """Whole or absent (workers may write it at once); older files of its kind beyond KEEP go."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    for attempt in range(40):  # Windows refuses the replace while another worker reads the file
        try:
            os.replace(tmp, path)
            break
        except PermissionError:
            if attempt == 39:
                tmp.unlink(missing_ok=True)
                if not path.exists():
                    raise
                break  # a worker that wrote it first holds the same answer
            time.sleep(0.05)
    kind = path.name.split("_", 1)[0]
    old = sorted(path.parent.glob(f"{kind}_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]
    for p in old:
        p.unlink(missing_ok=True)


def code_summaries(ws, cache_dir=None, port=False):
    """{address: (entry label, summary)} of every function's own code, each built in the generic form (no meta):
    the slow part of analyse. Cached under cache_dir by the executable, the function bodies, the target facts and
    the translator's code, so it is built once per workspace (a new harness's meta changes only analyse's rounds)."""
    cache = summaries_path(ws, cache_dir, port) if cache_dir else None
    if cache and cache.exists():
        rows = json.loads(cache.read_text(encoding="utf-8"))  # (events as [kind, value] lists: answer reads either)
        return {int(a, 16): (e, sm) for a, (e, sm) in sorted(rows.items())}
    out = {}
    for ad, body in sorted(ws.bodies.items()):
        try:
            ft = FunctionTranslator(ws.dol, ad, Signature.generic_for(ad), ws.facts, body)
            blocks = ft.build()
        except (TranslateError, Exception):  # noqa: BLE001  (untranslatable: no answer)
            continue
        out[ad] = (blocks[0].label, summarise(blocks, port=port))
    if cache:
        _write(cache, {f"{a:08x}": v for a, v in out.items()})
    return out


def _fixed(ws, meta=True):
    """DP's meta answers: {address: kind} of every function whose harness signature is not generic. Only a function
    with a harness can have one (workspace.harnessed), so the other functions' signatures are not built (1.5 s).
    None when meta is off (the port kit): a meta's void only says the judge compares no result there (822c2cc8 is void in
    its meta and returns 1 to a caller that reads it), so the port takes each function's answer from its own body."""
    if not meta:
        return {}
    harnessed = getattr(ws, "harnessed", None)
    ads = sorted(set(ws.bodies) & harnessed()) if callable(harnessed) else sorted(ws.bodies)
    out = {}
    for ad in ads:
        sig = ws.signature(ad)
        if not sig.generic:
            out[ad] = "v" if sig.ret == "void" else "f" if sig.ret in ("f32", "f64") else "r"
    return out


def kinds_path(ws, cache_dir, fixed=None, meta=True, extra=None):
    """Where analyse keeps its answer: by the summaries' key, DP's meta answers and the summaries of the functions off the
    catalogue (every input of the rounds)."""
    fixed = _fixed(ws, meta) if fixed is None else fixed
    key = json.dumps(sorted(fixed.items())) + (json.dumps(sorted((f"{a:08x}", v) for a, v in extra.items())) if extra else "")
    f = hashlib.sha256(key.encode()).hexdigest()[:16]
    return pathlib.Path(cache_dir) / f"kinds_{summaries_key(ws, not meta)}_{f}.json"


def cached_kinds(ws, cache_dir, meta=True):
    """analyse's answer when cache_dir holds it for these very inputs, else None (no summaries read)."""
    try:
        rows = json.loads(kinds_path(ws, cache_dir, meta=meta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {int(a, 16): k for a, k in rows.items()}


def _calls(sm):
    return [x for ev, _ in sm.values() for k, x in ev if k == "c" and x is not None]


def off_catalogue(ws, code, body_of, port=False):
    """{address: (entry label, summary)} of the functions off the catalogue that summarised code calls and body_of gives a
    body for (the port kit's mid and leaf entries), and of what those call in turn. Without them a wrapper that tail-calls
    one read its answer as unknown: Too Human's acos 82a4d550 (li r4,1, then a branch to the shared acos/asin code at
    82a4d390, a leaf entry) came out '?', was written as an r3 function, and its float was dropped; the camera tween's slerp
    (8269cbe0) took acos as 0 and returned NaN every frame, so the player's turn (82621388) ignored the camera."""
    out, seen = {}, set(code)
    todo = sorted({x for _, sm in code.values() for x in _calls(sm)} - seen)
    while todo:
        ad = todo.pop()
        if ad in seen:
            continue
        seen.add(ad)
        body = body_of(ad)
        if not body:
            continue
        try:
            blocks = FunctionTranslator(ws.dol, ad, Signature.generic_for(ad), ws.facts, body).build()
        except (TranslateError, Exception):  # noqa: BLE001  (untranslatable: no answer, as in code_summaries)
            continue
        sm = summarise(blocks, port=port)
        out[ad] = (blocks[0].label, sm)
        todo += [x for x in _calls(sm) if x not in seen]
    return out


def analyse(ws, cache_dir=None, log=None, meta=True, keeps=None, body_of=None):
    """{address: 'r' | 'f' | 'v' | '?'} for every function in the workspace; DP's meta answers where it has one.
    Kept under cache_dir (cached_kinds): the rounds over every function ran again for each function translated.
    body_of(address) -> body or None: the port kit's finder for functions off the catalogue (off_catalogue)."""
    fixed = _fixed(ws, meta)
    code = extra = None
    if body_of is not None:
        code = code_summaries(ws, cache_dir, port=not meta)
        extra = off_catalogue(ws, {a: code[a] for a in ws.bodies if a in code}, body_of, port=not meta)
        if log:
            log(f"return kinds: {len(extra)} functions off the catalogue summarised")
    out = kinds_path(ws, cache_dir, fixed, extra=extra) if cache_dir else None
    if out is not None and out.exists():
        try:
            return {int(a, 16): k for a, k in json.loads(out.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError):
            pass
    summaries, entries = {}, {}
    code = code_summaries(ws, cache_dir, port=not meta) if code is None else code
    for ad in sorted(ws.bodies):
        if ad not in fixed and ad in code:
            entries[ad], summaries[ad] = code[ad]
    for ad, (e, sm) in sorted((extra or {}).items()):
        if ad not in fixed:
            entries[ad], summaries[ad] = e, sm
    kinds = dict(fixed)
    changed = []
    for rnd in range(ROUNDS):
        changed = []
        for ad, sm in summaries.items():
            k = answer(sm, entries[ad], kinds, keeps, summaries)
            if kinds.get(ad) != k:
                kinds[ad] = k
                changed.append(ad)
        if log:
            log(f"return kinds, round {rnd + 1}: {len(changed)} changed")
        if not changed:
            break
    for ad in changed:                  # still flipping (mutual recursion): no answer
        kinds[ad] = "?"
    if out is not None:
        _write(out, {f"{a:08x}": k for a, k in kinds.items()})
    return kinds


def ret_type(kind):
    return {"r": "u64", "f": "f64", "v": "void"}.get(kind)


__all__ = ["analyse", "ret_type", "Signature"]
