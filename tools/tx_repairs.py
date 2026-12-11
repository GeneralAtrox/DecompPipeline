"""The NOVECTORS pass's repair limit (tools/wave_game.py Run.novectors): a function whose oracle tries ran out of input
repairs is listed in its project.json "oracle_limits" with "repairs" (core/oracle_limits, TcRepair.cap) before it is
prepared again, so that re-prepare can make the vectors the default limit never lets through.

Why: a function walking a table of pointers dereferences every entry, and each entry the vector generator filled with a
small number (TcInputs.genChunk: half its words) costs one repair. Sonic Adventure 2's EVENT overlay, 2026-12-10: one
function reads about twenty such entries; at 12 repairs a vector 12 of 2,390 dev tries and 0 of 384 hidden were valid
(every example "fault: read ... after 12 repair(s)"), the widened re-prepare did no better and it was recorded
NEEDS_INPUTS. With 48 repairs a vector: 192 of 199 dev and 48 of 50 hidden valid, all 56 blocks hit.

The rule (capped): the harness's oracle_summary.json examples (TcRepair.describe) mostly end at a repair cap (12, or 32
in the wide rescue), and faults are most of the invalid tries. A function is listed once (an entry with "repairs" is
never listed again), so one still short after its re-prepare is NEEDS_INPUTS as before. A NEEDS_INPUTS row the pass
recorded before this rule existed gets that one re-prepare too (lift's return). SH-4 workspaces only: the other
oracles have no per-function limits.

Nearest existing: wave_game.Run.novectors - re-prepares with more vectors and another seed, which cannot help a try
that runs out of repairs (wave_game.py is over its size cap: the rule lives here); core/oracle_limits - the
per-function limits, until now listed by hand.
"""
import json
import pathlib
import re

REPAIRS = 48  # 2.4 x the entries of the walk that showed the need; core/oracle_limits allows up to 64
CAPS = (12, 32)  # TcVectors.MAX_REPAIRS, MAX_REPAIRS_RESCUE
AFTER = re.compile(r"after (\d+) repair\(s\)")
SH4 = "dreamcast_sh4"


def capped(summary):
    """Whether an oracle_summary.json says the tries ran out of repairs (module notes)."""
    ex = summary.get("examples") or []
    got = [int(m[1]) for e in ex if (m := AFTER.search(e))]
    inv = summary.get("invalid") or {}
    faults = sum(n for why, n in inv.items() if why.startswith("fault"))
    return len(got) >= 2 and 2 * sum(1 for n in got if n in CAPS) >= len(ex) and 2 * faults >= sum(inv.values())


def lift(ws, scope, rows, tried):
    """Lists in ws's project.json every NOVECTORS or NEEDS_INPUTS function of scope whose harness shows the repair cap
    and has no "repairs" yet; returns those of them already tried (NEEDS_INPUTS), for the pass to prepare once more."""
    ws = pathlib.Path(ws)
    pj = ws / "project.json"
    cfg = json.loads(pj.read_text(encoding="utf-8"))
    if cfg.get("target") != SH4:
        return []
    lims = cfg.get("oracle_limits") or {}
    new = {}
    for a in scope:
        if (rows.get(a) or ("",))[0] not in ("NOVECTORS", "NEEDS_INPUTS") or "repairs" in (lims.get(a) or {}):
            continue
        try:
            s = json.loads((ws / "harness" / a / "oracle_summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if capped(s):
            old = lims.get(a) or {}
            why = (f"{old['why']}; " if old.get("why") else "") + (
                f"tools/tx_repairs.py: {s.get('dev_valid')}/{s.get('dev_tried')} dev and {s.get('hidden_valid')}/"
                f"{s.get('hidden_tried')} hidden tries valid, most ending at the repair cap")
            new[a] = dict(old, repairs=REPAIRS, why=why)
    if not new:
        return []
    cfg["oracle_limits"] = dict(lims, **new)
    text = pj.read_text(encoding="utf-8")
    second = text.split("\n", 2)[1] if text.count("\n") > 1 else "  "
    nl = "\r\n" if "\r\n" in text else "\n"
    pj.write_text(json.dumps(cfg, indent=len(second) - len(second.lstrip()) or 2) + "\n", encoding="utf-8", newline=nl)
    return [a for a in new if a in tried]
