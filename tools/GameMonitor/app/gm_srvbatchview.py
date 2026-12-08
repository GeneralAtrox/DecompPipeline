"""Game Monitor: the "Server batch" steps as the card shows them (view: each step done or not, its plain line, its buttons, and the one
next action), the finished batch's report page and its files. The batch's state and presses are gm_srvbatchrun.py; split from it at
its 400-line limit.

Nearest existing: gm_srvqview.view (the queue's own line and games) - one part of the batch; this is the whole batch in order.
"""
import html
import time

import gm_cloud
import gm_hosts
import gm_srvbatchrun as B

MAKE = ("Make the server in the AWS console (you need to be signed in: aws login in a terminal). EC2, Launch instance: the batch's "
        "server image, a Spot server that stops (never terminates) when AWS takes it back, a 400 GB disk. Then copy its id (it starts "
        "with i-) into Server settings below, with its region, and press Save. The app finds it from there.")
GUARD = ("Add this server to the $90 credit guard, so AWS stops it if the credit runs low: AWS console, Billing and Cost Management, "
         "Budgets, %s, Actions, edit the stop action, add the server id %s, Save. Then press Check again.")


def _step(sid, title, done, line, buttons=(), warn="", outside=False):
    return {"id": sid, "title": title, "done": bool(done), "line": line, "warn": warn, "buttons": list(buttons), "outside": outside}


def _btn(a, label, **kw):
    return dict(kw, a=a, label=label)


def _fph(pr):
    h = [x for x in (pr or {}).get("hist") or [] if x[0] >= time.time() - 3600]
    if len(h) < 2 or h[-1][0] - h[0][0] < 300:
        return None
    return round((h[-1][1] - h[0][1]) / ((h[-1][0] - h[0][0]) / 3600))


def _checks(name, chk, cap_h):
    """(problems, notes) from the batch's own checks, in his words."""
    bad, note = [], []
    if chk.get("key_files") or chk.get("key_other"):
        bad.append(("key", "An Xbox 360 key file is still on the server (%d file%s). Delete it before the batch: the server does not need it." % (
            chk["key_files"] + chk["key_other"], "" if chk["key_files"] + chk["key_other"] == 1 else "s")))
    s, mine = chk.get("shutdown"), (B.load(name).get("cap") or {}).get("end")
    if s and not (mine and abs(s - mine) < 180):
        left = (s - time.time()) / 3600
        note.append("A shutdown is already set on the server for %s (in %.1f hours), not by this app. Start the queue replaces it with the batch's "
                    "time limit of about %s hours." % (time.strftime("%a %H:%M", time.localtime(s)), left, cap_h))
    if chk.get("idle_timer") not in ("active", None):
        bad.append(("setup", "The server's own idle stop is not running (%s), so it would not switch itself off when idle. Press Set it up." % chk.get("idle_timer")))
    if chk.get("oom"):
        note.append("The server has run out of memory %d time%s since it started." % (chk["oom"], "" if chk["oom"] == 1 else "s"))
    return bad, note


def view(name):
    import gm_srvqueue
    c, cs, st, b = gm_cloud.server(name), gm_cloud.state(name), gm_hosts.status(name), B.load(name)
    q = gm_srvqueue.load(name)
    if c and (time.time() - cs.get("looked", 0) > 600) and not gm_cloud.BUSY.get(name) and (name, "look") not in B.RUNNING:
        B._bg(name, "look", lambda: gm_cloud.look(name))  # free and read only: does the server exist, is it on
    steps, on = [], gm_cloud.is_on(name)
    gone = "does not know" in (cs.get("error") or "")
    found = bool(c and cs.get("aws_state") and not gone)
    steps.append(_step("make", "Make the server (in the AWS console)", found, ("Found: %s, now %s." % (c["instance"], cs["aws_state"])) if found else
                       ("AWS does not know the id %s. " % c["instance"] if gone else "Looking for it... " if c else "") + MAKE, outside=True,
                       warn=cs.get("error", "") if c and not found else ""))
    g = b.get("guard") or {}
    gd = g.get("state") in ("yes", "his")
    steps.append(_step("guard", "Put it on the $90 credit guard (in the AWS console)", gd, g.get("line") if gd else
                       (g.get("line", "") + " " if g else "") + GUARD % (B.GUARD, c["instance"] if c else "<server id>"), outside=True,
                       buttons=[] if gd or not c else [_btn("sbguard", "Check again" if g else "Check it"), _btn("sbguardok", "I have added it")]))
    items = q.get("items", [])
    left = [i for i in items if i["state"] in ("waiting",) + gm_srvqueue.ACTIVE]
    steps.append(_step("games", "Add the games", items, "%d game%s in the queue, %d still to run." % (len(items), "" if len(items) == 1 else "s", len(left)) if items else
                       "Press Add several games below: every disc in the bucket is listed; tick the ones for this batch.", buttons=[_btn("cbopen", "Add several games")]))
    chk = b.get("check") or {}
    cap_h = B.cap_hours(q if q.get("on") else dict(q, estimate=__import__("gm_estimate").for_queue(name, q)))
    bad, note = _checks(name, chk, cap_h) if chk else ([], [])
    setup = (__import__("gm_hostjobs").setup_view(name) or {})
    fresh = chk and chk.get("at", 0) >= (cs.get("up_at") or 0) - 5
    ready = st.get("state") == "ready" and not st.get("missing")
    run = (name, "check") in B.RUNNING or setup.get("running")
    if not on:
        line, btns = "The server is off. Press Start server (it costs money while it is on), then Check the server.", [_btn("cstart", "Start server", n=name)]
    elif run:
        line, btns = setup.get("now") or "Checking the server...", []
    elif not fresh:
        line, btns = "Press Check the server: it checks the set-up, the idle stop, leftover key files and any shutdown already set.", [_btn("sbcheck", "Check the server")]
    else:
        line = "Checked at %s: %s" % (time.strftime("%H:%M", time.localtime(chk["at"])), st.get("plain") or "")
        btns = [_btn("sbdelkey", "Delete it from the server")] if any(k == "key" for k, _ in bad) else []
        btns += [_btn("hsetup", "Set it up", n=name)] if not ready or any(k == "setup" for k, _ in bad) else []
        btns += [_btn("sbcheck", "Check again")]
    started = q.get("pressed") and (b.get("cap") or {}).get("pressed") == q.get("pressed")  # the batch started on this check
    if started and (not fresh or not on) and not run:
        line, btns = ("Checked at %s before Start." % time.strftime("%H:%M", time.localtime(chk["at"]))) if chk else "", []
    steps.append(_step("check", "Check the server", (fresh and ready and not bad) or started, line, btns, warn=" ".join(t for _, t in bad) + (" " + b["check_err"] if b.get("check_err") else ""))
                 | {"notes": note})
    cap = b.get("cap") or {}
    steps.append(_step("start", "Start the queue", q.get("on") or started or (items and not left),
                       cap.get("line") if (q.get("on") or started) and cap.get("pressed") == q.get("pressed") else q.get("line") if q.get("on") else
                       "Press Start the queue. When the server answers, the app sets it to switch itself off after about %s hours (the batch's time "
                       "limit, from its size), so it never runs on by mistake." % cap_h,
                       [] if q.get("on") or not left else [_btn("cqstart", "Start the queue", n=name)]))
    pr = b.get("prog") or {}
    if q.get("on") or (pr.get("pressed") and pr.get("pressed") == q.get("pressed")):
        h, f = (pr.get("hist") or [[0, 0, None]])[-1], _fph(pr)
        n_on = sum(1 for i in items if i["state"] in gm_srvqueue.ACTIVE)
        steps.append(_step("progress", "Progress", not q.get("on"), "%d game%s running, %d waiting, %d finished. %d functions translated so far%s. Cores busy: %s%s." % (
            n_on, "" if n_on == 1 else "s", sum(1 for i in items if i["state"] == "waiting"), sum(1 for i in items if i["state"] in ("done", "failed")), h[1],
            ", about %d an hour" % f if f is not None else "", "%s%% of %s" % (h[2], chk.get("cores")) if h[2] is not None else "not read",
            ", %s GB memory free" % chk.get("mem_avail_gb") if chk.get("mem_avail_gb") is not None else ""))
                     | {"notes": [__import__("gm_estimate").line(name, q)], "at": h[0]})
    fin = b.get("finish") or {}
    fdone = fin.get("at") and fin.get("at", 0) >= (q.get("pressed") or 0)
    steps.append(_step("finish", "Finish the batch", fdone, " ".join(fin.get("lines") or []) or
                       "When every game is finished, press Finish the batch: it copies the last results home, reads what the server still holds, "
                       "stops the server, lists the results in the bucket and writes the batch summary.",
                       [] if fin.get("running") or fdone or not items or any(i["state"] in gm_srvqueue.ACTIVE for i in items) else [_btn("sbfinish", "Finish the batch")]))
    if fdone and b.get("report"):
        steps.append(_step("report", "Batch summary", False, "Compared with batch %s." % b["report"]["against"] if b["report"].get("against") else
                           "The first batch on this server: the next one is compared with it.", [_btn("sbreport", "Open the batch summary", n=name)]))
    nxt = "report" if fdone and b.get("report") else "progress" if q.get("on") and left else next((s["id"] for s in steps if not s["done"] and s["id"] != "progress"), "")  # running: nothing to press, it carries on
    return {"steps": steps, "next": nxt, "running": sorted(w for (n, w) in B.RUNNING if n == name)}


def report(name):
    b = B.load(name)
    r, fin, e = b.get("report") or {}, b.get("finish") or {}, html.escape
    n = e(name).replace(" ", "%20")
    body = "".join("<li>%s</li>" % e(x) for x in fin.get("lines") or [])
    cmp = "<h2>Compared with batch %s</h2><pre>%s</pre>" % (e(r["against"]), e(r["compare"])) if r.get("compare") else "<p>No earlier batch to compare with.</p>"
    links = ("<p><a href='/api/batch/page?name=%s'>The full batch results</a> | <a href='/api/srvbatch/file?name=%s&f=json' download='batch_summary.json'>"
             "Download batch_summary.json</a> | <a href='/api/srvbatch/file?name=%s&f=html' download='batch_summary.html'>Download the page</a></p>") % (n, n, n)
    page = ("<!doctype html><meta charset=utf-8><title>Server batch: %s</title><style>body{font:15px/1.45 system-ui,sans-serif;max-width:1000px;margin:16px auto;padding:0 16px}"
            "pre{white-space:pre-wrap;font-size:13px}</style><h1>Server batch on %s</h1><h2>Finish</h2><ul>%s</ul>%s%s") % (e(name), e(name), body or "<li>Not finished yet.</li>", links, cmp)
    return page.encode("utf-8"), "text/html"


def file(name, f):
    d = (B.load(name).get("report") or {}).get("dir")
    assert f in ("json", "html"), f
    if not d:
        raise ValueError("No batch summary has been written for %s yet." % name)
    from pathlib import Path
    p = Path(d) / ("batch_summary." + f)
    assert B.DATA.resolve() in p.resolve().parents, p
    return p.read_bytes(), "application/json" if f == "json" else "text/html"

