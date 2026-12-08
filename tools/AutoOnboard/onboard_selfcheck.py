"""Self-check of the kit's imports for each console's steps, in a few seconds, with no game: `autoonboard.py --console C|all --selfcheck`.

It reads the stage files each step uses (the adapter modules of onboard_stages and the kit scripts they call) and every kit module
they import, walks each file's syntax tree (imports written inside functions too, and `__import__("x")` / `import_module("x")` with a
literal name), and resolves each top-level name with importlib.util.find_spec on the central path of onboard_paths.py. Nothing of the
game and no kit code beyond the stage table's own imports is run. An import guarded by `except ImportError` is optional and skipped.
Three kinds of finding, each with the step that needs it and the one action that fixes it:
  kit      a kit module that is not found or does not parse: the kit's files are incomplete or broken, update the kit
  package  a third-party Python package that is not installed (requirements.txt): the machine's Set it up route
  tool     a kit script a stage calls that is not in this copy of the kit
Last line: SELFCHECK {json}. Exit 0 when nothing is missing, 1 otherwise. Not covered: module names built at run time, imports in
files a stage runs by another route (ssh scripts, .ps1), and sys.path edits a file makes for itself.
used by: tools/GameMonitor/app/gm_selfcheck.py (when the app opens and before a step), tools/merge_check.py (a merge gate).

Nearest existing: onboard_stages.need_tools - it checks, when a stage starts, that the kit scripts it calls exist; it follows no import
and runs after the step has started. machine_setup.py checks a machine's installed tools over ssh; the kit's own imports it cannot see.
"""
import ast
import functools
import importlib.util
import json
import pathlib
import subprocess
import sys
import time
import types

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(HERE), str(HERE.parent)) if p not in sys.path]
import onboard_paths  # noqa: E402

TOOL = HERE.parents[1]
ALIASES = {"dc": "dreamcast", "sat": "saturn", "gc": "gamecube", "x360": "xbox360"}
PIP = {"PIL": "Pillow", "yaml": "PyYAML", "cv2": "opencv-python"}
CATCHES = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}
FIX_KIT = "the kit's files are incomplete or broken: update the kit"
FIX_PKG = "press Set it up for this machine (the app never installs anything itself)"
_parsed = {}


def imports(path):
    """([(name, [from-names], level, optional, line)], dynamic, error, edits_path) of one file; imports inside functions included.
    edits_path: the file puts folders on sys.path itself, so a module it imports that exists in the kit is its own business."""
    key = str(path)
    if key in _parsed:
        return _parsed[key]
    out, dyn, own = [], [0], [False]

    def visit(node, opt):
        if isinstance(node, ast.Try):
            caught = any(h.type is None or any(isinstance(n, ast.Name) and n.id in CATCHES for n in ast.walk(h.type)) for h in node.handlers)
            for n in node.body:
                visit(n, opt or caught)
            for n in node.handlers + node.orelse + node.finalbody:
                visit(n, opt)
            return
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
            opt = True
        if isinstance(node, ast.Import):
            out.extend((a.name, [], 0, opt, node.lineno) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            out.append((node.module or "", [a.name for a in node.names], node.level, opt, node.lineno))
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            own[0] = own[0] or name == "import_tools"
            if name in ("__import__", "import_module") and node.args:
                a = node.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    out.append((a.value, [], 0, opt, node.lineno))
                else:
                    dyn[0] += 1
        if isinstance(node, ast.Attribute) and node.attr == "path" and isinstance(node.value, ast.Name) and node.value.id == "sys":
            own[0] = True  # code, not a comment or a docstring
        for n in ast.iter_child_nodes(node):
            visit(n, opt)
    try:
        src = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
        visit(ast.parse(src), False)
        got = (out, dyn[0], None, own[0])
    except (SyntaxError, ValueError, OSError) as e:
        got = ([], 0, f"{type(e).__name__}: {e}", False)
    _parsed[key] = got
    return got


@functools.lru_cache(maxsize=1)
def head_files():
    """{module name: HEAD path} of the modules and packages the kit's git commit holds (a module that was there is the kit's own)."""
    try:
        r = subprocess.run(["git", "-C", str(TOOL), "ls-tree", "-r", "--name-only", "HEAD"], capture_output=True, timeout=30)
        names = r.stdout.decode("utf-8", "replace").split("\n") if r.returncode == 0 else []
    except (OSError, subprocess.TimeoutExpired):
        names = []
    return {(p.rsplit("/", 2)[-2] if p.endswith("/__init__.py") else p.rsplit("/", 1)[-1][:-3]): p
            for p in names if p.endswith(".py") and not p.startswith(".work/")}


def _on_disk(module):
    path = head_files().get(module)
    return bool(path and (TOOL / path).is_file())


def under(p):
    try:
        return pathlib.Path(p).resolve().is_relative_to(TOOL)
    except (OSError, ValueError):
        return False


@functools.lru_cache(maxsize=None)
def resolve(name):
    """('std'|'kit'|'missing', [kit .py files it leads to]) for a dotted import name; the top-level name by find_spec only."""
    top, *rest = name.split(".")
    if top in sys.stdlib_module_names or top in sys.builtin_module_names:
        return "std", []
    try:
        spec = importlib.util.find_spec(top)
    except (ImportError, ValueError, AttributeError):
        spec = None
    if spec is None:
        return "missing", []
    where = list(spec.submodule_search_locations or []) or [spec.origin]
    if not any(w and under(w) for w in where):
        return "third", []
    if not spec.submodule_search_locations:
        return "kit", [pathlib.Path(spec.origin)]
    here, files = pathlib.Path(where[0]), []
    for part in rest:  # import core.paths: walk the package folders, never import them
        if (here / (part + ".py")).is_file():
            files.append(here / (part + ".py"))
            break
        if (here / part).is_dir():
            here = here / part
        else:
            return "missing", []
    init = pathlib.Path(where[0]) / "__init__.py"
    return "kit", files + ([init] if init.is_file() else [])


def sub_files(name, names):
    """`from pkg import mod`: the kit files of those names that are submodules of the package."""
    kind, files = resolve(name) if name else ("std", [])
    if kind != "kit" or not files or not names:
        return []
    pkg = files[-1].parent if files[-1].name == "__init__.py" else None
    return [pkg / (n + ".py") for n in names if pkg and (pkg / (n + ".py")).is_file()]


def rel(p):
    try:
        return pathlib.Path(p).resolve().relative_to(TOOL).as_posix()
    except ValueError:
        return str(p)


def walk(roots, seen_all):
    """Everything the root files import, transitively. Returns (kit findings, package findings, dynamic count); each is keyed so that
    one module missing in several files is one finding naming the first file."""
    kit, pkg, dyn, todo, seen = {}, {}, 0, [pathlib.Path(r) for r in roots], set()
    while todo:
        f = todo.pop()
        if str(f) in seen:
            continue
        seen.add(str(f))
        seen_all.add(str(f))
        if f.name == "onboard_stages.py":  # its stage table imports every console's adapters: the table's own import covers them
            continue
        names, d, err, own = imports(f)
        dyn += d
        if err:
            kit.setdefault(f.stem, {"module": f.stem, "why": "does not parse (" + err[:80] + ")", "file": rel(f), "line": 0, "from_file": rel(f)})
            continue
        for name, frm, level, opt, line in names:
            if level:  # a relative import: the sibling file, or the package's own
                base = f.parent.parents[level - 2] if level > 1 else f.parent
                tgt = base.joinpath(*name.split(".")) if name else base
                found = [p for p in (tgt.with_suffix(".py"), tgt / "__init__.py") if p.is_file()] + [tgt / (n + ".py") for n in frm if (tgt / (n + ".py")).is_file()]
                todo += found
                if not found and not opt and not any((base / (n + ".py")).is_file() for n in frm):
                    kit.setdefault(name or ".", {"module": name or ".", "why": "not found", "file": rel(f), "line": line, "from_file": rel(f)})
                continue
            kind, files = resolve(name)
            if kind == "kit":
                todo += files + sub_files(name, frm)
            elif kind == "missing" and not opt and not (own and _on_disk(name.split(".")[0])):
                hit = {"module": name.split(".")[0], "file": rel(f), "line": line, "from_file": rel(f)}
                (kit if hit["module"] in head_files() else pkg).setdefault(hit["module"], dict(hit, why="not found"))
    return kit, pkg, dyn


def check(console, S, seen_all):
    """The result of one console: {"console", "ok", "kit", "packages", "tools", "dynamic"}; steps named by the stage names."""
    kit, pkg, tools, dyn = {}, {}, {}, 0
    resolve.cache_clear()  # the path differs per console
    ns = types.SimpleNamespace(tool=S.TOOL)
    heads = head_files()  # one git call
    for name in S.ordered(S.NAMES[:-1], console):
        ad = S.BY_NAME[name].adapters.get(console)
        if ad is None or ad.kind != "built":
            continue
        roots = [sys.modules[type(ad).__module__].__file__]
        for r in ad.tools:
            try:
                S.need_tools(ns, [r])
                if r.endswith(".py"):
                    roots.append(S.TOOL / r)
            except S.StageError:
                tools.setdefault(r, {"path": r, "steps": [], "fix": FIX_KIT})["steps"].append(name)
        k, p, d = walk(roots, seen_all)
        dyn += d
        for src, dst in ((k, kit), (p, pkg)):
            for key, hit in src.items():
                dst.setdefault(key, dict(hit, steps=[]))["steps"].append(name)
    for hit in kit.values():
        path = heads.get(hit["module"])
        hit.update(tracked=path, on_disk=bool(path and (TOOL / path).is_file()), fix=FIX_KIT)
    for hit in pkg.values():
        hit.update(package=PIP.get(hit["module"], hit["module"]), in_requirements=hit["module"].lower() in _requirements(), fix=FIX_PKG)
    ok = not (kit or pkg or tools)
    return {"console": console, "ok": ok, "kit": list(kit.values()), "packages": list(pkg.values()), "tools": list(tools.values()), "dynamic": dyn}


def _requirements():
    try:
        lines = (TOOL / "requirements.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.split("#")[0].strip().lower() for ln in lines if ln.split("#")[0].strip()} | {"pil"}


def steps(h):
    s = h["steps"]
    return ", ".join(s[:12]) + (f" and {len(s) - 12} more" if len(s) > 12 else "")


def plain(r):
    out = []
    for h in r["kit"]:
        out.append(f"{r['console']}: kit module {h['module']} is {h['why']} (needed by step {steps(h)}; imported in {h['file']} line {h['line']}): {h['fix']}")
    for h in r["packages"]:
        out.append(f"{r['console']}: Python package {h['package']} is not installed (needed by step {steps(h)}; imported in {h['file']} line {h['line']}): {h['fix']}")
    for h in r["tools"]:
        out.append(f"{r['console']}: kit script {h['path']} is missing (needed by step {steps(h)}): {h['fix']}")
    return out


def run(consoles):
    """{console: result} for the named consoles (all when none), on the central path."""
    import onboard_stages as S
    out, seen = {}, set()
    for c in consoles or list(S.CONSOLES):
        c = ALIASES.get(c, c)
        if c not in S.CONSOLES:
            raise SystemExit(f"selfcheck: {c}: not a console ({', '.join(S.CONSOLES)})")
        onboard_paths.install(S.TOOL, S.CONSOLES[c][0])
        out[c] = check(c, S, seen)
    return out


def main(argv):
    t0 = time.time()
    cons = []
    for i, a in enumerate(argv):
        if a == "--console" and i + 1 < len(argv):
            cons = [] if argv[i + 1] == "all" else [argv[i + 1].lower()]
    try:
        res = run(cons)
    except ImportError as e:  # the stage table itself does not import: every step is affected
        name = getattr(e, "name", None) or str(e)
        res = {c: {"console": c, "ok": False, "packages": [], "tools": [], "dynamic": 0, "kit": [{
            "module": name, "why": "not found or broken (the stage table does not import: " + str(e)[:80] + ")", "file": "tools/AutoOnboard/onboard_stages.py",
            "line": 0, "steps": ["every step"], "tracked": head_files().get(name), "on_disk": False, "fix": FIX_KIT}]} for c in (cons or ["all"])}
    lines = [ln for r in res.values() for ln in plain(r)]
    print("\n".join(lines) if lines else f"selfcheck: every import of every step resolves ({', '.join(res)})")
    print("SELFCHECK " + json.dumps({"ok": all(r["ok"] for r in res.values()), "seconds": round(time.time() - t0, 2), "consoles": res}))
    return 0 if all(r["ok"] for r in res.values()) else 1
