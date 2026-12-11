"""Original Xbox port kit: translate the whole XBE, make the tables, build xbp_run.exe on the port base, and run it
bounded from the XBE's entry point.

usage: py -3.12 gen_xbox_x86.py translate --ws WORKSPACE --out DIR [--jobs N]  (every catalogue function, xbx86)
       py -3.12 gen_xbox_x86.py port      --ws WORKSPACE --out DIR --game-dir PORT_DIR  (roles, gen/tables.c)
       py -3.12 gen_xbox_x86.py build     --ws WORKSPACE --out DIR --game-dir PORT_DIR  (compile what changed, link)
       py -3.12 gen_xbox_x86.py run       --ws WORKSPACE --out DIR --game-dir PORT_DIR --iso DISC [--seconds S]
       py -3.12 gen_xbox_x86.py bringup   (all four, the same options)

WORKSPACE is the title's xbx86 workspace (tools/catalog_inputs.py: image.bin, image.json, catalog_inputs.json).
PORT_DIR is the game's port folder (outside DecompPipeline): game.json {"id", "name"} and lib/xdk_functions.tsv
(tools/libmatch.py --out PORT_DIR/lib): the XDK names that say which functions are the cut libraries (xbp_bound.py).
Output (DIR): ws/ (the port's workspace: xbp_overlay.py), tx/ (C per function, translate.json), gen/tables.c, obj/, xbp_run.exe, run.log (+ .stop, .touched),
port.json. Translated code is the judge's form unchanged (one function form, registers in XbCpu, the stack in guest
memory), so there is no port-form rewrite: the kit's runtime defines what the judge's runner mocked.

Nearest existing: targets/gamecube_ppc/port/tools/gen_gc.py - the same four steps for a DOL; its port form rewrites
PowerPC stack literals and its roles are found by instruction shape, neither of which an XBE needs.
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
XB = KIT.parent
REPO = XB.parent.parent
sys.path[:0] = [str(HERE), str(REPO), str(XB / "translator")]


def _own_project():
    """core.paths wants a project folder; the kit's build state lives in OUT/project, never in the workspace."""
    a = sys.argv
    if "DECOMP_PROJECT" in os.environ or "--out" not in a or "--ws" not in a:
        return
    out = pathlib.Path(a[a.index("--out") + 1]) / "project"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(pathlib.Path(a[a.index("--ws") + 1]) / "project.json", out / "project.json")
    os.environ["DECOMP_PROJECT"] = str(out)


_own_project()
os.environ["XBX86_PORT"] = "1"  # the translator's port mode: the console's own instructions and x87 transcendentals
import xbp_bound  # noqa: E402
from xbp_bound_ltcg import texture_state_slot  # noqa: E402
import xbp_overlay  # noqa: E402
import xbp_tx  # noqa: E402

BASE = REPO / "port" / "base"
RUNTIME = KIT / "runtime"
SHARED = XB / "runtime"
KIT_RUNTIME = ["xbp_mem.c", "xbp_call.c", "xbp_xbe.c", "xbp_disc.c", "xbp_disc_io.c", "xbp_kernel.c", "xbp_kernel_mem.c", "xbp_kernel_sync.c",
               "xbp_kernel_io.c", "xbp_kernel_hdd.c", "xbp_kernel_apc.c", "xbp_kernel_xc.c", "xbp_thread.c", "xbp_hle.c", "xbp_libc.c", "xbp_libc_fmt.c", "xbp_main.c", "console_xbox.c",
               "xbp_cpu.c", "xbp_d3d.c", "xbp_d3d_push.c", "xbp_d3d_push_vtx.c", "xbp_d3d_res.c", "xbp_d3d_state.c", "xbp_d3d_draw.c", "xbp_d3d_gpu.c",
    "xbp_d3d_tex.c", "xbp_d3d_shot.c", "xbp_d3d_vsh.c", "xbp_d3d_query.c", "xbp_d3d_block.c",
    "xbp_d3d_fcap.c", "xbp_d3d_pack.c", "xbp_sj.c", "xbp_dsound.c", "xbp_dsound_mix.c"]
SHARED_RUNTIME = [SHARED / n for n in ("xb_kernel_stubs.c", "xb_x87.c", "xb_x87_conv.c", "xb_x87_num.c", "xb_x87_trans.c")]
BASE_LIBS = ["user32.lib", "gdi32.lib", "winmm.lib", "kernel32.lib", "shell32.lib", "advapi32.lib", "ole32.lib", "d3d11.lib",
             "dxgi.lib", "dxguid.lib", "comctl32.lib", "bcrypt.lib", "dbghelp.lib", "ws2_32.lib", "d3dcompiler.lib"]
COMMON_FLAGS = ["/utf-8", "/DNOMINMAX", "/DWIN32_LEAN_AND_MEAN", "/DXBP_PORT"]
CXX_FLAGS = ["/std:c++20", "/EHsc", "/permissive-"]


def cstr(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"')[:160] + '"'


def write_response(path, args):
    path.write_text("\n".join(subprocess.list2cmdline([str(arg)]) for arg in args), encoding="utf-8")


class Kit:
    def __init__(self, a):
        self.wsdir, self.out = pathlib.Path(a.ws).resolve(), pathlib.Path(a.out).resolve()
        self.game = pathlib.Path(a.game_dir).resolve() if getattr(a, "game_dir", None) else None
        self.signatures = a.xdk_signatures
        self.tx, self.gen, self.obj = self.out / "tx", self.out / "gen", self.out / "obj"
        for d in (self.tx, self.gen, self.obj):
            d.mkdir(parents=True, exist_ok=True)
        self.wsdir, self.salt = xbp_overlay.overlay(self.wsdir, self.out / "ws", not getattr(a, "no_patches", False))
        self.info = json.loads((self.wsdir / "image.json").read_text(encoding="utf-8"))
        self.gj = json.loads((self.game / "game.json").read_text(encoding="utf-8")) if self.game else {}

    def translate(self, jobs):
        libc = xbp_bound.libc_ops(self.game / "lib" / "xdk_functions.tsv") if self.game else {}
        os.environ["XBX86_SETJMP"] = ",".join(f"{a:x}" for a, (op, _n) in sorted(libc.items()) if op == xbp_bound.SETJMP)
        xbp_tx.translate_all(self.wsdir, self.tx, jobs, salt=self.salt)

    # ------------------------------------------------------------------------------------------ tables
    def port(self):
        from xbx86 import func, kernel_exports, workspace
        ws = workspace.Workspace(self.wsdir)
        rows = json.loads((self.tx / "translate.json").read_text(encoding="utf-8"))["rows"]
        cut, notes = xbp_bound.roles(self.game / "lib" / "xdk_functions.tsv", lambda a: func.purge(ws, a))
        arg_regs = {}
        layout = (0, 0, 0, 0)
        if self.signatures:
            sdk_cut, arg_regs = xbp_bound.signature_roles(ws, self.signatures, lambda a: func.purge(ws, a))
            cut.update(sdk_cut)
            layout = xbp_bound.ltcg_backbuffer_layout(ws, self.signatures, sdk_cut)
            notes.append(f"{len(sdk_cut)} verified D3D, DirectSound and XInput entries from the XDK signatures report")
        wrap = xbp_bound.wrapper_roles(ws, self.game / "lib" / "xdk_functions.tsv", lambda a: func.purge(ws, a), cut)
        cut.update(wrap)
        passthrough = xbp_bound.resource_passthroughs(ws, lambda a: func.purge(ws, a), cut)
        for a in passthrough:
            cut.pop(a, None)
        ltcg, ltcg_regs = xbp_bound.ltcg_roles(ws, lambda a: func.purge(ws, a), cut)
        cut.update(ltcg)
        arg_regs.update(ltcg_regs)
        sec = xbp_bound.section_roles(self.info["sections"], ws.starts, lambda a: func.purge(ws, a), cut,
                                      self.game / "lib" / "xdk_referenced.tsv", passthrough)
        cut.update(sec)
        notes = xbp_bound.library_notes(self.info["libs"]) + notes + [f"{len(sec)} unnamed D3D and DSOUND section functions cut",
                                                                     f"{len(wrap)} ambiguous library wrappers named by the method they call"]
        self.stream_vt = xbp_bound.ctor_vtables(ws, self.game / "lib" / "xdk_functions.tsv", "??0CDirectSoundStream@DirectSound@@")
        notes.append(f"DirectSound stream vtables: {[f'+{d} {v:08x}' for d, v in self.stream_vt] or 'not found'}")
        stubs, names = xbp_bound.kernel_stubs(ws), kernel_exports.EXPORTS
        libc = xbp_bound.libc_ops(self.game / "lib" / "xdk_functions.tsv")
        ents, refused = [], {}
        for a in ws.starts:
            r = rows.get(f"{a:08x}", {"status": "no row", "why": ""})
            ok = r["status"] == "ok"
            if a in stubs and not ok:
                o = stubs[a]
                ents.append((a, False, xbp_bound.ROLE_IDS["kernel_jmp"], o, "jmp " + names.get(o, ("?",))[0]))
            elif a in libc and (not ok or libc[a][0] == xbp_bound.LONGJMP):
                ents.append((a, False, xbp_bound.ROLE_IDS["libc"], *libc[a]))
            elif a in cut:
                role, purge, name = cut[a]
                ents.append((a, ok, xbp_bound.ROLE_IDS[role], purge, name))
            elif ok:
                ents.append((a, True, 0, 0, None))
            else:
                refused[f"{a:08x}"] = r.get("why") or r["status"]
                ents.append((a, False, xbp_bound.ROLE_IDS["refused"], 0, refused[f"{a:08x}"]))
        out = ['#include "xbp.h"', ""] + [f"void xb_fn_{a:08x}(XbCpu *c);" for a, ok, *_ in ents if ok]
        out += ["", "const XbpFn xbp_fn_table[] = {"]
        out += [f"    {{0x{a:08x}u, 0x{arg_regs.get(a, 0):08x}u, {'xb_fn_%08x' % a if ok else '0'}, "
                f"{role}u, {purge}u, {cstr(name) if name else '0'}}},"
                for a, ok, role, purge, name in ents]
        out += ["};", f"const u32 xbp_fn_count = {len(ents)}u;", ""]
        ex = kernel_exports.EXPORTS
        out += [f"void xb_k_{n}(XbCpu *c);" for o, (n, kind, _) in sorted(ex.items()) if kind == "code"]
        out += ["void (*const xbp_kernel_fns[XBP_KORD_MAX])(XbCpu *c) = {"]
        out += [f"    [{o}] = xb_k_{n}," for o, (n, kind, _) in sorted(ex.items()) if kind == "code"] + ["};"]
        out += ["const char *const xbp_kernel_names[XBP_KORD_MAX] = {"]
        out += [f"    [{o}] = {cstr(n)}," for o, (n, _, _) in sorted(ex.items())] + ["};"]
        data = [o for o, (_, kind, _) in sorted(ex.items()) if kind == "data"]
        out += [f"const u16 xbp_kdata[] = {{{', '.join(map(str, data))}}};", f"const u32 xbp_kdata_n = {len(data)}u;", ""]
        ts = int.from_bytes((self.game / "xbe" / "default.xbe").read_bytes()[0x114:0x118], "little") if (
            self.game / "xbe" / "default.xbe").exists() else self.gj.get("timestamp", 0)
        out += [f"const char xbp_game_id[] = {cstr(self.gj.get('id', self.info['title_id']))};",
                f"const char xbp_game_name[] = {cstr(self.gj.get('name', self.info['title']))};",
                f"const u32 xbp_d3d_index_data_slot = 0x{xbp_bound.index_data_slot(ws, cut):08x}u;",
                f"const u32 xbp_d3d_tss_slot = 0x{texture_state_slot(ws, cut):08x}u;",
                "const u32 xbp_d3d_device_layout[4] = {" + ", ".join(f"0x{v:08x}u" for v in layout) + "};",
                f"const u32 xbp_d3d_vblank_offset = 0x{xbp_bound.vblank_event_offset(ws, layout):08x}u;",
                f"const u32 xbp_entry = 0x{self.info['entry']:08x}u, xbp_xbe_timestamp = 0x{ts:08x}u;",
                f"const u32 xbp_libc_flsbuf = 0x{xbp_bound.named(self.game / 'lib' / 'xdk_functions.tsv', '_flsbuf'):08x}u;",
                f"const u32 xbp_libc_flswbuf = 0x{xbp_bound.named(self.game / 'lib' / 'xdk_functions.tsv', '_flswbuf'):08x}u;",
                "const u32 xbp_dsound_stream_vt[] = {" + "".join(f"{d}u, 0x{v:08x}u, " for d, v in self.stream_vt) + "0xFFFFFFFFu};",
                f"const u32 xbp_image_base = 0x{self.info['base']:08x}u, xbp_image_size = 0x{self.info['image_size']:08x}u;", ""]
        text = "\n".join(out)
        p = self.gen / "tables.c"
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8")
        by_role = {}
        for _, _, role, _, _ in ents:
            by_role[role] = by_role.get(role, 0) + 1
        info = {"functions": len(ents), "translated": sum(1 for e in ents if e[1]), "cut": len(cut), "refused": refused,
                "roles": {k: by_role.get(v, 0) for k, v in xbp_bound.ROLE_IDS.items()}, "notes": notes,
                "entry": f"{self.info['entry']:08x}"}
        (self.out / "port.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        print(f"tables: {len(ents)} functions, {info['translated']} translated, {len(cut)} cut at the library boundary "
              f"({', '.join(f'{k} {v}' for k, v in info['roles'].items() if v)}), {len(refused)} refused; entry {info['entry']}")
        for n in notes:
            print("  " + n)

    # ------------------------------------------------------------------------------------------ build
    def build(self):
        from core import check as core_check, paths
        sys.path.insert(0, str(REPO / "port" / "tools"))
        import build_saturn
        import scene_map
        env = core_check.msvc_env(paths.config())
        cl = shutil.which("cl.exe", path=next((v for k, v in env.items() if k.upper() == "PATH"), ""))
        if not cl:
            sys.exit("cl.exe not found in the Visual Studio environment")
        exe = self.out / "xbp_run.exe"
        sdl = build_saturn.sdl3(exe, "x64-windows")
        base = sorted(BASE.glob("*.c")) + sorted(BASE.glob("*.cpp")) + sorted(BASE.glob("third_party/*.cpp"))
        text, sm = scene_map.scene_map_c({"dir": self.game}, "", "", header=""), self.gen / "scene_map.c"
        if not sm.exists() or sm.read_text(encoding="utf-8") != text:
            sm.write_text(text, encoding="utf-8")
        rows = json.loads((self.tx / "translate.json").read_text(encoding="utf-8"))["rows"]
        tx_c = sorted(self.tx / "c" / f"{a}.c" for a, r in rows.items() if r["status"] == "ok")
        gen_c, kit_c = sorted(self.gen.glob("*.c")), [RUNTIME / n for n in KIT_RUNTIME] + SHARED_RUNTIME
        incs = [RUNTIME, SHARED, BASE, sdl / "include"]
        flags = ["/nologo", "/c", "/O1", "/fp:strict", "/MP", *COMMON_FLAGS, *(f"/I{i}" for i in incs), f"/Fo{self.obj}\\"]
        newest_rhs = max(p.stat().st_mtime for p in RUNTIME.glob("*.h"))
        newest_shs = max(p.stat().st_mtime for p in SHARED.glob("*.h"))
        kit_flags_changed = pathlib.Path(__file__).stat().st_mtime
        newest_bh = max(p.stat().st_mtime for p in BASE.glob("*.h*"))
        stale = []
        for s in kit_c + base + gen_c + tx_c:
            o = self.obj / (s.stem + ".obj")
            stat = o.stat() if o.exists() else None
            ot = stat.st_mtime if stat and stat.st_size else 0
            if ot < max(s.stat().st_mtime, newest_shs, newest_rhs if s in gen_c or s in kit_c else 0,
                        newest_bh if s in base or s in kit_c else 0,
                        kit_flags_changed if s in kit_c else 0):
                stale.append(s)
        t0, warns = time.time(), []
        (self.out / "build.log").write_text("", encoding="utf-8")
        kit_stale = [s for s in stale if s in kit_c]
        other_stale = [s for s in stale if s not in kit_c]
        batches = [(kit_stale, ["/W4", "/WX"])] if kit_stale else []
        batches += [(other_stale[at:at + 1500], ["/W3", *CXX_FLAGS]) for at in range(0, len(other_stale), 1500)]
        compiled = 0
        for sources, options in batches:
            rsp = self.out / "cl.rsp"
            write_response(rsp, [*flags, *options, *sources])
            rc, log, reason = paths.run_bounded([cl, f"@{rsp}"], 3000, cwd=self.out, env=env)
            warns += [ln for ln in log.splitlines() if re.search(r"warning C\d+", ln)]
            with (self.out / "build.log").open("a", encoding="utf-8") as f:
                f.write(log)
            if rc != 0 or reason:
                errs = [ln for ln in log.splitlines() if re.search(r"error C\d+|fatal error", ln)]
                sys.exit("compile failed: " + (reason or "") + "\n" + "\n".join(errs[:25] or log.splitlines()[-20:]))
            compiled += len(sources)
            print(f"  compiled {compiled}/{len(stale)} ({time.time() - t0:.0f} s)", flush=True)
        t1 = time.time()
        objs = [self.obj / (s.stem + ".obj") for s in tx_c + gen_c + kit_c + base]
        rsp = self.out / "link.rsp"
        write_response(rsp, ["/nologo", f"/Fe{exe}", *objs, *BASE_LIBS, sdl / "lib" / "SDL3.lib"])
        rc, log, reason = paths.run_bounded([cl, f"@{rsp}", "/link", f"/MAP:{self.out / 'xbp_run.map'}", "/STACK:268435456"],
                                            1200, cwd=self.out, env=env)
        (self.out / "link.log").write_text(log, encoding="utf-8")
        if rc != 0 or reason:
            sys.exit("link failed: " + (reason or "") + "\n" + "\n".join([ln for ln in log.splitlines() if "error" in ln][:25]))
        shutil.copy2(sdl / "bin" / "SDL3.dll", self.out / "SDL3.dll")
        lw = [ln for ln in log.splitlines() if "warning" in ln]
        print(f"built {exe.name}: {len(stale)} sources compiled in {t1 - t0:.0f} s ({len(warns)} compiler warnings), linked "
              f"{len(objs)} objects ({len(tx_c)} translated functions) in {time.time() - t1:.0f} s ({len(lw)} linker warnings)")
        for w in (warns + lw)[:10]:
            print("  " + w.strip()[:200])

    # ------------------------------------------------------------------------------------------ run
    def run(self, iso, seconds):
        from core import paths
        log = self.out / "run.log"
        for p in (log, pathlib.Path(str(log) + ".stop")):
            p.unlink(missing_ok=True)
        t0 = time.time()
        rc, out, reason = paths.run_bounded([str(self.out / "xbp_run.exe"), "--headless", "--size", "640x480", "--iso", str(iso),
                                             "--log", str(log), "--seconds", str(seconds)], seconds + 60, cwd=self.out)
        txt = log.read_text(encoding="utf-8", errors="replace") if log.exists() else out
        keep = [ln for ln in txt.splitlines() if ln.startswith(("STOP", "EXIT", "touched", "kernel", "library", "call stack",
                                                                   "last calls", "registers", "start", "xbe", "tls", "thread",
                                                                   "file", "files", "  not found", "link", "memory", "hw ",
                                                                   "DbgPrint", "indirect", "threads"))]
        print(f"run: exit {rc} {reason or ''} after {time.time() - t0:.0f} s")
        print("\n".join(keep[:80]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["translate", "port", "build", "run", "bringup"])
    ap.add_argument("--ws", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--game-dir")
    ap.add_argument("--xdk-signatures", help="same-XBE XDK signatures CSV for D3D library calls, including LTCG")
    ap.add_argument("--iso")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--seconds", type=int, default=15)
    ap.add_argument("--no-patches", action="store_true", help="translate the workspace as it is (xbp_overlay.py's patches off)")
    a = ap.parse_args()
    k = Kit(a)
    if a.cmd in ("translate", "bringup"):
        k.translate(a.jobs)
    if a.cmd in ("port", "bringup"):
        k.port()
    if a.cmd in ("build", "bringup"):
        k.build()
    if a.cmd in ("run", "bringup"):
        k.run(a.iso, a.seconds)


if __name__ == "__main__":
    main()
