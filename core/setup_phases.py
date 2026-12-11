"""Phase seconds of decomp.py setup's Ghidra launch (core/ghidra.setup), used by tools/game_setup.py's census.

Phase seconds (DP_SETUP_PHASES=0 turns it off): each line where analyzeHeadless starts the import, a script, an
analysis pass or the save is stamped as it arrives, and state/ghidra_setup_phases.json gets {phase: seconds}: the gaps
between stamps, "start" from the launch to the first stamp, the last phase until the process exits. A phase name seen
twice adds up. game_setup.ghidra_step copies it into state/game_setup.json under ghidra_setup "phases".

The decode check in this launch (DP_SETUP_DECODE=0 turns it off: game_setup's own second launch, as before):
game_setup.ghidra_step sets DP_SETUP_DECODE_OUT for its `decomp.py setup`, and run() adds the kit's
tools/ghidra_tools as a second -scriptPath entry and TcDecodeCheck.java as the last postScript (after TcCatalog,
before the save). The oracle scripts folder (paths.sync_scripts) and so every harness's oracle stamp stay as they
are: TcDecodeCheck is not copied into it. analyzeHeadless.bat splits an unquoted argument at ";", so command()
quotes such an argument on Windows (a command with none stays the list it was).

Nearest existing: core/prepare_timing - stamps one function's prepare by its own marks into prepare_timing.jsonl,
not the setup run's script and analysis phases.
"""
import json
import os
import pathlib
import re
import subprocess
import time

from . import paths

FILE = "ghidra_setup_phases.json"
_MARK = re.compile(r"INFO\s+(?:SCRIPT:\s*(?:.*[\\/])?(\w+)\.java|(ANALYZING all)|(ANALYZING changes)|"
                   r"REPORT:\s*(Save) succeeded|(IMPORTING): file)")
_NAMES = ("analysis", "post-analysis", "save", "import")


def on():
    return os.environ.get("DP_SETUP_PHASES", "1") != "0"


class Phases:
    """on_line for core/paths.run_bounded: stamps the phase marks; done() writes the file."""

    def __init__(self):
        self.name, self.last, self.sec = "start", time.monotonic(), {}

    def _close(self, now):
        self.sec[self.name] = self.sec.get(self.name, 0.0) + now - self.last
        self.last = now

    def __call__(self, line):
        m = _MARK.search(line)
        if m:
            self._close(time.monotonic())
            self.name = m.group(1) or _NAMES[next(i for i, g in enumerate(m.groups()[1:]) if g)]

    def done(self):
        self._close(time.monotonic())
        paths.STATE.mkdir(parents=True, exist_ok=True)
        (paths.STATE / FILE).write_text(json.dumps({k: round(v, 1) for k, v in self.sec.items()}, indent=1) + "\n",
                                        encoding="utf-8", newline="\n")


DECODE_OUT = "DP_SETUP_DECODE_OUT"  # set by game_setup.ghidra_step (DP_SETUP_DECODE not 0): TcDecodeCheck's output
TOOLS_SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "tools" / "ghidra_tools"


def command(cmd):
    """cmd for core/paths.run_bounded: on Windows, with an argument holding ";" (a -scriptPath list), one string with
    that argument in double quotes, so analyzeHeadless.bat keeps it whole; else cmd unchanged."""
    if os.name != "nt" or not any(";" in a for a in cmd):
        return cmd
    assert not any('"' in a for a in cmd if ";" in a), cmd
    return " ".join(f'"{a}"' if ";" in a else subprocess.list2cmdline([a]) for a in cmd)


def with_decode(args):
    """args plus the decode check (module doc) when DECODE_OUT is set; else args."""
    out = os.environ.get(DECODE_OUT)
    if not out:
        return args
    i = args.index("-scriptPath") + 1
    sp = args[i] if str(TOOLS_SCRIPTS) in args[i].split(";") else f"{args[i]};{TOOLS_SCRIPTS}"
    return [*args[:i], sp, *args[i + 1:], "-postScript", "TcDecodeCheck.java", out]


def run(headless, cfg, args, log_name, timeout):
    """core/ghidra._headless(cfg, args, ...) for setup, with the phase seconds written unless off, and the decode
    check (with_decode) when game_setup asks for it."""
    args = with_decode(args)
    phases = Phases() if on() else None
    log = headless(cfg, args, log_name, timeout=timeout, on_line=phases)
    if phases:
        phases.done()
    return log
