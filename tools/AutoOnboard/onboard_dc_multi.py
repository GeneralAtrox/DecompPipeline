"""A Dreamcast game's program workspaces for the stages after the census: which workspaces the translate stage, the estimate and
GAPS.md cover, in what order, and GAPS.md for all of them (one row per program and the game's total).

The census (onboard_dc_programs.census_all) gives each program of the game its own workspace <project>/decomp-NAME beside the boot
file's <project>/decomp and records the result in .work/onboard/programs.json. programs() lists the ones to work on: the boot file's
workspace and every placed program or overlay that was scanned, largest first (by function count, then disc path: the order is fixed,
so a resumed run goes on at the same program). Sega's and ACCESS's own programs (kind "system": DreamPassport, MAIGO, ASK), files
that overlap the boot file and files with no usable load address have no workspace and are not in the list. A game with no other
program, and every other console, gets the one workspace <project>/decomp, so its stages run as they always did.

view(ctx, program) is the stage's context for one program: S.ws_of(view) is that workspace and view.tag ("" for the boot file's,
"_NAME" for the others) names its files in .work/onboard. Per-program results stay in each workspace's own state/; the game's
totals and the per-program rows are made from them by the stage that needs them (onboard_translate.totals, onboard_estimate.combine,
gaps_write).

Nearest existing: onboard_dc_programs.py - it makes the workspaces and runs their census; this is what the later stages take from it.
"""
import json
import pathlib

import onboard_dc_programs as P
import onboard_stages as S

KINDS = ("program", "overlay")  # what has a workspace of its own besides the boot file (dc_programs.classify's kinds)


class Program:
    def __init__(self, path, ws, kind, functions):
        self.path, self.ws, self.kind, self.functions = path, pathlib.Path(ws), kind, functions
        self.tag = "" if kind == "boot" else "_" + ws.name.removeprefix("decomp-")


def programs(project, console):
    """[Program], the workspaces of the game to work on, largest first. One entry (the boot file's, <project>/decomp) unless
    a Dreamcast census scanned other programs."""
    project = pathlib.Path(project)
    boot = Program("the boot file", project / "decomp", "boot", None)
    f = project / S.STATE_DIR / "programs.json"
    try:
        plist = json.loads(f.read_text(encoding="utf-8"))["programs"] if console == "dreamcast" else []
    except (OSError, ValueError, KeyError):
        plist = []
    others = [e for e in plist if e["kind"] in KINDS and e.get("scanned")]
    if not others:
        return [boot]
    out = []
    for e in others:
        ws = project / P.ws_name(e["path"])
        if not (ws / "state" / "catalog.json").is_file():
            raise S.StageError(f"{e['path']}: its workspace {ws} has no catalog, but the census scanned it",
                               [f"{ws / 'state' / 'catalog.json'}"], "autoonboard.py --from census")
        out.append(Program(e["path"], ws, e["kind"], e["functions"]))
    cat = json.loads((boot.ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]
    boot_e = next((e for e in plist if e["kind"] == "boot"), {})
    boot.path, boot.functions = boot_e.get("path", boot.path), len(cat)
    return sorted([boot] + out, key=lambda p: (-p.functions, p.path))


class ProgCtx:
    """The stage's context for one program: the game's own, with prog_ws (onboard_stages.ws_of) and tag set."""

    def __init__(self, ctx, program):
        self._ctx, self.prog_ws, self.tag, self.program = ctx, program.ws, program.tag, program

    def __getattr__(self, name):
        return getattr(self._ctx, name)


def view(ctx, program):
    return ProgCtx(ctx, program)


def pass_state(n, ws):
    """'finished', 'partial (...)' or 'not started': where a workspace's translate pass stands, from its build's numbers."""
    started = (pathlib.Path(ws) / "state" / "wave_game.json").is_file() and n.get("scope")
    return "not started" if not started else f"partial ({n['partial']})" if n.get("partial") else "finished"


def gaps_write(ws, console, out, name=None):
    """GAPS.md at out for the game of workspace ws (its boot workspace): onboard_gaps.write for one program; for several, the
    game's totals and a row per program first, then each program's own report (headings one level down), then the disc's
    program list. Returns the numbers for a verdict (the totals, "programs" as rows)."""
    import onboard_gaps as G
    ws = pathlib.Path(ws)
    progs = programs(ws.parent, console)
    if len(progs) == 1:
        return G.write(ws, console, out, name)
    built = [(p,) + G.build(p.ws, console, name, boot_run=p.kind == "boot") for p in progs]
    keys = ("scope", "translated", "not translated", "refused/unjudged", "not tried")
    tot = {k: sum(n[k] for _, _, n in built) for k in keys}
    rows = {p.path: {"workspace": p.ws.name, "state": pass_state(n, p.ws), **{k: n[k] for k in keys}} for p, _, n in built}
    head = [f"# Gaps: {name or ws.parent.name} ({console})", "",
            f"The game has {len(progs)} program workspaces, each translated and counted on its own (a loader and the game can "
            "have functions at the same address). Totals first, then each program's report.", "",
            "## The game's totals", "", "| program | workspace | translator pass | scope | translated | not translated | "
            "refused or not judged | not tried |", "|---|---|---|---|---|---|---|---|"]
    head += [f"| {path} | {r['workspace']} | {r['state']} | " + " | ".join(str(r[k]) for k in keys) + " |"
             for path, r in rows.items()]
    head += ["| **the game** | | " + ("finished" if all(r["state"] == "finished" for r in rows.values()) else "PARTIAL: "
             + ", ".join(f"{path} {r['state']}" for path, r in rows.items() if r["state"] != "finished")) + " | "
             + " | ".join(f"**{tot[k]}**" for k in keys) + " |"]
    body = []
    for p, text, n in built:
        body += ["", f"## Program {p.path} ({p.kind}, {p.ws.name})", ""] + [
            "#" + ln if ln.startswith("#") else ln for ln in text[2:]]
    text = head + body + P.gap_lines(ws, tabled=True)
    pathlib.Path(out).write_text("\n".join(text) + "\n", encoding="utf-8", newline="\n")
    boot = next(n for p, _, n in built if p.kind == "boot")
    top = max(((n["top reason"], n["not translated"], p.path) for p, _, n in built), key=lambda x: x[1])
    unfinished = [path for path, r in rows.items() if r["state"] != "finished"]
    kit = [n["kit gaps"] for _, _, n in built if isinstance(n.get("kit gaps"), int)]
    return {**boot, **tot, "kit gaps": sum(kit) if kit else "not known", "top reason": f"{top[2]}: {top[0]}",
            **({"partial": f"{len(unfinished)} of {len(progs)} programs not finished: " + ", ".join(unfinished)}
               if unfinished else {}), "programs": rows}
