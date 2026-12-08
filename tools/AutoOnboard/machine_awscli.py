"""Checks or installs the AWS command line on a machine reached by an ssh alias (opt-in: a machine that fetches discs from an S3 bucket).

  py -3.12 tools/AutoOnboard/machine_setup.py --host aws --check --aws-cli      adds "aws-cli" to what is missing
  py -3.12 tools/AutoOnboard/machine_setup.py --host aws --install --aws-cli    installs it first (aws_cli_setup.ps1), then the usual install
  py -3.12 tools/AutoOnboard/machine_awscli.py --host aws check|install         on its own

The Windows side is aws_cli_setup.ps1 (Windows PowerShell 5.1, over ssh stdin like machine_setup.ps1). 7-Zip, which unpacks a disc kept in the
bucket as a .7z, is already part of machine_setup.ps1. The Game Monitor's disc fetch (GameMonitor/app/gm_bucketrun.py) runs the same script
itself when the machine has no aws, so a machine never waits on a hand step.

Nearest existing: machine_spot.py (a small separate script beside machine_setup.ps1, sent the same way); machine_setup.ps1 is at its 400-line limit.
"""
import argparse
import pathlib
import subprocess
import sys

PS1 = pathlib.Path(__file__).with_name("aws_cli_setup.ps1")


def source():
    text = PS1.read_text(encoding="utf-8")
    text.encode("ascii")
    return text


def run(host, mode, seconds=None):
    """The script's output lines. RuntimeError with the plain reason when ssh cannot run it."""
    import onboard_remote  # GM_SSH_OPTS: a rented server's address from its last start
    import machine_linux  # a Linux server: machine_setup.sh's awscli modes (the snap package)
    lin = machine_linux.linux(host)
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *onboard_remote.ssh_opts(host), host,
           machine_linux.remote_cmd("awscli-" + mode) if lin else
           'powershell -NoProfile -ExecutionPolicy Bypass -Command "& ([ScriptBlock]::Create([Console]::In.ReadToEnd())) -Mode %s"' % mode]
    try:
        r = subprocess.run(cmd, input=machine_linux.source() if lin else source(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds or (600 if mode == "install" else 120))
    except subprocess.TimeoutExpired:
        raise RuntimeError("%s did not answer in time" % host) from None
    if r.returncode and not r.stdout.strip():
        raise RuntimeError((r.stderr or "ssh exit %d" % r.returncode).strip()[-300:])
    return r.stdout.splitlines()


def main():
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("mode", choices=("check", "install"))
    a = ap.parse_args()
    try:
        print("\n".join(run(a.host, a.mode)))
    except RuntimeError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
