"""Onboarding start for an original Xbox title: the main executable out of a disc image, and what its header says.

usage: python disc_xbe.py DISC.iso OUT_DIR [--name default.xbe]
Reads the XISO with the kit's one XDVDFS reader (targets/xbox360_ppc/tools/xiso.py: the original Xbox and the
Xbox 360 game partitions share the file system), writes OUT_DIR/<name> and prints the title, the entry key, the
sections and the library table (name, version: the XDK build each library came from). Then:
  python catalog_inputs.py OUT_DIR/default.xbe WORKSPACE [--map Default.map]
Not built: reading a 7z or other archive (extract the image first), and naming XDK library functions from the
library table (the fingerprint measurements are in .work/xboxlibs3 and xboxlibs4; see docs/XBOX_X86_TARGET.md).
The disc and the XBE are the user's: read and parsed, never run, never committed.
"""
import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "translator"), str(HERE.parents[1] / "xbox360_ppc" / "tools")]
import xiso  # noqa: E402
from xbx86 import xbe  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("disc")
    ap.add_argument("out_dir")
    ap.add_argument("--name", default="default.xbe")
    a = ap.parse_args()
    out = pathlib.Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with xiso.Disc(a.disc) as d:
        files = [e for e in d.entries() if not e[3]]
        hit = [e for e in files if e[0].lower() == a.name.lower()]
        if not hit:
            print("disc_xbe: no %s on the disc; executables: %s" % (a.name, [e[0] for e in files if e[0].lower().endswith(".xbe")][:12]))
            return 1
        d._write(hit[0][1], hit[0][2], out / a.name)
    x = xbe.parse((out / a.name).read_bytes())
    print(json.dumps(dict(xbe=str(out / a.name), bytes=hit[0][2], title=x["title"], title_id=x["title_id"], key=x["key"],
                          entry=hex(x["entry"]), sections=len(x["sections"]), kernel_imports=len(x["kernel_ordinals"]),
                          libraries=["%s %s" % (b["name"], b["ver"]) for b in x["libs"]], disc_files=len(files)), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
