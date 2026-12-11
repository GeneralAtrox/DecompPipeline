"""GameCube port kit: translate the whole executable, make each function's port form, build gc_run.exe on the port base,
and run it bounded from the disc's boot (the DOL's entry point, __start, to main).

usage: py -3.12 gen_gc.py translate --ws WORKSPACE --out DIR [--jobs N]   (every catalogue function, judge form; no build)
       py -3.12 gen_gc.py port      --ws WORKSPACE --out DIR --game-dir PORT_DIR   (port form, roles, tables.c)
       py -3.12 gen_gc.py build     --ws WORKSPACE --out DIR --game-dir PORT_DIR   (compile what changed, link DIR/gc_run.exe)
       py -3.12 gen_gc.py run       --ws WORKSPACE --out DIR --game-dir PORT_DIR --iso DISC [--seconds S] [--shot-frames N,N]
       py -3.12 gen_gc.py bringup   (all four, the same options)

PORT_DIR is the game's port folder (outside DecompPipeline): game.json {"id", "name", "libraries": {"musyx": [lo, hi]},
"musyx": "cut" | "run"} - what the kit knows of one game by address. Output (DIR): tx/ (the translator's C and its rows),
gen/fn_ADDR.c (port form + thunk gx_ADDR), gen/tables.c, obj/, gc_run.exe, run.log (+ .stop, .touched), port.json.
Roles: a function whose body is one of the SDK's time-base shapes (gc_port_form.time_role) and every entry into the cut
MusyX range from outside it (the snd*/syn* boundary) is answered by the host (runtime/gc_os.c, gc_snd.c), not translated.

Nearest existing: targets/xbox360_ppc/port/tools/gen_xbox.py - the Xbox 360 kit's demand loop, which reads an XEX image,
the Xenon translator's port form and Direct3D library boundaries; this one drives the GameCube translator (whose judge
form needs gc_port_form's rewrite) over a DOL and reuses translator/tools/compile_all.py's bounded worker pool.
"""
import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
KIT = HERE.parent
GC = KIT.parent
REPO = GC.parent.parent
sys.path[:0] = [str(HERE), str(REPO), str(GC / "translator"), str(GC / "translator" / "tools")]


def _own_project():
    """core.paths wants a project folder; the kit's build state lives in OUT/project, never in the judged workspace."""
    a = sys.argv
    if "DECOMP_PROJECT" in os.environ or "--out" not in a or "--ws" not in a:
        return
    out = pathlib.Path(a[a.index("--out") + 1]) / "project"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(pathlib.Path(a[a.index("--ws") + 1]) / "project.json", out / "project.json")
    os.environ["DECOMP_PROJECT"] = str(out)


_own_project()
import gc_port_form as pf  # noqa: E402

BASE = REPO / "port" / "base"
RUNTIME = KIT / "runtime"
KIT_RUNTIME = ["gc_mem.c", "gc_call.c", "gc_rel.c", "gc_irq.c", "gc_thread.c", "gc_hw.c", "gc_vi.c", "gc_dvd.c", "gc_exi.c", "gc_si.c", "gc_dsp.c", "gc_dsp_zelda.c", "gc_ai.c",
               "gc_musyx_dsp.c", "gc_os.c",
               "gc_gx_fifo.c", "gc_gx_state.c", "gc_gx_vtx.c", "gc_gx_xf.c", "gc_gx_tex.c", "gc_gx_texcache.c", "gc_gx_tev.c",
               "gc_gx_d3d.c", "gc_gx_efb.c", "gc_gx_fcap.c", "gc_gx_pack.c", "gc_gx_logic.c", "gc_gx_shot.c", "gc_gx_trace.c", "gc_snd.c", "gc_main.c", "console_gc.c"]
SHARED_RUNTIME = [GC / "runtime" / "tc_ppc.c"]
BASE_LIBS = ["user32.lib", "gdi32.lib", "winmm.lib", "kernel32.lib", "shell32.lib", "advapi32.lib", "ole32.lib", "d3d11.lib",
             "dxgi.lib", "dxguid.lib", "comctl32.lib", "bcrypt.lib", "dbghelp.lib", "ws2_32.lib", "d3dcompiler.lib"]
CXX_FLAGS = ["/std:c++20", "/EHsc", "/permissive-", "/utf-8", "/DNOMINMAX", "/DWIN32_LEAN_AND_MEAN"]
ROLE_IDS = {"tb64": 1, "tb32": 2, "tb_spin": 3, "musyx": 4, **{h: 5 for h in pf.U64_HELPERS}, "irq_off": 6, "irq_on": 7,
            "irq_restore": 8, "ctx_save": 9, "ctx_load": 10, "mtdec": 11, "mfdec": 12}


class Kit:
    def __init__(self, a):
        self.wsdir, self.out = pathlib.Path(a.ws).resolve(), pathlib.Path(a.out).resolve()
        self.game = pathlib.Path(a.game_dir).resolve() if getattr(a, "game_dir", None) else None
        self.tx, self.gen, self.obj = self.out / "tx", self.out / "gen", self.out / "obj"
        for d in (self.tx, self.gen, self.obj):
            d.mkdir(parents=True, exist_ok=True)
        from ppctranslate import workspace
        self.wsdir = self.overlay(self.wsdir)
        # Harness signatures can hide live registers at an indirect call. Native calls use the executable's ABI.
        self.ws = workspace.Workspace(self.wsdir, generic_signatures=True)
        self.gj = json.loads((self.game / "game.json").read_text(encoding="utf-8")) if self.game else {}
        manifest = self.wsdir / "disc" / "link.json"
        self.rels = json.loads(manifest.read_text(encoding="utf-8"))["modules"] if manifest.is_file() else []

    def overlay(self, src):
        """OUT/ws: the judged workspace's files (it is never written) with state/function_bodies.txt given the jump-table
        cases outside every body (as more of the switching function's body) and the bodies of functions named only by
        pointer (gc_callbacks.py). state/pointer_bodies.txt holds what was added, under its version line."""
        from ppctranslate import workspace
        import gc_callbacks
        dst, mark_v = self.out / "ws", "# gc_callbacks v7: follow the switch dispatch past its bounds check\n"
        mark = dst / "state" / "pointer_bodies.txt"
        stale = not mark.exists() or not mark.read_text(encoding="utf-8").startswith(mark_v)
        for rel in ("project.json", "disc", "oracle", "state/function_bodies.txt", "state/catalog.json", "state/code_ranges.txt",
                    "state/target_facts", "harness"):
            s, d = src / rel, dst / rel
            if s.is_dir() and not d.exists():
                shutil.copytree(s, d)
            elif s.is_file() and (not d.exists() or d.stat().st_mtime < s.stat().st_mtime or
                                  (stale and rel == "state/function_bodies.txt")):
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(s, d)
        if stale:
            ws = workspace.Workspace(dst)
            cases = gc_callbacks.switch_bodies(ws.dol, ws.bodies)
            known = {a: ws.bodies.get(a, []) + cases.get(a, []) for a in set(ws.bodies) | set(cases)}
            extra = gc_callbacks.pointer_bodies(ws.dol, known)
            lines = [f"{a:08x} {lo:08x} {hi:08x}" for d in (cases, extra) for a, rs in sorted(d.items()) for lo, hi in rs]
            text = "".join(ln + "\n" for ln in lines)
            mark.write_text(mark_v + text, encoding="utf-8")
            with (dst / "state" / "function_bodies.txt").open("a", encoding="utf-8") as f:
                f.write("\n" + text)
            print(f"overlay workspace: {sum(map(len, cases.values()))} runs of switch cases given to {len(cases)} functions, "
                  f"{len(extra)} functions named only by pointer added", flush=True)
        return dst

    # ------------------------------------------------------------------------------------------ translate
    def translate(self, jobs):
        import compile_all
        from ppctranslate import returns
        returns.analyse(self.ws, self.tx / "cache", log=print)
        kinds = returns.kinds_path(self.ws, self.tx / "cache").stem  # the translator's code, the bodies and DP's meta
        old = self.tx / "translate.json"
        have = json.loads(old.read_text(encoding="utf-8")) if old.exists() else {}
        body = {f"{a:08x}": " ".join(f"{lo:08x}-{hi:08x}" for lo, hi in rs) for a, rs in self.ws.bodies.items()}
        have = {a: r for a, r in have.items() if r.get("body", body.get(a)) == body.get(a) and r.get("kinds") == kinds and
                (r.get("body") or len(self.ws.bodies.get(int(a, 16), [])) < 2)}  # a body or translator change: again
        addrs = [f"{a:08x}" for a in sorted(self.ws.bodies) if f"{a:08x}" not in have]  # what is new since the last translate
        t0 = time.time()
        rows = {**have, **(compile_all.translate_all(self.wsdir, addrs, self.tx, jobs, 900, generic_signatures=True)
                           if addrs else {})}
        for a, r in rows.items():
            r["body"], r["kinds"] = body.get(a, ""), kinds
        (self.tx / "translate.json").write_text(json.dumps(rows, indent=0), encoding="utf-8")
        st = {}
        for r in rows.values():
            st[r["status"]] = st.get(r["status"], 0) + 1
        print(f"translated {len(rows)} functions in {time.time() - t0:.0f} s: {st}", flush=True)

    # ------------------------------------------------------------------------------------------ port form
    def port(self):
        rows = json.loads((self.tx / "translate.json").read_text(encoding="utf-8"))
        dol, ent = self.ws.dol, self.ws.dol.entry
        lib = {k: (int(v[0], 16), int(v[1], 16)) for k, v in self.gj.get("libraries", {}).items()}
        cut = self.gj.get("musyx", "cut") == "cut" and "musyx" in lib
        roles, fns, refused, srcs = {}, [], {}, {}
        for a in sorted(self.ws.bodies):
            r = rows.get(f"{a:08x}")
            role = (pf.time_role(dol, self.ws.bodies[a]) or pf.helper_role(dol, self.ws.bodies[a]) or
                    pf.os_role(dol, self.ws.bodies[a]))
            if role:
                roles[a] = (role, pf.spin_ticks(dol, self.ws.bodies[a]) if role == "tb_spin" else
                            pf.U64_HELPERS.index(role) if role in pf.U64_HELPERS else 0)
                if role not in pf.WRAPPED:
                    continue
            if not r or r["status"] not in ("ok", "lint"):
                refused[f"{a:08x}"] = (r or {}).get("why") or (r or {}).get("status", "no row")
                continue
            srcs[a] = (self.tx / "c" / f"{a:08x}.c").read_text(encoding="utf-8")
        if cut:
            lo, hi = lib["musyx"]
            for a, s in srcs.items():
                if not lo <= a < hi:
                    for t in pf.call_targets(s):
                        if lo <= t < hi and t not in roles:
                            roles[t] = ("musyx", 0)
        rel_sections = [(int(s["addr"], 16), int(s["addr"], 16) + s["size"]) for m in self.rels for s in m["sections"]]
        for a, s in srcs.items():
            sections = rel_sections if any(lo <= a < hi for lo, hi in rel_sections) else ()
            text, why = pf.port_form(s, a, pf.frame_size(dol, self.ws.bodies[a]), sections,
                                     pf.stack_align(dol, self.ws.bodies[a]))
            if why:
                refused[f"{a:08x}"] = f"port form: {why}"
                continue
            fns.append(a)
            dst = self.gen / f"fn_{a:08x}.c"
            if not dst.exists() or dst.read_text(encoding="utf-8") != text:
                dst.write_text(text, encoding="utf-8")
        have = {f"fn_{a:08x}.c" for a in fns}
        for p in self.gen.glob("fn_*.c"):
            if p.name not in have:
                p.unlink()
        sp = pf.stack_top(dol, ent) or 0
        self.write_tables(fns, roles, ent, sp, lib)
        info = {"functions": len(self.ws.bodies), "port_form": len(fns), "roles": {f"{a:08x}": r for a, (r, _) in roles.items()},
                "refused": refused, "entry": f"{ent:08x}", "stack_top": f"{sp:08x}", "musyx": "cut" if cut else "run"}
        (self.out / "port.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        print(f"port form: {len(fns)} functions, {len(roles)} host roles, {len(refused)} refused; entry {ent:08x}, "
              f"stack top {sp:08x}, MusyX {info['musyx']}", flush=True)
        for k, v in list(refused.items())[:12]:
            print(f"  refused {k}: {v[:120]}")

    def write_tables(self, fns, roles, entry, sp, lib):
        out = ['#include "gc_port.h"', ""]
        out += [f"void gx_{a:08x}(const TcArgs *a, GcRet *o);" for a in fns]
        out += ["", "const GcFn gc_fn_table[] = {"]
        have = set(fns)
        out += [f"    {{0x{a:08x}u, gx_{a:08x}, {ROLE_IDS[roles[a][0]] if a in roles else 0}, {roles[a][1] if a in roles else 0}u}},"
                for a in fns]
        rest = [(a, r, n) for a, (r, n) in sorted(roles.items()) if a not in have]
        out += [f"    {{0x{a:08x}u, 0, {ROLE_IDS[r]}, {n}u}}," for a, r, n in rest] or ["    {0, 0, 0, 0}"]
        out += ["};", f"const unsigned gc_fn_count = {len(fns) + len(rest)};", ""]
        rels = [f'    {{{m["module_id"]}u, {s["index"]}u, 0x{s["addr"]}u, {s["size"]}u, {int(s["exec"])}u}},'
                for m in self.rels for s in m["sections"]]
        out += ["const GcRelSection gc_rel_sections[] = {", *(rels or ["    {0, 0, 0, 0, 0}"]), "};",
                f"const unsigned gc_rel_section_count = {len(rels)};", ""]
        mlo, mhi = lib.get("musyx", (0, 0))
        out += [f'const char gc_game_id[] = "{self.gj.get("id", "")}";', f'const char gc_game_name[] = "{self.gj.get("name", "GameCube")}";',
                f"const u32 gc_entry = 0x{entry:08x}u;", f"const u32 gc_stack_top = 0x{sp:08x}u;",
                f"const u32 gc_musyx_lo = 0x{mlo:08x}u, gc_musyx_hi = 0x{mhi:08x}u;",
                f'const int gc_dsp_ax = {int(self.gj.get("dsp") == "ax")};',
                f'const int gc_dsp_zelda = {int(self.gj.get("dsp") == "zelda")};', ""]
        text = "\n".join(out)
        p = self.gen / "tables.c"
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------------------------------ build
    def build(self):
        from core import check as core_check, paths
        sys.path.insert(0, str(REPO / "port" / "tools"))
        import build_saturn
        cfg = paths.config()
        env = core_check.msvc_env(cfg)
        cl = shutil.which("cl.exe", path=next((v for k, v in env.items() if k.upper() == "PATH"), ""))
        if not cl:
            sys.exit("cl.exe not found in the Visual Studio environment")
        exe = self.out / "gc_run.exe"
        sdl = build_saturn.sdl3(exe, "x64-windows")
        base = sorted(BASE.glob("*.c")) + sorted(BASE.glob("*.cpp")) + sorted(BASE.glob("third_party/*.cpp"))
        import scene_map  # the base's scene-dump tables, from the game folder's scene_dump.json (empty without one)
        text, sm = scene_map.scene_map_c({"dir": self.game}, "", "", header=""), self.gen / "scene_map.c"
        if not sm.exists() or sm.read_text(encoding="utf-8") != text:  # rewritten only when changed
            sm.write_text(text, encoding="utf-8")
        gen_c = sorted(self.gen.glob("*.c"))
        kit_sources = [RUNTIME / n for n in KIT_RUNTIME]
        kit_c = kit_sources + SHARED_RUNTIME
        incs = [RUNTIME, GC / "runtime", BASE, sdl / "include"]
        flags = ["/nologo", "/c", "/O1", "/fp:strict", "/MP", "/DTC_GC_PORT", *(f"/I{i}" for i in incs),
                 f"/Fo{self.obj}\\"]
        newest_h = max(p.stat().st_mtime for p in list(RUNTIME.glob("*.h")) + [GC / "runtime" / "tc_rt.h"])
        newest_bh = max(p.stat().st_mtime for p in BASE.glob("*.h*"))
        stale = []
        for s in kit_c + base + gen_c:
            o = self.obj / (s.stem + ".obj")
            ot = o.stat().st_mtime if o.exists() else 0
            if ot < max(s.stat().st_mtime, newest_h, newest_bh if s in base or s in kit_c else 0):
                stale.append(s)
        t0, warns = time.time(), 0
        kit_stale = [s for s in stale if s in kit_sources]
        other_stale = [s for s in stale if s not in kit_sources]
        batches = [(["/W4", "/WX", "/DWIN32_LEAN_AND_MEAN"], kit_stale)] if kit_stale else []
        batches.extend((["/W3", *CXX_FLAGS], other_stale[at:at + 1500]) for at in range(0, len(other_stale), 1500))
        compiled = 0
        for extra_flags, sources in batches:
            rsp = self.out / "cl.rsp"
            rsp.write_text(subprocess.list2cmdline(flags + extra_flags + list(map(str, sources))), encoding="utf-8")
            rc, log, reason = paths.run_bounded([cl, f"@{rsp}"], 2400, cwd=self.out, env=env)
            warns += len(re.findall(r"warning C\d+", log))
            (self.out / "build.log").open("a", encoding="utf-8").write(log)
            if rc != 0 or reason:
                errs = [ln for ln in log.splitlines() if re.search(r"error C\d+|fatal error", ln)]
                sys.exit("compile failed: " + (reason or "") + "\n" + "\n".join(errs[:25] or log.splitlines()[-20:]))
            compiled += len(sources)
            print(f"  compiled {compiled}/{len(stale)} ({time.time() - t0:.0f} s)", flush=True)
        t1 = time.time()
        objs = [self.obj / (s.stem + ".obj") for s in gen_c + kit_c + base]
        rsp = self.out / "link.rsp"
        rsp.write_text(subprocess.list2cmdline(["/nologo", f"/Fe{exe}", *map(str, objs), *BASE_LIBS, str(sdl / "lib" / "SDL3.lib")]),
                       encoding="utf-8")
        rc, log, reason = paths.run_bounded([cl, f"@{rsp}", "/link", f"/MAP:{self.out / 'gc_run.map'}", "/STACK:268435456"], 1200,
                                            cwd=self.out, env=env)
        (self.out / "link.log").write_text(log, encoding="utf-8")
        if rc != 0 or reason:
            sys.exit("link failed: " + (reason or "") + "\n" + "\n".join([ln for ln in log.splitlines() if "error" in ln][:25]))
        shutil.copy2(sdl / "bin" / "SDL3.dll", self.out / "SDL3.dll")
        print(f"built {exe.name}: {len(stale)} sources compiled in {t1 - t0:.0f} s ({warns} warnings), linked {len(objs)} objects "
              f"in {time.time() - t1:.0f} s", flush=True)

    # ------------------------------------------------------------------------------------------ run
    def run(self, iso, seconds, shots=None, script=None):
        from core import paths
        log = self.out / "run.log"
        for p in (log, pathlib.Path(str(log) + ".stop")):
            p.unlink(missing_ok=True)
        t0 = time.time()
        rc, out, reason = paths.run_bounded([str(self.out / "gc_run.exe"), "--headless", "--size", "640x480", "--iso", str(iso),
                                             "--log", str(log), "--seconds", str(seconds)] + (["--shot-frames", shots] if shots else []) +
                                            (["--input", script] if script else []),
                                            seconds + 60, cwd=self.out)
        txt = log.read_text(encoding="utf-8", errors="replace") if log.exists() else out
        keep = [ln for ln in txt.splitlines() if ln.startswith(("STOP", "EXIT", "touched", "calls", "hw ", "gx ", "musyx", "dvd",
                                                                   "call stack", "last calls", "start", "boot", "os ",
                                                                   "irq", "thread", "vi:", "gx frame", "shot", "si:"))]
        print(f"run: exit {rc} {reason or ''} after {time.time() - t0:.0f} s")
        print("\n".join(keep[:60] + [ln for ln in keep[60:] if ln.startswith(("shot", "STOP", "EXIT"))]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["translate", "port", "build", "run", "bringup"])
    ap.add_argument("--ws", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--game-dir")
    ap.add_argument("--iso")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--seconds", type=int, default=15)
    ap.add_argument("--shot-frames", help="frames (XFB copies, from 1) to save as OUT/shots/frame_NNNN.png, e.g. 60,120,240")
    ap.add_argument("--input", help="the base's pad script for the run: [Pn.]NAME@FRAME[+N],... (e.g. START@1400+6)")
    a = ap.parse_args()
    k = Kit(a)
    if a.cmd in ("translate", "bringup"):
        k.translate(a.jobs)
    if a.cmd in ("port", "bringup"):
        k.port()
    if a.cmd in ("build", "bringup"):
        k.build()
    if a.cmd in ("run", "bringup"):
        k.run(a.iso, a.seconds, a.shot_frames, a.input)


if __name__ == "__main__":
    main()
