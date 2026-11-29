"""Which agent program runs a fix session, if any: `claude`, a custom command, or none.

Nearest existing: core/agent_cli.claude_command - builds one program's command line; it cannot say that no program is
there, so a machine without `claude` stopped every worker.

Choice order (never required): env TCD_AGENT_COMMAND, then config `agent_command` (both: "custom"), then config
`agent_runner` ("none", or "claude"), then auto: `claude` (config "claude" names its command) when it is on PATH,
else "none". With "none" every fix step writes a job folder any agent or person can take (core/handoff.py,
tools/agent_job.py); nothing waits on a program and no worker stops.

Presets: `claude` (core/agent_cli.claude_command, unchanged) and `none`. Any other program runs through the generic
`agent_command` template (custom_argv); no other program's flags are assumed here, since none was confirmed from that
program's own help. Model tiers are small / medium / large (`haiku` / `sonnet` / `opus` for the claude preset; config
`agent_models` maps them for a custom command's {model}).

`lockdown` is recorded per attempt: which write and read guarantees the pipeline enforced and which only the
program's own flags did. The pipeline always checks the sandbox and harness unchanged and takes only work.c; it cannot
stop a program other than the `claude` preset from READING outside the job folder (e.g. the hidden expected results).
"""
import json
import os
import shutil
import sys

from . import paths

CLAUDE, CUSTOM, NONE = "claude", "custom", "none"

LOCKDOWN = {
    CLAUDE: "cli: writes and reads confined by the claude flags; sandbox and harness checked by the pipeline",
    CUSTOM: "pipeline: sandbox and harness checked unchanged, only work.c taken; reads not confined",
    "handoff": "pipeline: sandbox, harness and judge files checked unchanged at hand-in; reads not confined",
}

NO_PROGRAM = ("No agent program is set on this machine, so the job folder is ready for any agent or person: {folder}. "
              "Read HANDOFF.md there. Hand it in with: py -3.12 tools/agent_job.py submit --project {ws} {addr}")


def choose(cfg):
    """'claude', 'custom' or 'none' (see the module docstring)."""
    if os.environ.get("TCD_AGENT_COMMAND") or cfg.get("agent_command"):
        return CUSTOM
    named = cfg.get("agent_runner")
    if named == NONE:
        return NONE
    if named not in (None, "", CLAUDE):
        raise ValueError(f"agent_runner {named!r}: use \"claude\", \"none\", or set agent_command to any program")
    return CLAUDE if shutil.which(cfg.get("claude") or "claude") else NONE


def lockdown(cfg):
    return LOCKDOWN[choose(cfg)]


def prose_errors(cfg):
    """Scan a session's text for rate-limit and sign-in words (agent.api_error) only for the claude preset: another
    program's transcript may mention "403" or "429" for its own reasons."""
    return choose(cfg) == CLAUDE


def watcher_program(cfg):
    """True when the oracle watcher has a program: env TCD_WATCHER_COMMAND, config `watcher_command`, or the claude preset."""
    if os.environ.get("TCD_WATCHER_COMMAND") or cfg.get("watcher_command"):
        return True
    return cfg.get("agent_runner") != NONE and bool(shutil.which(cfg.get("claude") or "claude"))


TIERS = ("small", "medium", "large")
TIER_OF = {"haiku": "small", "sonnet": "medium", "opus": "large"}  # the claude preset's names for the three tiers


def tier(model):
    """small / medium / large of a configured model name (a claude alias, a tier, or a full claude-<family>-... id)."""
    m = (model or "").lower()
    if m in TIERS:
        return m
    return next((t for k, t in TIER_OF.items() if k in m), "small")


def custom_argv(cfg, cmd):
    """agent_command / TCD_AGENT_COMMAND as run: {python} -> this Python, {root} -> the kit, {model} -> config
    `agent_models`[tier] (else the configured name), {tier} -> small / medium / large. The prompt goes on stdin and the
    working directory is the sandbox. A generic template for any program: no flags of another program are assumed."""
    t = tier(cfg.get("model"))
    model = (cfg.get("agent_models") or {}).get(t) or cfg.get("model") or ""
    return [sys.executable if c == "{python}" else
            c.replace("{root}", str(paths.TOOL)).replace("{model}", model).replace("{tier}", t) for c in cmd]


def judge_before(cfg):
    """A program without the claude preset's write confinement (lockdown 'pipeline'): the judge's own files as they are
    before the session (core/handoff.judge_files), else None (the claude preset: confined by its flags)."""
    if choose(cfg) != CUSTOM:
        return None
    from . import handoff
    return handoff.judge_files()


def judge_changed(before):
    """The judge files that changed since judge_before ([] when none, or nothing was recorded). A changed judge taints
    every verdict, so the caller stops every worker and names them."""
    if before is None:
        return []
    from . import handoff
    now = handoff.judge_files()
    return sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))


def model_cfg(cfg, addr):
    """cfg for addr's agent attempts. state/escalate.json ({addr: model}) names the leftovers escalated to a
    stronger model: they get escalate_budget_usd and escalate_timeout_s per attempt instead of the defaults.
    (Moved from core/job.py.)"""
    try:
        model = json.loads((paths.STATE / "escalate.json").read_text(encoding="utf-8")).get(addr)
    except (OSError, ValueError):
        model = None
    if not model:
        return cfg
    return dict(cfg, model=model, attempt_budget_usd=cfg.get("escalate_budget_usd", 5.0),
                attempt_timeout_s=cfg.get("escalate_timeout_s", 1800))
