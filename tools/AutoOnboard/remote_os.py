"""What a machine's operating system changes in this laptop's calls to it: the Python command an ssh call runs the script with, how its
folders are joined and checked, and the GM_REMOTE_OS setting that carries a machine's os to the tools the Game Monitor starts.

A machine's entry (GameMonitor/app/gm_hosts.py, machines.json) holds "os": "windows" (the default: a missing key changes nothing for the
machines that existed before) or "linux" (a rented Ubuntu server set up by machine_setup.py's Linux side, machine_setup.sh). The Game
Monitor publishes {ssh nickname: "linux"} in GM_REMOTE_OS, as it publishes GM_SSH_OPTS for a rented server's address, so
onboard_remote.py, machine_setup.py and machine_spot.py need no new argument. A folder on a Linux machine is a POSIX path (/home/...);
the joins here keep a Windows folder's text exactly as the code before this wrote it (base without its trailing slash, then "\\" parts).

Nearest existing: onboard_remote.ssh_opts (GM_SSH_OPTS: per-nickname ssh options, read the same way) - options, not the os; and
GameMonitor/app/gm_plat.py (the process layer that runs on the machine itself, Windows or Linux) - this is the laptop's side.
"""
import json
import os
import re
from pathlib import PurePosixPath, PureWindowsPath

OSES = ("windows", "linux")
LINUX_ROOT = "~/dp"  # machine_setup.sh's root on a Linux server: the venv, the tools, the kit checkout (.work/gm) and the games
PY = {"windows": "py -3.12 -I -", "linux": LINUX_ROOT + "/venv/bin/python -I -"}  # the venv holds the kit's pinned packages
WINPATH = re.compile(r"[A-Za-z]:\\[^\"'%;&|<>^*?]*")
POSIXPATH = re.compile(r"/[^\"'%;&|<>^*?\\$`]*")


def remote_os(host):
    """"linux" or "windows" for an ssh nickname (GM_REMOTE_OS; anything not named there is a Windows machine, as before)."""
    try:
        got = json.loads(os.environ.get("GM_REMOTE_OS") or "{}").get(str(host or "").lower())
    except (ValueError, AttributeError):
        got = None
    return got if got in OSES else "windows"


def py_cmd(host):
    return PY[remote_os(host)]


def publish(machines):
    """GM_REMOTE_OS for this process and what it starts, from the machine entries [{host, os}]."""
    os.environ["GM_REMOTE_OS"] = json.dumps({str(m["host"]).lower(): "linux" for m in machines if m.get("os") == "linux"})


def is_posix(p):
    return str(p or "").startswith("/")


def rp(p):
    """A pure path of the machine's kind, told by the folder's own shape (a Linux folder starts with /)."""
    return (PurePosixPath if is_posix(p) else PureWindowsPath)(str(p))


def rjoin(base, *parts):
    """base joined with parts on the machine's own separator; a Windows base keeps the text the joins before this gave."""
    b = str(base)
    if is_posix(b):
        return str(PurePosixPath(b, *parts))
    return b.rstrip("\\/") + "".join("\\" + str(p) for p in parts)


def check_folder(osname, label, p):
    """The folder as stored for a machine of that os; ValueError with the plain reason when it is not a full folder of that kind."""
    if osname == "linux":
        q = str(p).replace("\\", "/")
        if not POSIXPATH.fullmatch(q) or ".." in q.split("/"):
            raise ValueError("The %s folder must be a full Linux folder such as /home/ubuntu/dp/games (starting with /)." % label)
        return q.rstrip("/") or "/"
    if not WINPATH.fullmatch(str(p).replace("/", "\\")):
        raise ValueError("The %s folder must be a full Windows folder such as D:\\Games (a drive letter, then the folders)." % label)
    return str(p).replace("/", "\\")


if __name__ == "__main__":
    assert rjoin("D:\\P\\G\\", ".work", "fetch") == "D:\\P\\G\\.work\\fetch" and rjoin("/h/u/G/", ".work") == "/h/u/G/.work"
    assert str(rp("/a/b").parent) == "/a" and str(rp("D:\\a\\b").parent) == "D:\\a"
    print("ok")
