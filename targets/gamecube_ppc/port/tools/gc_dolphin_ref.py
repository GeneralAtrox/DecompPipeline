
"""Run Dolphin's Software Renderer FIFO replay with an isolated headless profile.

Nearest existing: gc_gpu_oracle.py - compares the kit renderer to normalized captures in-process.
"""
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from gc_dff_export import export_dff

NO_GUI = ("DolphinNoGUI.exe", "dolphin-nogui", "soal-dolphin-headless.exe")
GUI = ("Dolphin.exe", "dolphin-emu")


def find_dolphin(configured=None):
    path = None
    if configured:
        path = Path(configured).expanduser().resolve()
        if path.is_file():
            if path.name.lower() in {name.lower() for name in NO_GUI}:
                return path, ""
            sibling = next((path.with_name(name) for name in NO_GUI if path.with_name(name).is_file()), None)
            if sibling:
                return sibling, ""
            return None, f"{path} has no headless DolphinNoGUI sibling"
        if not path.is_dir():
            return None, f"configured Dolphin path does not exist: {path}"
    for name in (*NO_GUI, *GUI):
        candidate = shutil.which(name) if path is None else path / name
        if candidate and Path(candidate).is_file():
            if name in NO_GUI:
                return Path(candidate).resolve(), ""
            return None, f"{candidate} has no headless DolphinNoGUI sibling"
    return None, "DolphinNoGUI was not found via configuration or PATH"


def dolphin_ref(source, out, *, configured=None, timeout=60):
    """Return a status and, on success, the last dumped XFB image."""
    exe, reason = find_dolphin(configured)
    if exe is None:
        return {"status": "unavailable", "reason": reason}
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Dolphin timeout must be finite and positive")
    source, out = Path(source).resolve(), Path(out).resolve()
    if source.is_dir() and out.is_relative_to(source):
        raise ValueError("Dolphin output must be outside its input pack")
    if source.is_file() and source.suffix.lower() != ".dff":
        raise ValueError("expected a GameCube GpuPack or a .dff file")
    out.mkdir(parents=True, exist_ok=True)
    notes = set()
    result = {"backend": "Software Renderer", "executable": str(exe)}
    with tempfile.TemporaryDirectory(prefix="gc-dolphin-ref-") as directory:
        work = Path(directory)
        dff = export_dff(source, work / "replay.dff", notes=notes) if source.is_dir() else source
        user = work / "user"
        config = user / "Config"
        config.mkdir(parents=True)
        (config / "Logger.ini").write_text(
            "[Options]\nWriteToFile = True\nVerbosity = 3\n[Logs]\nBOOT = True\nVIDEO = True\n",
            encoding="ascii")
        settings = ("Main.FifoPlayer.LoopReplay=False", "Main.Movie.DumpFrames=True",
                    "Main.Movie.DumpFramesSilent=True", "GFX.Settings.DumpFramesAsImages=True",
                    "GFX.Hacks.ImmediateXFBEnable=True",
                    "Main.Interface.UsePanicHandlers=False", "Main.Core.CPUThread=False",
                    "Main.DSP.Backend=No audio output")
        cmd = [str(exe), "--platform=headless", "--video_backend=Software Renderer",
               "--user", str(user), "--exec", str(dff)]
        for setting in settings:
            cmd.extend(("--config", setting))
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        log = out / "dolphin.log"
        with log.open("wb") as stream:
            try:
                run = subprocess.run(cmd, cwd=exe.parent, stdout=stream, stderr=subprocess.STDOUT,
                                     creationflags=flags, timeout=timeout, check=False)
            except subprocess.TimeoutExpired:
                return dict(result, status="error", reason="headless Dolphin timed out", log=str(log),
                            export_notes=sorted(notes))
        for native_log in (user / "Logs").glob("*.log"):
            with log.open("ab") as stream:
                stream.write(native_log.read_bytes())
        images = sorted(user.glob("Dump/Frames/framedump_*.png"), key=lambda p: int(p.stem.rsplit("_", 1)[1]))
        if run.returncode or not images:
            reason = f"Dolphin exited with status {run.returncode}" if run.returncode else "Dolphin dumped no XFB PNG"
            return dict(result, status="error", reason=reason, log=str(log), export_notes=sorted(notes))
        image = out / "final.png"
        shutil.copyfile(images[-1], image)
        return dict(result, status="ok", image=str(image), frames_dumped=len(images), log=str(log),
                    export_notes=sorted(notes))


def configured_dolphin(root, override):
    if override or os.environ.get("DOLPHIN_EXE"):
        return override or os.environ["DOLPHIN_EXE"]
    local = root / "config.local.json"
    if local.is_file():
        value = json.loads(local.read_text(encoding="utf-8")).get("dolphin_exe")
        if value:
            return local.parent / value
    return None

