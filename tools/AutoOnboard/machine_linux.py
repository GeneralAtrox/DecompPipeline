"""The Linux half of machine_setup.py's ssh calls: which machines are Linux (GM_REMOTE_OS, remote_os.py), the script sent to them
(machine_setup.sh with server_agent.py inside it, and a base64 copy of itself that its start mode writes to disk as the detached job), and
the remote command that runs it. machine_setup.py, machine_spot.py and machine_awscli.py call these for a Linux machine and keep their
PowerShell calls, unchanged, for a Windows one.

The script is saved to a file in <root>/.work/tmp before bash runs it (never `bash -s`): a command in it that reads its standard input
(apt, a package's post-install) would otherwise swallow the rest of the script. Carriage returns are taken out there: a Windows
caller's text-mode pipe (machine_call.call) turns each line end into CR LF. PS-UP is printed before the script is read, as the
PowerShell calls do (machine_call.py), so a slow start is seen the same way.

Nearest existing: machine_call.py (the streamed ssh call both kinds of machine go through) and machine_spot.py (sends spot_watch.ps1 in
pieces) - neither knows the Linux script; machine_setup.py is at its 400-line limit.
"""
import base64
import pathlib
import shlex

import machine_call
import remote_os

SH = pathlib.Path(__file__).with_name("machine_setup.sh")
AGENT = pathlib.Path(__file__).with_name("server_agent.py")


def linux(host):
    return remote_os.remote_os(host) == "linux"


def source():
    """machine_setup.sh, LF line ends, with write_agent() (server_agent.py as a here-document) and JOB_B64 (the script itself, for start)."""
    text = SH.read_text(encoding="utf-8").replace("\r\n", "\n")
    agent = AGENT.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n") + "\n"
    assert "DP_AGENT_EOF" not in agent and "#AGENT_HERE" in text and "#JOB_B64_HERE" in text
    text = text.replace("#AGENT_HERE", 'write_agent() {\n    mkdir -p "$AGENT_DIR"\n    cat > "$AGENT_DIR/server_agent.py" <<\'DP_AGENT_EOF\'\n'
                        + agent + "DP_AGENT_EOF\n}", 1)
    text = text.replace("#JOB_B64_HERE", "JOB_B64='%s'" % base64.b64encode(text.encode("ascii")).decode("ascii"), 1)
    text.encode("ascii")  # plain ASCII on the wire
    return text


def remote_cmd(mode, log_from=0, minutes=0, extra=()):
    """The command line ssh runs there: UP, the script from stdin saved to a file, bash on it, the file removed, its exit code kept."""
    args = " ".join(shlex.quote(str(a)) for a in [mode, int(log_from), int(minutes), *extra])
    return ('echo %s; mkdir -p ~/dp/.work/tmp && f=$(mktemp ~/dp/.work/tmp/setup.XXXXXX) && tr -d "\\r" > "$f" && bash "$f" %s; r=$?; '
            'rm -f "$f"; exit $r' % (machine_call.UP, args))


if __name__ == "__main__":
    s = source()
    assert s.count("DP_AGENT_EOF") == 2 and "JOB_B64='" in s and "\r" not in s
    print("ok: %d bytes; %s" % (len(s), remote_cmd("check")))
