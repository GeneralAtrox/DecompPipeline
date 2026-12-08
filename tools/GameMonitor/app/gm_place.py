"""Game Monitor: which machine holds a game's files, and whether a machine he added may take its next step (moved out of gm_hosts.py,
which is at its 400-line limit; gm_hosts.where and gm_hosts.offer call these).

Nearest existing: gm_hosts.py (the machine entries) - these read a game's folders and verdicts as well, not only the entries.
"""
from pathlib import Path

import gm_hosts


def where(game):
    """The machine that holds this game's folder and working files: an added machine its onboarding verdicts name, this laptop when the
    game has a decomp folder or a census here, a built-in machine its LOCATIONS.md names, else None (a new game: nothing made yet)."""
    if not game.get("dir"):
        return None
    od = Path(game["dir"]) / ".work" / "onboard"
    m = gm_hosts.onboarded_on(game)[0]
    if gm_hosts.is_added(m):
        return m
    if (Path(game["dir"]) / "decomp").is_dir():
        return "Main laptop"
    import gm_rawc
    far = gm_rawc.elsewhere(game)[0]
    if far:
        return far
    return "Main laptop" if (od / "census.json").is_file() else None


def offer(game, name):
    """None when an added machine may take this game's step now; else its pick {m, ok False, why, ...}: not set up yet (needs_setup,
    with the Machines page to go to), or the game's files are on another machine (far: the size a move would send, and no move here)."""
    cloud = __import__("gm_cloud").pick_reason(name)  # a rented server that is off or still starting: the one true reason
    if cloud:
        return {"m": name, "ok": False, "off": True, "needs_setup": True, "why": cloud}
    st = gm_hosts.status(name)
    if st.get("unanswered"):  # it stopped answering the app's calls (gm_reach.py): nothing new starts there
        return {"m": name, "ok": False, "off": True, "why": st["plain"]}
    if st.get("state") == "off":  # the app shut it down after a run (gm_autostop.py)
        return {"m": name, "ok": False, "off": True, "needs_setup": True, "why": st.get("plain", "") + " Then press Check this machine on the Machines page."}
    if st.get("state") != "ready":
        return {"m": name, "ok": False, "needs_setup": True, "why": "%s needs setting up first, on the Machines page. %s" % (name, st.get("plain", ""))}
    home = where(game)
    if home and home != name:
        q = __import__("gm_srvqueue").load(name)
        cov = any(i["gid"] == game.get("id") and i.get("coverage") and i["state"] in ("waiting", "onboard", "rawc") for i in q.get("items", []))
        if not cov:
            return {"m": name, "ok": False, "nows": True, "far": True, "why": far_sentence(game, home, name)}
    return None


def far_sentence(game, home, name):
    """'This game's files are on X. Moving them to Y would send about N GB.' (N measured on X in the background, gm_move.size)."""
    import gm_move
    s = None
    d = gm_move.game_dir_on(game, home) if home else None
    if d and gm_move.host(home):
        s = gm_move.size(game, home, d)
    gb = ("about %.1f GB" % (s["bytes"] / 2**30)) if s else "a size it is still working out"
    return "This game's files are on %s. Moving them to %s would send %s." % (home, name, gb)
