"""What a console's stages need in a machine's config.local.json that only this laptop holds, put there with no hand step: a secret
(the Xbox 360 retail key, "xex_retail_key") and a folder the machine fills by itself (the XDK kits, "xdk_kits"). The Game Monitor's
queue calls send() once per Onboard, after the kit checkout is there (gm_srvjob.prepare); NEEDS is the only place that names a console.

How a secret travels. It is read from this laptop's git-ignored config.local.json (or DP_<NAME> in the environment) and goes inside
the script text on ssh's standard input, to the python the machine's other calls use (onboard_remote.command). It is never an argument
of a command here or there, never printed, never written to a log: the remote script answers with true/false per key and a count of
files, and a failure is reported by its kind only (no output of the call is passed on). There it is merged into the kit checkout's
config.local.json and, on a Linux server, into the machine's own file beside it (~/dp/config.local.json, machine_setup.sh's, the seed
of a later kit checkout); both are written with file mode 600.

A folder key is set only when the machine has none that exists: <machine root>/<name>, made empty. The stage that reads it fills it
(onboard_xdklib.fetch_kit: the one XDK build a game's library table names, from the bucket) or says in one line that it is not held.

Nearest existing: onboard_remote.py UPDATE (seeds a new checkout's config.local.json from another checkout on the same machine: paths
only, nothing from this laptop) and machine_setup.sh step 7 (writes the tool paths it installed).
"""
import json
import os
import subprocess

import onboard_remote
import onboard_stages as S

NEEDS = {"xbox360": {"secrets": ("xex_retail_key",), "folders": {"xdk_kits": "kits"}},
         "xbox": {"secrets": (), "folders": {"xbox_xdk_kits": "xbox-kits"}}}  # onboard_xdklib.CONSOLE
MARK = "ONBOARD-CFG "
CALL_S = 120

REMOTE = r"""
import json, os
try:
    P = json.loads(PARAMS)
    kit = os.path.abspath(os.path.expanduser(P["kit"]))
    posix = os.name != "nt"
    root = os.path.dirname(os.path.dirname(kit)) if posix else os.path.dirname(kit)  # ~/dp for ~/dp/.work/gm
    files = [os.path.join(kit, "config.local.json")]
    if posix and os.path.isfile(os.path.join(root, "config.local.json")):
        files.append(os.path.join(root, "config.local.json"))
    out = {"files": 0, "has": {}, "folders": {}}
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                c = json.load(fh)
        except (OSError, ValueError):
            c = {}
        c.update(P["secrets"])
        for k, sub in P["folders"].items():
            if not (c.get(k) and os.path.isdir(c[k])):
                c[k] = out["folders"].get(k) or os.path.join(root, sub)
                os.makedirs(c[k], exist_ok=True)
            out["folders"][k] = c[k]
        fd = os.open(f + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(c, indent=2) + "\n")
        os.chmod(f + ".tmp", 0o600)
        os.replace(f + ".tmp", f)
        out["files"] += 1
        out["has"] = {k: bool(c.get(k)) for k in list(P["secrets"]) + list(P["folders"])}
    print("ONBOARD-CFG " + json.dumps(out))
except Exception as e:  # the kind only: a message could quote the file's text
    print("ONBOARD-CFG " + json.dumps({"error": type(e).__name__}))
"""


def local(tool, names):
    """{name: value} of the secrets this laptop holds (the environment's DP_<NAME> first, as the stages read them)."""
    cfg, out = S.config_local(tool), {}
    for n in names:
        v = os.environ.get("DP_" + n.upper()) or cfg.get(n)
        if isinstance(v, str) and v.strip():
            out[n] = v.strip()
    return out


def send(host, console, tool, kit):
    """{} for a console that needs nothing. Else {"sent": [secret names], "has": {key: bool}, "folders": {key: path there}, "files": n},
    or {"error": plain words}. Nothing returned or raised here holds a secret's value."""
    need = NEEDS.get(console)
    if not need:
        return {}
    secrets = local(tool, need["secrets"])
    src = "PARAMS = %s\n" % json.dumps(json.dumps({"kit": kit, "secrets": secrets, "folders": need["folders"]})) + REMOTE
    try:
        r = subprocess.run(onboard_remote.command(host), input=src, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=CALL_S, creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return {"error": "%s gave no answer within %d s when its settings were sent" % (host, CALL_S)}
    except OSError:
        return {"error": "ssh could not start"}
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith(MARK)), None)
    if not line:
        return {"error": "%s did not take its settings (ssh exit %s)" % (host, r.returncode)}
    got = json.loads(line[len(MARK):])
    if got.get("error"):
        return {"error": "%s could not write its settings file (%s)" % (host, got["error"])}
    return dict(got, sent=sorted(secrets))
