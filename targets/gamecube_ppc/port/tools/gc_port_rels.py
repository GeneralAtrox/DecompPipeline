"""Stage a GameCube port workspace with the REL modules selected in game.json.

Nearest existing: targets/gamecube_ppc/tools/gcrel.py links the modules at guest RAM addresses for the judge. Port
modules use translation-only addresses beyond MEM1 so they can always be distinguished from pointers in the live heap.
"""
import argparse
import hashlib
import json
import pathlib
import shutil
import sys

GC = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GC / "tools"))

import gcdisc  # noqa: E402
import gcrel  # noqa: E402


def stage(project, game, iso, out):
    config = json.loads(project.read_text(encoding="utf-8"))
    game_config = json.loads(game.read_text(encoding="utf-8"))
    wanted = game_config.get("rels")
    every = wanted == "all"
    names = set() if every else set(wanted or [])
    if not (every or names) or config["target"] != "gamecube_ppc":
        raise ValueError("expected a GameCube project and at least one REL path in game.json")
    if (out / "project.json").exists():
        raise ValueError(f"{out} already holds a workspace")
    disc = gcdisc.Disc(iso)
    try:
        dol = disc.dol()
        if hashlib.sha256(dol).hexdigest() != config["binary_sha256"]:
            raise ValueError("the disc's main DOL does not match the project")
        if disc.header()["game_id"] != game_config["id"]:
            raise ValueError("the disc ID does not match game.json")
        # A name is a disc path or an archive member ("/ARCHIVE.arc:folder/x.rel", as gcdisc.modules names it).
        holders = {n.split(":")[0] for n in names}
        files = [f for f in disc.walk() if every or f[0] in holders]
        modules = [(name, b) for name, _how, _info, b in gcdisc.modules(disc, files) if every or name in names]
    finally:
        disc.close()
    missing = names - {name for name, _ in modules} if modules else names or {"any REL"}
    if missing:
        raise ValueError(f"REL paths absent from the disc: {', '.join(sorted(missing))}")
    linked, record, seeds = gcrel.link(dol, modules, [], start=0x81800000, end=0x82000000)
    staged_disc = out / "disc"
    staged_oracle = out / "oracle"
    staged_disc.mkdir(parents=True, exist_ok=True)
    staged_oracle.mkdir(exist_ok=True)
    gcrel.write_outputs(staged_disc, linked, record, seeds)
    shutil.copyfile(GC / "template" / "TcInputs.java", staged_oracle / "TcInputs.java")
    config.update(record["project"])
    config.update(binary="disc/linked.dol", binary_sha256=record["linked_sha256"],
                  seed_entries="disc/seeds.txt", ghidra_name=config["ghidra_name"] + "_rels")
    (out / "project.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"staged {len(modules)} REL modules and {len(seeds)} function seeds in {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("project", "game", "iso", "out"):
        parser.add_argument(f"--{flag}", type=pathlib.Path, required=True)
    args = parser.parse_args()
    try:
        stage(args.project, args.game, args.iso, args.out)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
