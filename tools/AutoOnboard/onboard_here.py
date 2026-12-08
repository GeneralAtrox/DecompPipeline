"""Which onboarding verdicts hold on this machine. A stage's verdict file says "ok", but the stages extract and census leave their
output in the game's workspace (decomp/project.json, decomp/state/catalog.json), which lives on one machine. Verdicts made on laptop2
and copied here used to make a run on this laptop say "every stage is already done" in a second and build nothing (PenPen,
2026-12-02 21:40), and the next step then failed for want of decomp/project.json.

view(): for a run here (not --host), a done extract or census whose output is missing here counts as not done, so the run makes it
here for real. Unless --fresh-here is given, it refuses when the workspace lives on another machine (the verdict was made there, or
this machine's .work/workspace.json says a move took it away): building a second copy here would leave the prepared work there unused,
and the Game Monitor's move brings that work instead.

Nearest existing: autoonboard.plan - it resumes at the first verdict that is not done and never looks at the files; autoonboard.py is
over its line limit, so the check lives here and main() calls it once.
"""
import json
import pathlib

import onboard_stages as S

OUTPUT = {"extract": "project.json", "census": "state/catalog.json"}  # in the workspace, S.ws_of: decomp/
DONE = ("ok", "not-applicable")


def view(project, verdicts, remote, fresh):
    """(verdicts as this run should see them, a refusal or ""). Nothing is written here: drop_from records the stale ones."""
    if remote:
        return verdicts, ""
    ws = pathlib.Path(project) / "decomp"
    miss = [n for n, rel in OUTPUT.items() if verdicts.get(n, {}).get("status") in DONE and not (ws / rel).is_file()]
    if not miss:
        return verdicts, ""
    made = str(verdicts[miss[0]].get("machine") or "")
    try:
        st = json.loads((pathlib.Path(project) / ".work" / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    if not fresh and st.get("here") is False:
        return verdicts, (f"the working files were moved to {st.get('moved_to')} and are not on this machine: set the workspace up first, "
                          "by moving them back here (the Game Monitor's move)")
    if not fresh and made and made.lower() != S.machine().lower():
        return verdicts, (f"the working files ({ws / OUTPUT[miss[0]]}) were made on {made} and are not on this machine: set the workspace "
                          "up first, by moving them here (the Game Monitor's move), or run with --fresh-here to start over on this machine")
    out = dict(verdicts)
    for n in miss:
        out[n] = dict(verdicts[n], status="stale", was=verdicts[n]["status"], stale=f"{S.stamp()}: its files are not on {S.machine()}")
    print(f"onboard: {', '.join(miss)}: done on {made or 'another run'}, but {ws} lacks its files here: made again on {S.machine()}", flush=True)
    return out, ""
