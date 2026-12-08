"""Install, remove or read the "server is being taken back" watcher on a rented AWS Spot server (a Windows machine reached by an ssh alias).

  py -3.12 tools/AutoOnboard/machine_spot.py --host aws --on | --off | --status     (also: machine_setup.py --host aws --spot-watch on|off)

The Windows side is spot_watch.ps1 (Windows PowerShell 5.1, sent over ssh stdin like machine_setup.ps1, so the machine's default shell does
not matter). --on copies it to <kit folder>\\.work\\spot-watch on the machine and registers a scheduled task (SYSTEM, at start-up) that polls
AWS's metadata service every 5 seconds and, when AWS announces a take-back, writes note.json there and asks the kit's jobs to stop
(tools/spot_stop.py). --status prints SPOT on|off, whether the watcher process is alive, and the note if there is one (what Game Monitor reads).
The user, 2026-12-03: "Are we able to get a notice sent to GameMonitor to know to clear up?" / "Lets add that."
Proof switches (never used by the app): --notice-file / --notice-url read the notice from a local file or a stand-in service, --root / --games /
--tag move the watcher to a scratch folder and a separate task name.

Nearest existing: tools/AutoOnboard/machine_setup.py ssh_ps (the same ssh-stdin call, but it always sends machine_setup.ps1 and its modes).
"""
import argparse
import base64
import gzip
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import machine_setup  # noqa: E402  (Unreachable and its plain sentences)

PS1 = pathlib.Path(__file__).with_name("spot_watch.ps1")


CHUNK = 2800  # base64 characters per ssh call: a script of more than about 4 KB on stdin hangs on a machine whose ssh shell is cmd (MAGNUS, 2026-12-03)


def _ssh(host, remote_cmd, stdin, seconds):
    try:
        import onboard_remote  # GM_SSH_OPTS: a rented server's address from its last start (onboard_remote.ssh_opts)
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *onboard_remote.ssh_opts(host), host, remote_cmd], input=stdin, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=seconds)
    except subprocess.TimeoutExpired:
        raise machine_setup.Unreachable("timeout", "Can't reach this machine: it did not answer in time.", "no answer within %d s" % seconds) from None
    if r.returncode == 255 or (r.returncode and not r.stdout.strip()):
        err = r.stderr.strip()
        for needle, kind, plain in machine_setup.UNREACHABLE:
            if needle.lower() in err.lower():
                raise machine_setup.Unreachable(kind, plain.format(h=host), err[-300:])
        raise machine_setup.Unreachable("error", "Could not run anything on this machine (%s)." % (err[-120:] or "ssh exit %d" % r.returncode), err[-300:])
    return r.stdout.splitlines()


def run(host, mode, root="", games="", notice_file="", notice_url="", tag="", seconds=120):
    """The script goes over in small pieces (gzip + base64, a few short ssh calls) into <kit folder>\\.work\\spot-watch\\spot_watch.ps1, then one
    call runs it with -File; its stdout lines. Raises machine_setup.Unreachable when ssh cannot connect. A Linux server: one call of
    machine_setup.sh's spot modes (server_agent.py under systemd; its root is fixed at ~/dp, so root and games are not sent)."""
    import machine_linux
    if machine_linux.linux(host):
        extra = ["%s=%s" % kv for kv in (("notice_file", notice_file), ("notice_url", notice_url), ("tag", tag)) if kv[1]]
        return _ssh(host, machine_linux.remote_cmd("spot-" + mode, extra=extra), machine_linux.source(), seconds)
    text = "\n".join(ln.strip() for ln in PS1.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#"))
    text.encode("ascii")
    b64 = base64.b64encode(gzip.compress(text.encode("ascii"), 9)).decode("ascii")
    parts = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]
    pre = ("$ErrorActionPreference='Stop';$r='%s';if(-not $r){$r=$env:SystemDrive+'\\Projects\\DecompPipeline'};$d=$r+'\\.work\\spot-watch';"
           "New-Item -ItemType Directory -Force -Path $d|Out-Null;$f=$d+'\\spot_watch.b64';" % root.replace("'", ""))
    out = []
    for k, part in enumerate(parts):
        body = pre + ("Set-Content" if k == 0 else "Add-Content") + " -Path $f -NoNewline -Value '%s';" % part
        if k == len(parts) - 1:
            body += ("$b=[Convert]::FromBase64String((Get-Content $f -Raw));$m=New-Object IO.MemoryStream(,$b);"
                     "$s=(New-Object IO.StreamReader((New-Object IO.Compression.GZipStream($m,[IO.Compression.CompressionMode]::Decompress)))).ReadToEnd();"
                     "[IO.File]::WriteAllText($d+'\\spot_watch.ps1',$s,[Text.Encoding]::ASCII);Remove-Item $f;$d")
        out = _ssh(host, "powershell -NoProfile -ExecutionPolicy Bypass -Command -", body, seconds)
    d = out[-1].strip() if out else ""
    args = "-Mode %s" % mode
    for k, v in (("Root", root), ("Games", games), ("NoticeFile", notice_file), ("NoticeUrl", notice_url), ("Tag", tag)):
        if v:
            args += ' -%s "%s"' % (k, v)
    return _ssh(host, 'powershell -NoProfile -ExecutionPolicy Bypass -File "%s\\spot_watch.ps1" %s' % (d, args), None, seconds)


def parse(lines):
    """{'on': bool, 'running': bool, 'note': dict or None} from the SPOT, SPOTPROC and SPOTNOTE lines."""
    d = {"on": False, "running": False, "note": None}
    for ln in lines:
        if ln.startswith("SPOT "):
            d["on"] = ln[5:].strip() == "on"
        elif ln.startswith("SPOTPROC "):
            d["running"] = ln[9:].strip() == "yes"
        elif ln.startswith("SPOTNOTE "):
            try:
                d["note"] = json.loads(ln[9:])
            except ValueError:
                pass
    return d


def set_watch(host, on, **kw):
    return parse(run(host, "install" if on else "remove", **kw))


def status(host, **kw):
    return parse(run(host, "status", **kw))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--on", action="store_true")
    g.add_argument("--off", action="store_true")
    g.add_argument("--status", action="store_true")
    for k in ("root", "games", "notice-file", "notice-url", "tag"):
        ap.add_argument("--" + k, default="")
    a = ap.parse_args()
    kw = {k: getattr(a, k.replace("-", "_")) for k in ("root", "games", "notice-file", "notice-url", "tag")}
    kw = {k.replace("-", "_"): v for k, v in kw.items()}
    try:
        d = status(a.host, **kw) if a.status else set_watch(a.host, a.on, **kw)
    except machine_setup.Unreachable as e:
        print("unreachable %s: %s" % (e.kind, e.detail))
        return 2
    print("take-back watcher: %s (process %s)" % ("on" if d["on"] else "off", "alive" if d["running"] else "not running"))
    print("VERDICT " + json.dumps({"spot_watch": d["on"], "running": d["running"], "note": d["note"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
