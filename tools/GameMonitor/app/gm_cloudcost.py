"""Game Monitor: what a rented server costs (time on x the price per hour he typed), its settings (instance id, region, CLI profile,
price, credit left he typed), the Machines page's routes for gm_cloud.py, and gm_cloud.py's command line. No pricing or billing call is
ever made: the numbers are his and the app's own on/off times.

Nearest existing: gm_cloud.py (start, stop, address) - split off so each file stays under 400 lines; gm_hosts.set_idle (one setting of
an added machine, checked, saved in machines.json) is the same shape as settings().
"""
import json
import sys
import time

import gm_cloud
import gm_hosts


def _span(sessions, a, b, now):
    return sum(max(0.0, min(s.get("stop") or now, b) - max(s["start"], a)) for s in sessions)


def midnight(now=None):
    t = time.localtime(now or time.time())
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def money(x):
    return "$%.2f" % x if x is not None else ""


def cost(name, now=None):
    """{price, on_since, on_min, on_cost, today_min, today_cost, credit, credit_at, spent_since_credit, left, estimated}."""
    s, st = gm_cloud.server(name) or {}, gm_cloud.state(name)
    now, sess, price = now or time.time(), st.get("sessions") or [], s.get("price")
    op = sess[-1] if sess and not sess[-1].get("stop") else None
    out = {"price": price, "on_since": op["start"] if op else None, "on_min": round((now - op["start"]) / 60) if op else 0,
           "today_min": round(_span(sess, midnight(now), now, now) / 60), "credit": s.get("credit"), "credit_at": s.get("credit_at"),
           "estimated": any(x.get("by") == "outside" for x in sess)}
    if price:
        out["on_cost"] = round(out["on_min"] / 60 * price, 2)
        out["today_cost"] = round(_span(sess, midnight(now), now, now) / 3600 * price, 2)
        if s.get("credit") is not None and s.get("credit_at"):
            spent = _span(sess, s["credit_at"], now, now) / 3600 * price
            out.update(spent_since_credit=round(spent, 2), left=round(s["credit"] - spent, 2))
    return out


def game_cost(name, t0, t1=None):
    """The cost of the server's time on between a game's start and end in its queue, or None without a price."""
    s, st = gm_cloud.server(name) or {}, gm_cloud.state(name)
    if not s.get("price") or not t0:
        return None
    now = time.time()
    return round(_span(st.get("sessions") or [], t0, t1 or now, now) / 3600 * s["price"], 2)


def _num(v, what, lo=0.0, hi=100000.0):
    if v in (None, ""):
        return None
    try:
        n = round(float(str(v).strip().lstrip("$")), 4)
    except ValueError:
        n = -1
    if not lo <= n <= hi:
        raise ValueError("%s must be a plain number, for example 0.65." % what)
    return n


def settings(name, instance="", region="", profile="", price=None):
    """His Server settings: the instance id, region and CLI profile (no keys), and the price per hour he reads in the AWS console.
    A blank instance id takes the AWS details off (the machine stays)."""
    m = gm_hosts.get(name)
    if not m or m["builtin"]:
        raise ValueError("Only a machine you added can have AWS details.")
    instance, region, profile = str(instance or "").strip(), str(region or "").strip(), str(profile or "").strip()
    if not instance:
        gm_hosts.update(name, aws_instance=None, aws_region=None, aws_profile=None, price_per_hour=_num(price, "The price per hour"))
        return "%s has no AWS details now: the app does not start or stop it." % name
    if not gm_cloud.INSTANCE.fullmatch(instance):
        raise ValueError("The server's id looks like i-0abc12345def67890 (in the AWS console, EC2, Instances).")
    if region and not gm_cloud.REGION.fullmatch(region):
        raise ValueError("The region looks like eu-west-2 (shown at the top right of the AWS console).")
    if profile and not gm_cloud.PROFILE.fullmatch(profile):
        raise ValueError("The profile is one word, the name you gave aws login (leave it empty for the default).")
    gm_hosts.update(name, aws_instance=instance, aws_region=region or None, aws_profile=profile or None, price_per_hour=_num(price, "The price per hour"))
    if not gm_cloud.BUSY.get(name):  # a server already on (launched outside the app): its state and address are read now (free, read only), so Check this machine reaches it
        __import__("threading").Thread(target=gm_cloud.look, args=(name,), daemon=True).start()
    return "Saved. The Start server button runs: aws " + " ".join(gm_cloud.aws_argv(name, "start")[1:])


def credit(name, amount):
    n = _num(amount, "The credit left")
    gm_hosts.update(name, credit_left=n, credit_at=time.time() if n is not None else None)
    return "Credit left saved: %s. The page counts the server's time on from now against it." % money(n) if n is not None else "Credit left cleared."


def register(gm_routes):
    import gm_srvqueue
    all_ = lambda: {"machines": {m["name"]: dict(gm_cloud.info(m["name"]), queue=gm_srvqueue.view(m["name"])) for m in gm_hosts.added()},
                    "games": __import__("gm_srvqview").choices()}
    gm_routes.GET["/api/cloud"] = lambda q: all_()

    def start(d):  # the Start server button: this route is his press
        if d.get("pressed") != 1:  # only the button's handler sends it (a refusal, not a crash of the request; gm_cloud.start asserts the Press)
            raise ValueError("Start server comes only from its button.")
        name = str(d.get("name", ""))
        gm_cloud.start(name, gm_cloud.Press("page-button", name))
        return dict(all_(), said="Starting %s. It can take work in a few minutes." % name)

    def stop(d):
        return dict(all_(), said=gm_cloud.stop(str(d.get("name", ""))))

    gm_routes.POST["/api/cloud/start"] = start
    gm_routes.POST["/api/cloud/stop"] = stop
    gm_routes.POST["/api/cloud/settings"] = lambda d: dict(all_(), said=settings(str(d.get("name", "")), d.get("instance"), d.get("region"), d.get("profile"), d.get("price")))
    gm_routes.POST["/api/cloud/credit"] = lambda d: dict(all_(), said=credit(str(d.get("name", "")), d.get("credit")))
    gm_routes.POST["/api/cloud/forgetkey"] = lambda d: dict(all_(), said=gm_cloud.forget_key(str(d.get("name", ""))))
    gm_srvqueue.register(gm_routes, all_)
    __import__("gm_bucket").register(gm_routes, all_)
    gm_cloud.publish()
    _patch_check()


def _patch_check():
    """Check this machine runs machine_setup.py, which reaches the nickname through ~/.ssh/config only, so after a start (a new address)
    it cannot reach the server. Until it reads GM_SSH_OPTS too, a check that says unreachable is followed by one short ssh call with the
    address (gm_cloud.PROBE): a server that answers and passed a full check before stays ready, with that said."""
    import gm_hostjobs
    import gm_remote
    check0 = gm_hostjobs.check

    def check(name):
        st = check0(name)
        if st.get("state") == "ready" and gm_cloud.server(name):
            gm_cloud._put(name, ready_once=True)
        elif st.get("state") == "unreach" and gm_cloud.state(name).get("ip") and gm_cloud.state(name).get("ready_once"):
            m = gm_hosts.get(name)
            d = gm_remote.ssh(m["host"], gm_cloud.PROBE, {"games": gm_hosts.games_of(m) or ""}, 60)
            if "_fail" not in d:
                st = dict(st, state="ready", free_gb=d.get("free_gb"), at=time.time(),
                          plain="On and answering at its new address. (The full check could not use that address yet; it passed before.)")
                gm_hosts.put_status(name, st)
        return st
    gm_hostjobs.check = check


def main(argparse):
    ap = argparse.ArgumentParser(description="A rented server's start, stop and cost, by the same functions as the Machines page.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("status", "look", "stop"):
        sub.add_parser(c).add_argument("name")
    a = sub.add_parser("start")
    a.add_argument("name")
    a.add_argument("--user-pressed", action="store_true", help="only when the user himself asked for the server to be started now")
    a = sub.add_parser("settings")
    a.add_argument("name")
    for k in ("instance", "region", "profile", "price"):
        a.add_argument("--" + k, default="")
    a = ap.parse_args()
    try:
        if a.cmd == "start":
            if not a.user_pressed:
                sys.exit("Refused: a server is started only when the user asks (pass --user-pressed only then). It costs money while on.")
            gm_cloud.start(a.name, gm_cloud.Press("cli-user-pressed", a.name))
            t0 = time.time()
            while gm_cloud.BUSY.get(a.name) and time.time() - t0 < gm_cloud.UP_S + 30:
                time.sleep(5)
            print(gm_hosts.status(a.name).get("plain", ""))
        elif a.cmd == "stop":
            print(gm_cloud.stop(a.name, "stopped from the command line"))
        elif a.cmd == "look":
            print(json.dumps({k: v for k, v in gm_cloud.look(a.name).items() if k in ("aws_state", "ip", "phase", "error")}))
        elif a.cmd == "settings":
            print(settings(a.name, a.instance, a.region, a.profile, a.price or None))
        else:
            print(json.dumps(dict(gm_cloud.info(a.name), queue=__import__("gm_srvqueue").view(a.name)), indent=1))
    except ValueError as e:
        sys.exit(str(e))
