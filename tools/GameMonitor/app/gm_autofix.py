"""Game Monitor: the fix part of an automatic run - a failed step's failing items become fix items (one playbook each), an agent takes each
in turn (gm_autoagent.py), and the step's own check runs again after each fix. An item that still fails after its tries is parked for him.

Nearest existing: server.py translator_queue (one item from ticked functions) and gm_trrun.start_ticked (judge exactly those functions) -
reused: the items carry the same "fns" lines, and the check after a translator fix is that same ticked run. The boot check is the step's
own run (gm_steps.start_run). Nothing here decides pass or fail itself: the judge records and boot.json do.
Item records live in the game's runner state (gm_auto.py); the fix queue item is the one he sees.
Each try's agent works in the game's own kit worktree (gm_agentwt.py), reset to the app's branch first; the check takes the fix from there,
and only a fix whose check passes is brought into the app's branch. A failed or parked fix is thrown away there.
A playbook with "game_copy" (boot-crash) also gives the agent a copy of the game's own repository (gm_gamewt.py), checked and brought in
with the kit part as one fix.
"""
import collections

import gm_agentprog
import gm_agentwt
import gm_autoagent
import gm_autoset
import gm_funcs
import gm_gamewt
import gm_playbook
import gm_queue
import gm_remote
import gm_runs
import gm_steps

MAX_GROUPS = 3  # judge-failure items made from one translate run: the commonest reasons first
MAX_FNS = 20  # functions in one item


def _ws(game):
    """The workspace whose judge records the run wrote: a copy from the machine the game's records name, else the first one here."""
    wl = gm_funcs.workspaces(game)
    far = [w for w in wl if w.get("machine")]
    return (far or wl or [None])[0]


def make(game, step, run):
    """[(queue item, runner item)] for a failed step, or ([], plain reason it cannot be fixed by a playbook)."""
    if step == 1:
        return _judge_items(game)
    if step == 2:
        return _boot_item(game, run)
    return [], "No playbook covers this step yet."


def _new(game, step, kind, text, extra, fns=None):
    it = gm_queue.create({"type": "problem", "gid": game["id"], "step": step, "text": text, "fns": fns or [], "pb": kind, "pbx": extra,
                          "log": extra.get("log") if str(extra.get("log", "")).endswith(".log") else ""})
    gm_queue.act(it["id"], "note", "Game Monitor: made by the automatic run from playbook %s." % kind)
    return {"q": it["id"], "pb": kind, "tried": 0, "hist": [], "phase": "agent", "rid": None, "model": None, "extra": extra}


def _judge_items(game):
    w = _ws(game)
    if not w:
        return [], "The judge's records for this game are not on this laptop, so the failing functions cannot be listed."
    try:
        t = gm_funcs.load(w["path"])
    except Exception as e:  # noqa: BLE001 (a kit that does not import: said plainly, nothing made up)
        return [], "The judge's records could not be read: %s" % str(e)[:200]
    fails = [k for k, c in enumerate(t["s"]) if c == "f"]
    if not fails:
        return [], ""
    groups = collections.defaultdict(list)
    for k in fails:
        groups[(t["why"][k] or "no reason recorded")[:160]].append(k)
    out = []
    for why, ks in sorted(groups.items(), key=lambda x: -len(x[1]))[:MAX_GROUPS]:
        ks = ks[:MAX_FNS]
        addrs = [t["addrs"][k] for k in ks]
        fns = ["%s (Function %d, %s)" % (t["addrs"][k], k + 1, gm_funcs.STATE["f"]) for k in ks]
        text = "Make the translator translate %d function%s of %s so %s the judge (they fail with: %s)" % (
            len(ks), "" if len(ks) == 1 else "s", game["name"], "it passes" if len(ks) == 1 else "they pass", why)
        extra = {"why": why, "fns": ", ".join(addrs), "n": str(len(ks)), "ws": w["path"], "ws_name": w["name"], "addrs": addrs, "machine": w.get("machine") or "Main laptop"}
        out.append(_new(game, 1, "judge-failure", text, extra, fns))
    left = len(fails) - sum(len(x["extra"]["addrs"]) for x in out)
    return out, ("%d more failing functions were left for later runs." % left) if left > 0 else ""


def _boot_item(game, run):
    st = (run.get("stages") or [{}])[0]
    why = st.get("message") or {"timeout": "it ran out of time", "lost": "the run vanished"}.get(run.get("state"), "exit code %s" % run.get("rc"))
    log = str(run.get("remote", {}).get("log") or run.get("log") or "")
    lines = run.get("tail") or gm_runs.tail(run, 40)
    extra = {"why": why, "log": log, "log_lines": "\n".join(lines[-40:]) or "(none recorded)", "machine": run.get("machine", "")}
    return [_new(game, 2, "boot-crash", "The headless boot check of %s fails: %s" % (game["name"], why[:200]), extra)], ""


def _discard(game, it):
    """The try's fix thrown away in the agent worktree (nothing of it reaches the app's branch)."""
    if it.get("base"):
        try:
            gm_agentwt.discard(game["id"], it["base"])
        except ValueError:
            pass  # the next try resets the worktree anyway
        it["base"] = None
    if it.get("game"):
        try:
            gm_gamewt.discard(game, it["game"])
        except ValueError:
            pass
        it["game"] = None


def _park(it, why, ev, game=None):
    if game:
        _discard(game, it)
    it["phase"], it["why"] = "parked", why
    if (gm_queue.ITEMS.get(it["q"]) or {}).get("s") in ("queued", "ready"):
        gm_queue.act(it["q"], "park", why)
    ev("parked", "%s parked for you: %s" % (it["q"], why))


def tick(game, items, ev):
    """Moves the first unfinished item on by one phase. Returns True when every item is fixed or parked."""
    for it in items:
        if it["phase"] not in ("fixed", "parked"):
            _one(game, it, ev)
            return False
    return True


def _one(game, it, ev):
    q, gid = it["q"], game["id"]
    qi = gm_queue.ITEMS.get(q)
    if not qi or qi["s"] in ("off", "closed"):
        return _park(it, "you took it off the queue or closed it", ev, game) if it["phase"] != "parked" else None
    pb = gm_playbook.load(it["pb"])
    if not pb:
        return _park(it, "there is no playbook for %s" % it["pb"], ev, game)
    if it["phase"] == "agent":
        name, mid = gm_playbook.model_for(pb, it["tried"])
        if not name:
            return _park(it, "it still fails after %d tries" % it["tried"], ev, game)
        why = gm_autoagent.can_start()
        if why == "busy":
            return None
        if why.startswith("You chose"):
            it["phase"] = "manual"
            return ev("waits", "%s waits for you to send it to an agent (Fix queue page)." % q)
        if why == gm_agentprog.NO_PROGRAM:  # no program here: it waits for any agent's or person's report, never parked
            it["phase"] = "manual"
            return ev("waits", "%s waits for an agent or a person: its prompt and report file are in its Details." % q)
        if why:
            return _park(it, why, ev, game)
        try:
            wt, it["base"] = gm_agentwt.prepare(gid)  # the agent's own kit copy at the app branch's tip; never the app's own copy
            it["wt"] = str(wt)
            it["game"] = gm_gamewt.prepare(game) if pb.get("game_copy") else None  # the game's own copy at its branch tip
            text = gm_playbook.fill(pb, qi, game, it["extra"], it["tried"], it["hist"], it["wt"], it["game"])
            it["rid"], it["model"], it["phase"] = gm_autoagent.start(q, text, game, mid, pb.get("minutes", 45),
                                                                     gm_playbook.roots(game, it["wt"], it["game"])), name, "agent_run"
            ev("agent", "%s: an agent (%s) started, try %d of %d." % (q, name, it["tried"] + 1, gm_playbook.total_tries(pb)))
        except (OSError, ValueError) as e:
            _park(it, "the agent could not start: %s" % e, ev, game)
        return None
    if it["phase"] == "agent_run":
        r = gm_autoagent.result(q, it["rid"])
        if r is None:
            return None
        verdict, text = r
        gm_autoagent.to_queue(q, verdict, text, it["model"])
        it["hist"].append([it["model"], (text.splitlines() or [verdict])[0][:200]])
        no = _refused(it) if verdict == "fixed" else ""
        if no:
            _park(it, "the fix was thrown away: " + no, ev, game)
        elif verdict == "fixed":
            it["phase"] = "check"
        elif verdict == "needs":
            _park(it, (text.splitlines() or ["the agent needs something from you"])[0][:300], ev, game)
        else:
            _discard(game, it)
            it["tried"] += 1
            it["phase"] = "agent"
            ev("tried", "%s: the agent (%s) could not fix it." % (q, it["model"]))
        return None
    if it["phase"] == "manual":  # he sends it himself: the runner waits for an agent's Fixed report
        if qi["s"] == "ready":
            it["phase"] = "check"
        return None
    if it["phase"] == "check":
        return _check(game, it, ev)
    if it["phase"] == "check_run":
        return _checked(game, it, ev, qi)
    return None


def _refused(it):
    """Why the agent's fix may not go further (uncommitted edits, a change to the app itself), or ''."""
    if not it.get("base"):
        return ""
    try:
        return gm_agentwt.refuse(it["wt"], it["base"]) or gm_gamewt.refuse(it.get("game"))
    except ValueError as e:
        return str(e)


def _check(game, it, ev):
    """The step's own check again, after a fix: the ticked functions judged again, or the headless boot check."""
    gid, kit = game["id"], it.get("wt") if it.get("base") else None  # the fix's own kit copy (none when he sent it himself)
    if gm_runs.active(gid):
        return None  # one run per game: the check waits for the other to end
    try:
        if it["pb"] == "judge-failure":
            import gm_trrun
            w = next((w for w in gm_funcs.workspaces(game) if w["name"] == it["extra"]["ws_name"]), None)
            if not w:
                return _park(it, "its workspace is no longer listed", ev, game)
            r, _ = gm_trrun.start_ticked(game, w, it["extra"]["addrs"], True, "translator fix for %s, try %d" % (it["q"], it["tried"] + 1),
                                         "Game Monitor automatic check", kit=kit)
        else:
            m, why = gm_autoset.choose(gm_steps.picks(game, 2))
            if why == "busy":
                return None
            if not m:
                return _park(it, "no machine you ticked can run the boot check: " + why, ev, game)
            r = gm_steps.start_run(gid, m, 2, kit=kit, game_copy=it.get("game") if kit else None)
        it["rid"], it["phase"] = r["id"], "check_run"
        ev("check", "%s: the check runs again after the fix." % it["q"])
    except (OSError, ValueError) as e:
        _park(it, "its check could not start: %s" % e, ev, game)
    return None


def _checked(game, it, ev, qi):
    rec = gm_runs._read(gm_runs.DATA / (it["rid"] + ".json"))
    if rec and rec.get("remote"):
        try:
            gm_remote.refresh(game["id"])
        except (OSError, ValueError):
            pass
    st = gm_runs.status(rec) if rec else {"state": "lost"}
    if st["state"] == "running":
        return None
    if it["pb"] == "judge-failure":
        try:
            t = gm_funcs.load(it["extra"]["ws"])
            pos = {a: k for k, a in enumerate(t["addrs"])}
            ok = st["state"] == "finished" and all(a in pos and t["s"][pos[a]] == "p" for a in it["extra"]["addrs"])
        except Exception:  # noqa: BLE001 (unreadable records count as not passed)
            ok = False
    else:
        last = gm_steps.run_info(game["id"], 2).get("last") or {}
        ok = last.get("id") == it["rid"] and gm_steps.MODS[2].state_from(last.get("stages") or []) == "part"
    if ok:
        note = ""
        if it.get("base"):
            try:
                note = " " + gm_gamewt.bring_in_both(game, it["base"], it.get("game"))
            except ValueError as e:
                return _park(it, "the check passed but the fix was not brought in: %s" % e, ev, game)
            it["base"], it["game"] = None, None
        it["phase"] = "fixed"
        gm_queue.act(it["q"], "note", "Game Monitor: the check passed after this fix." + note)
        return ev("fixed", "%s fixed: the check passes now." % it["q"])
    if qi["s"] == "ready":
        gm_queue.act(it["q"], "checkfail", "the check still fails after the fix")
    _discard(game, it)
    it["tried"] += 1
    it["phase"] = "agent"
    ev("tried", "%s: the check still fails after the fix (thrown away)." % it["q"])
    return None


def counts(items):
    c = collections.Counter(i["phase"] for i in items)
    return {"fixed": c["fixed"], "parked": c["parked"], "open": len(items) - c["fixed"] - c["parked"]}

