"""The Dreamcast adapters of tools/AutoOnboard/autoonboard.py's later stages: project (the scaffold plus Start Game.bat and the
launcher's catalogue entry), machine (this machine's build settings), boot (a machine-chosen entry and registry row, the
translator's C judged in port form, the kit build and a bounded headless run, the missing functions it called) and
register (the game in Phangrade's catalogue). onboard_dc.py has disc, extract and census.
The Dreamcast translator needs a Ghidra harness per function (dp_judge.py: NOHARNESS without one), so boot runs after the
translate stage (Boot.after; autoonboard.py orders it there) on whatever that pass has judged, finished or partial: every
function without C is a logging stub (port/runtime/port_stub.c, a STUB line in port.log), and those lines are the work
list the gaps stage reports (boot_section). Saturn boots before translate because its overlay.py needs no harness.

Nearest existing: onboard_sat.py - the Saturn stages, whose launcher files, machine settings and catalogue edit these
reuse (onboard_sat.Shape, launcher_files, machine_settings, put_in_catalogue, Register); its boot builds another kit
(gen_saturn, build_saturn) with an SH-2 interpreter fallback the Dreamcast kit has not got. A separate file keeps
onboard_dc.py under the 400-line cap.
"""
import json
import os
import pathlib
import re
import shutil
import sys
import time

import onboard_dc as DC
import onboard_dc_entry as E
from onboard_dc_entry import hardware, pick_entry, tail_jump  # noqa: F401 (moved there)
import onboard_dc_bootsplit as BS
import onboard_dc_hydrate as H  # an AWS coverage workspace: its boot file back from the disc; the kit's edges (support.json)
from onboard_dc_iso import CACHE as ISO_CACHE
import onboard_dclib as DCL
import onboard_dc_rejudge as RJ  # the judge again, bounded, after the translator or judge changed
import onboard_dc_survey as SV  # DP_BOOT_SURVEY=1: every missing piece in one run (off by default)
from onboard_dc_bootsplit import BOOT_DIR, ERROR_LINE, EXIT_LINE, STUB_LINE, port_log_facts  # noqa: F401 (moved there)
import onboard_sat as SAT
import onboard_stages as S

START_BAT = r"""@echo off
rem {name}: written by AutoOnboard (tools/AutoOnboard/autoonboard.py) (project stage): reads .cue/.gdi beside this file or in a subfolder; build/args come from boot ("launch").
cd /d "%~dp0"
{none}set "CUE="
{cached_disc}for %%c in ("%~dp0*.cue" "%~dp0*.gdi") do if not defined CUE set "CUE=%%~fc"
{disc}if not defined CUE for /d %%d in ("%~dp0*") do if /i not "%%~nxd"==".work" if /i not "%%~nxd"=="decomp" if /i not "%%~nxd"=="port" if /i not "%%~nxd"=="data" if /i not "%%~nxd"=="artifacts" if /i not "%%~nxd"=="game-data" if /i not "%%~nxd"=="tools" if /i not "%%~nxd"=="extracted" for /f "delims=" %%c in ('dir /b /s "%%~fd\*.cue" "%%~fd\*.gdi" 2^>nul') do if not defined CUE set "CUE=%%c"
if not defined CUE (
  echo No .cue or .gdi disc image found beside Start Game.bat or in its subfolders.
  pause
  exit /b 1
)
start "" "%~dp0{exe}" --disc "%CUE%" --data-directory "%~dp0data"{args} %*
timeout /t 6 >nul
{shell}"""
DREAMCAST = SAT.Shape(START_BAT, "port.exe", f"port/build/{BOOT_DIR}", (".cue", ".gdi"), "Dreamcast", "DC", ISO_CACHE)
BOOT_S, BOOT_RUN_S, BOOT_TX_S = 1500, 20, 2400  # the build, a 20 s fixed-clock headless run (NEW_GAME.md 8.4), the judge
DP_JUDGE = "targets/dreamcast_sh4/translator/tools/dp_judge.py"
TX_DIR = "translated_port"
MEMO = "memo.jsonl"  # dp_judge --memo in TX_DIR: a PASS judged before is kept, so judging again costs the new ones  # in the workspace; game.json translator_c "dir" is ../decomp/translated_port
ENTRY_NAME = "Onboard_Entry"
REGISTRY = "onboard.json"  # readable/names/onboard.json: the machine's registry rows, written only where none is


def launcher(ctx):
    gj, disc = ctx.project / "port" / "game.json", getattr(ctx, "disc", None)
    if not disc and gj.is_file() and (configured := json.loads(gj.read_text(encoding="utf-8")).get("disc")):
        disc = gj.parent / configured
    return SAT.launcher_files(ctx.project, ctx.name, disc, DREAMCAST)


class Project(S.Scaffold):
    def local(self, ctx):
        """What autoonboard.py --host writes in the local project on every run: the launcher files."""
        return launcher(ctx)

    def calls(self, ctx):
        return S.Scaffold.calls(self, ctx) + ["write Start Game.bat (Core shape, port.exe --disc) and the launcher's "
                                              "catalogue entry"]

    def run(self, ctx):
        got = S.Scaffold.run(self, ctx)
        made = launcher(ctx)
        got["paths"].update({"start": str(ctx.project / "Start Game.bat"),
                             "catalogue entry": str(ctx.project / S.STATE_DIR / SAT.CATALOGUE_ENTRY)})
        if made:
            got["numbers"]["made"] += len(made)
            got["message"] = "made " + ", ".join(made) + ("" if got["message"] == "all there already"
                                                          else "; " + got["message"])
        got["next"] = [x.replace("<Game>_DreamCast_NativePort", f"{SAT.camel(ctx.name)}_DC_NativePort")
                       for x in got.get("next", [])]
        return got


def scripts_on_path():
    """pip's ninja and cmake are beside this Python (Scripts); an ssh session's PATH can lack that folder: added for this run when so."""
    d = pathlib.Path(sys.executable).parent / "Scripts"
    if shutil.which("ninja") or not (d / "ninja.exe").is_file():
        return False
    os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
    return True


class Machine(S.Built):
    """This checkout's config.local.json has Ghidra, Java, 32-bit MSVC and vcpkg (SDL3 for the kit): taken from another
    checkout or a known place when missing (onboard_sat.machine_settings), and ninja is on PATH. No signature library:
    the Dreamcast has no symbol stage."""
    tools = ()

    def calls(self, ctx):
        return [f"config.local.json: {', '.join(k for k, *_ in SAT.MACHINE_KEYS)} (missing ones from another checkout's "
                "config.local.json or a known place)", "ninja on PATH (or $NINJA)"]

    def run(self, ctx):
        sets, gone, notes = SAT.machine_settings(ctx.tool, ctx.project)
        if sets:
            S.set_config_local(ctx.tool, sets)
        import onboard_coverage
        builds = os.name == "nt" and not onboard_coverage.is_coverage(ctx.project) and getattr(ctx, "boot_prewarm", "") != "off"  # a Linux server and a coverage-only run build no kit (autoonboard sets boot_prewarm off for --coverage; the mark on disc is only written when a left-out stage was planned, so --until symbols has none)
        if builds and not (scripts_on_path() or shutil.which("ninja") or os.environ.get("NINJA")):
            gone.append(("ninja", "ninja on PATH (the kit build)", "py -3.12 -m pip install ninja"))
        did, how = DC.ghidra_lang(ctx.tool) if not gone else (None, None)
        notes += [did] if did else []
        gone += [("ninja", "the SH-4 tcfix language in Ghidra", how)] if how else []  # "ninja": a command to run, not a config key
        nums = {"settings written": len(sets), "missing": len(gone)}
        if gone:
            cfgf = ctx.tool / "config.local.json"
            raise S.StageError("this machine lacks " + "; ".join(f"{w} ({k})" for k, w, _ in gone)
                               + ("; " + "; ".join(notes) if notes else ""),
                               [f'"{k}" in {cfgf}' if k != "ninja" else w for k, w, _ in gone],
                               " | ".join(f'set "{k}": "<{s}>" in {cfgf}' if k != "ninja" else s for k, _, s in gone),
                               numbers=nums)
        return {"numbers": nums, "paths": {"config": str(ctx.tool / "config.local.json")},
                "message": "build settings in place" + ("; " + "; ".join(notes) if notes else ""), "next": []}


class Register(SAT.Register):
    shape = DREAMCAST


# -------------------------------------------------------------------------------------------------------------- boot
def starter(ctx, image):
    """port/game.json from what the project knows (port/CONTRACT.md keys); the entry is filled by pick_entry."""
    sys.path.insert(0, str(ctx.tool / "port" / "tools"))
    import game_config
    cfg = json.loads((S.ws_of(ctx) / "project.json").read_text(encoding="utf-8"))
    disc = None
    if image:
        image = pathlib.Path(image).resolve()
        disc = "../" + image.name if image.parent == ctx.project.resolve() else image.as_posix()
    return {"name": ctx.name, "contract": ".".join(map(str, game_config.contract_version())),
            "decomp": "../decomp", "entry": {"name": None, "addr": None},
            "image_base": str(cfg.get("load_address") or "8c010000"), "boot_file": None, "disc": disc,
            "sdk": [], "sources": [], "hardware": {},
            "translator_c": {"dir": f"../decomp/{TX_DIR}", "mode": "only", "unproven": True},
            "boot_sha256": [cfg["binary_sha256"]] if cfg.get("binary_sha256") else []}


def registry(ws):
    """{addr: entry} of every readable/names/*.json, the machine's own file included."""
    names = {}
    for f in sorted((ws / "readable" / "names").glob("*.json")):
        try:
            names.update(json.loads(f.read_text(encoding="utf-8")).get("functions") or {})
        except ValueError:
            pass
    return names


def proto_name(proto):
    m = re.search(r"(\w+)\s*\(", proto or "")
    return m.group(1) if m else None


def set_entry(ctx, gj):
    """Fills game.json "entry" when a person has not: pick_entry's address, named from the registry when it holds a
    void(void) row there, else a machine row (readable/names/onboard.json, ENTRY_NAME). Returns what was done, or None."""
    g, ws = json.loads(gj.read_text(encoding="utf-8")), S.ws_of(ctx)
    was = g.get("entry") or {}
    f = ws / "readable" / "names" / REGISTRY
    mine = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"functions": {}}
    machine = (mine.get("functions", {}).get(was.get("addr")) or {}).get("machine") == "autoonboard"
    if was.get("name") and was.get("addr") and not machine:
        return E.entry_row(ws, was, REGISTRY, registry(ws))  # a person's entry stays; its registry row made when none
    start = E.start_of(ws, json.loads((ws / "project.json").read_text(encoding="utf-8")), None if RJ.has_ghidra(ws) else registry(ws))
    addr = start["addr"]
    if start["gap"]:
        start_gap(ctx, ws, start)
    if not addr or (machine and addr == was.get("addr")):
        return None
    made = [f"start chain: {start['how']}"] if start["how"] else []
    if machine:  # the machine's earlier choice: its row goes (the boot stage chooses better now)
        del mine["functions"][was["addr"]]
        f.write_text(json.dumps(mine, indent=1) + "\n", encoding="utf-8", newline="\n")
        made.append(f"the machine's entry {was['addr']} replaced")
    names = registry(ws)
    row = names.get(addr)
    if row is None:
        f = ws / "readable" / "names" / REGISTRY
        have = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"functions": {}}
        have.setdefault("functions", {})[addr] = {"proto": f"void {ENTRY_NAME}(void)", "machine": "autoonboard"}
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(have, indent=1) + "\n", encoding="utf-8", newline="\n")
        made.append(f"a registry row {addr} {ENTRY_NAME} ({f.name})")
        row = have["functions"][addr]
    g["entry"] = {"name": proto_name(row.get("proto")), "addr": addr}
    gj.write_text(json.dumps(g, indent=1) + "\n", encoding="utf-8", newline="\n")
    return "; ".join(made + [f"entry {g['entry']['name']} {addr} (machine-chosen: the boot file's start, or where its "
                             "hardware set-up or loader hands over)"])


CATALOG_S, PREPARE_S = 1800, 900


def start_gap(ctx, ws, start):
    """The game's start is no catalog function (only a loader's stored address reaches it): project.json
    catalog_overrides "entry" gets it (as tools/data_funcs.py --add), the catalog is made again (decomp.py catalog) and
    the function is prepared (tools/prepare_list.py; the translate stage's rows file records it), so the port-form judge
    translates and judges it like the rest. Raises when the catalog still lacks it."""
    sys.path.insert(0, str(ctx.tool / "tools"))
    from common import write_project_json
    a, pj = start["addr"], ws / "project.json"
    raw = pj.read_bytes().decode("utf-8")
    data = json.loads(raw)
    entries = data.setdefault("catalog_overrides", {}).setdefault("entry", [])
    if a not in entries:
        entries.append(a)
        write_project_json(pj, raw, data)
    why = f"onboard boot of {ctx.name}: the game's start {a} made a function ({start['how']})"
    S.run_tool(ctx, "boot", ["decomp.py", "--project", ws, "catalog"], CATALOG_S, why=why, changed=f"catalog_overrides entry {a}")
    cat = {f["addr"] for f in json.loads((ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]}
    if a not in cat:
        raise S.StageError(f"the game's start {a} is not a function of the catalog after decomp.py catalog ({start['how']})",
                           [f"a catalog function at {a}"], f"read {S.log_path(ctx, 'boot')} (the Ghidra catalog run)")
    if not (ws / "harness" / a / "meta.json").is_file():
        S.run_tool(ctx, "boot", ["tools/prepare_list.py", "--project", ws, a, "--slots", "1", "--kill-s", PREPARE_S,
                                 "--rows", ws / "state" / "wave_game_prepare.tsv"], PREPARE_S + 300,
                   why=f"onboard boot of {ctx.name}: prepare the game's start {a}", produces=ws / "harness" / a)


def harnesses(ws):
    return sum(1 for _ in (ws / "harness").glob("*/meta.json")) if (ws / "harness").is_dir() else 0


def unjudged(ws, txd):
    """Harnesses with no row in the judge's results files (translated_port/results_translated_sp_*.json): the translate
    stage made them after the last judge (a partial pass goes on between boots)."""
    rows = set()
    for r in txd.glob("results_translated_sp_*.json") if txd.is_dir() else ():
        try:
            rows |= {x["addr"] for x in json.loads(r.read_text(encoding="utf-8"))}
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(p.parent.name for p in (ws / "harness").glob("*/meta.json") if p.parent.name not in rows) \
        if (ws / "harness").is_dir() else []


def boot_inputs(ctx, gj):
    """[(what is missing, what supplies it)] before a build can start (the translator's C is made before this)."""
    sys.path.insert(0, str(ctx.tool / "port" / "tools"))
    import game_config
    g, ws, out = json.loads(gj.read_text(encoding="utf-8")), S.ws_of(ctx), []
    entry = g.get("entry") or {}
    if not (entry.get("name") and entry.get("addr")):
        out.append((f"{gj} \"entry\": the game's first function to call, void name(void), name and address",
                    "the census's catalog (pick_entry takes the boot file's start), or a person's choice"))
    elif not re.search(r"^\s*void\s+\w+\s*\(\s*(void)?\s*\)", (registry(ws).get(entry["addr"]) or {}).get("proto", "")):
        out.append((f"a registry entry {entry['addr']} with a void(void) prototype", "the registry (readable/names)"))
    tx = (g.get("translator_c") or {}).get("dir")
    txd = (gj.parent / tx).resolve() if tx else None
    if not txd or not DC.tx_count(txd):
        out.append((f"the translator's C judged in port form ({txd or 'game.json translator_c dir'})",
                    f"the translate stage's harnesses, then py -3.12 {DP_JUDGE} --ws {ws} --out {txd or 'DIR'} "
                    "--sp-input --all (this stage runs it)"))
    if not game_config.vcvars32():
        out.append(("32-bit MSVC (vcvars32.bat)", 'Visual Studio 2022 C++ and config.local.json "vcvars"'))
    if not (scripts_on_path() or shutil.which("ninja") or os.environ.get("NINJA")):
        out.append(("ninja on PATH", "py -3.12 -m pip install ninja"))
    return out


def label(what):
    return re.split(r" \(|: ", what, maxsplit=1)[0]


def judge_port_form(ctx, ws, txd):
    """dp_judge.py --sp-input --all over every harness; AWS coverage harnesses (no vectors.txt) get rows from RJ.coverage_rows."""
    n_cov, only = RJ.coverage_rows(ctx, ws, txd)
    if n_cov and not only:
        return n_cov
    n = harnesses(ws)
    if not n:
        raise S.StageError(f"no Ghidra harnesses in {ws / 'harness'}: the Dreamcast translator works per prepared "
                           "function", ["the translate stage's harnesses"], "autoonboard.py --from translate")
    rc, tail = S.run_tool(ctx, "boot", [DP_JUDGE, "--ws", ws, "--out", txd, "--sp-input", "--all", "--memo",
                                        txd / MEMO, *RJ.keep_args(txd), *RJ.only_args(ctx, only)], RJ.bound(ctx, BOOT_TX_S, RJ.BUILD_KEEP_S, "the judge"),
                          why=f"onboard boot of {ctx.name}: the translator's C in port form for {n} harness(es)",
                          produces=txd, changed=f"{n} harnesses, judge files {RJ.stamp(ctx.tool)}")
    if not DC.tx_count(txd):
        raise S.StageError(f"dp_judge.py exited {rc}, no C in {txd}: {' | '.join(tail[-3:])}", ["the translator's C judged in port form"], f"read {S.log_path(ctx, 'boot')}")
    RJ.settle(ctx, txd, rc, tail, only)  # coverage rows merged back; the stamp only after a whole run; an error stops the boot
    return DC.tx_count(txd)


def boot_section(project):
    """GAPS.md's boot part: what the last boot run called that has no C (STUB lines), how it ended."""
    log, st = BS.boot_log(project)
    if st in ("pending", "failed"):  # DP_BOOT_SPLIT: the whole run's log is not there yet (onboard_dc_bootsplit)
        return [f"Boot: the gap boot is {st} ({BS.rdir(project / 'port') / BS.MARK})"], {"stubs hit": st, "boot gaps": st}
    if not log.is_file():
        return ["Boot: no run yet (port/build/onboard_run/port.log): the boot stage writes it"], {"stubs hit": "no run"}
    f = port_log_facts(log)
    out = [f"Boot ({log}): ended by {f['exit'] or 'no EXIT line'} at or after {f['progress']} vertical blanks, {f['scenes']} "
           f"scenes drawn; error: {f['fault'] or f['first'] or 'none'}",
           f"- functions called with no C (STUB lines, in call order): {len(f['stubs'])}"]
    out += [f"  - `{a}` {n}" for _, a, n in f["stubs"][:60]] + (["  - ..."] if len(f["stubs"]) > 60 else [])
    return out, {"stubs hit": len(f["stubs"]), "boot vertical blanks": f["progress"]}


def step_seconds(steps, judge_s, reused):  # the port-form judge's seconds, then build.py's last row's (build_steps.py)
    got = json.loads(steps.read_text(encoding="utf-8").splitlines()[-1])["steps"] if steps.is_file() else []
    secs = lambda n: round(sum(s[1] for s in got if s[0] == n), 1)  # noqa: E731
    return {"judge s": judge_s, "gen s": secs("gen"), "compile s": secs("build"), "run s": secs("run"), "reused": reused,
            "build seconds of": "an earlier build: jobreg reused it, nothing built or ran now" if reused else "this run"}


class Boot(S.Built):
    after = ("translate",)  # needs the translate stage's harnesses; a partial pass is enough (autoonboard.ordered)
    tools = ("port/tools/build.py", "port/tools/gen_port.py", "port/tools/game_config.py", DP_JUDGE, "tools/jobreg.py",
             "tools/bounded.py", "tools/data_funcs.py", *DCL.Symbols.tools)

    def calls(self, ctx):
        return ["the symbols stage's Dreamcast library naming first, when readable/names/library.json is missing or older "
                "than its inputs (onboard_dclib.ensure)", "Start Game.bat and the catalogue entry (DREAMCAST shape)",
                "port/game.json: a starter when there is none; the entry machine-chosen (the boot file's start) with a "
                f"registry row readable/names/{REGISTRY} when a person has set none",
                f"tools/jobreg.py run -- tools/bounded.py {BOOT_TX_S} -- {DP_JUDGE} --ws WS --out WS/{TX_DIR} --sp-input "
                f"--all --memo WS/{TX_DIR}/{MEMO} --keep-pass RESULTS (again when some are not judged or the translator or "
                "judge files changed: onboard_dc_rejudge.py)",
                f"tools/jobreg.py run -- tools/bounded.py {BOOT_S} -- port/tools/build.py --game <project>/port "
                f"--build-dir {BOOT_DIR} --no-build-gc --run --seconds {BOOT_RUN_S} -- --fixed-clock 1 {' '.join(BS.PRESSES)}",
                f"read port/build/{BOOT_DIR}_run/port.log: EXIT line, vertical blanks, STUB lines (missing functions)"
                ] + BS.calls()

    def run(self, ctx):
        port, ws, made = ctx.project / "port", S.ws_of(ctx), [m for m in launcher(ctx) if not m.startswith("kept ")]
        gj, made = port / "game.json", made + [x for x in (H.hydrate(ctx, ws), DCL.ensure(ctx)) if x]  # the kit's edges, the boot file from the disc (AWS coverage), the library names
        if not gj.exists():
            port.mkdir(parents=True, exist_ok=True)
            gj.write_text(json.dumps(starter(ctx, H.image(ctx)),
                                     indent=1) + "\n", encoding="utf-8", newline="\n")
            made.append(f"wrote a starter {gj}")
        got = set_entry(ctx, gj)
        made += [got] if got else []
        made += [x for x in (H.disc_here(ctx, gj), E.unproven_on(ws, gj, REGISTRY), E.console_on(gj), RJ.restore_ghidra(ctx, ws),  # AWS coverage: no Ghidra
                             E.auto_entries(ctx, ws) if RJ.has_ghidra(ws) else None, RJ.prepare_new(ctx, ws), H.overlays(ctx)) if x]
        g = json.loads(gj.read_text(encoding="utf-8"))
        txd = (gj.parent / ((g.get("translator_c") or {}).get("dir") or f"../decomp/{TX_DIR}")).resolve()
        t0 = time.monotonic()
        redo = RJ.due(ctx.tool, txd, ws)
        made += [f"judged again: {redo}"] if redo and harnesses(ws) else []
        ntx = judge_port_form(ctx, ws, txd) if harnesses(ws) and (not DC.tx_count(txd) or unjudged(ws, txd) or redo) \
            else DC.tx_count(txd)
        judge_s, made = round(time.monotonic() - t0, 1), made + RJ.cut_notes(ctx)  # a job bounded to end in the press
        gone = boot_inputs(ctx, gj)
        if gone:
            lab = [label(w) for w, _ in gone]
            raise S.StageError("no build tried: " + "; ".join(made + [f"{len(gone)} input(s) missing: " + ", ".join(lab)]),
                               [w for w, _ in gone], " | ".join(f"{x}: {s}" for x, (_, s) in zip(lab, gone)))
        t_try = BS.before_boot(port)  # DP_BOOT_SPLIT: an earlier gap boot ends first; off, its marker goes
        rc, tail = S.run_tool(ctx, "boot", ["port/tools/build.py", "--game", port, "--build-dir", BOOT_DIR,
                                            "--no-build-gc", "--run", "--seconds", BOOT_RUN_S, "--", "--fixed-clock",
                                            "1", *BS.PRESSES, *(SV.port_args() or BS.gate_args())], RJ.bound(ctx, BOOT_S), why=f"onboard boot try of {ctx.name}: build and a "
                                                              f"{BOOT_RUN_S} s headless run",
                              changed=f"{ntx} translated; {DC.tx_key(ctx, gj, txd)}")
        bdir = port / "build" / BOOT_DIR
        reused = any(S.REUSED in ln for ln in tail)
        exe = bdir / "port.exe" if (bdir / "port.exe").is_file() and BS.ran_now(port, t_try, reused) else None
        plog = BS.after_gate(ctx, port, reused, BS.DEEP_S, ["--fixed-clock", "1", *BS.PRESSES]) if exe else pathlib.Path(BS.NO_RUN)
        f = port_log_facts(plog)
        nums = {"translated (port form)": ntx, "harnesses": harnesses(ws), "entry": g["entry"].get("addr"),
                "built": bool(exe), "vertical blanks": f["vb"], "ended by": f["exit"] or f"no EXIT line (rc {rc})",
                "scenes drawn": f["scenes"], "stubs hit": len(f["stubs"]),
                "first stubs": ", ".join(f"{a} {n}" for _, a, n in f["stubs"][:5]) or "none",
                **step_seconds(port / "build" / f"{BOOT_DIR}.steps.jsonl", judge_s, reused), **BS.pending_nums(plog),
                **(SV.write(ctx.project, plog) if SV.on() and exe else {})}
        if not exe or not SAT.ran_enough(f["exit"], f["vb"]):
            raise S.StageError(f"boot: {'built' if exe else 'not built'}, build.py exit {rc}, {f['vb']} vertical blanks, "
                               f"ended by {f['exit'] or 'no EXIT line'}; {E.missing_text(ws, txd, f['stubs'], g['entry'])}"
                               + (f"; first error: {f['first']}" if f["first"] else "" if exe else
                                  f"; last lines: {' | '.join(tail[-2:])}"),
                               [f"a headless run that reaches {SAT.HEADLESS_MIN_VB} vertical blanks" if exe
                                else "a port that builds"],
                               f"read {S.log_path(ctx, 'boot')} and {plog}; the STUB lines are the work list (GAPS.md)",
                               numbers=nums)
        return {"numbers": nums, "paths": {"game.json": str(gj), "exe": str(exe), "port.log": str(plog)},
                "launch": {"dir": bdir.relative_to(ctx.project).as_posix(), "args": [],
                           "config": gj.relative_to(ctx.project).as_posix(),
                           "files": sorted(q.name for q in bdir.iterdir() if q.is_file() and q.suffix.lower() in
                                           (".exe", ".dll"))},
                "message": (("; ".join(made) + "; ") if made else "") + f"built and ran {BOOT_RUN_S} s headless: "
                           f"{f['vb']} vertical blanks, ended by {f['exit']}, {len(f['stubs'])} missing function(s) "
                           f"called; first error: {f['first'] or 'none'}",
                "next": ["The STUB lines in port.log are functions with no judged C: GAPS.md lists them; translate or "
                         "add them and run --only boot again",
                         "The gap boot records the first picture and response to scripted Start/A presses"]}
