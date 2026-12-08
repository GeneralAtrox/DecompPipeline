"""Games and consoles that are never onboarded (reference_only.json beside this file): kept only as a source of content for another game
(Power Stone 1 for Power Stone 2), or not wanted at all (PlayStation 2). Names are compared by gm_data.norm, so "Power Stone" is not "Power Stone 2"."""
from pathlib import Path

import gm_data


def mark(rows):
    """Rows (gm_srvbatch.scan's) for a reference-only game or console become not selectable, with the reason as their state."""
    d = gm_data.read_json(Path(__file__).with_name("reference_only.json")) or {}
    games, cons = ({gm_data.norm(x) for x in d.get(k, [])} for k in ("games", "consoles"))
    for r in rows:
        if gm_data.norm(r["name"]) in games or gm_data.norm(r.get("con", "")) in cons:
            r.update(can=False, state=d.get("why") or "Reference only, not onboarded")
