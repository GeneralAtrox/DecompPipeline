"""DP's translator contract (docs/TRANSLATOR_STAGE.md) for xbx86, the original Xbox (x86-32) translator.

core/translate_stage runs this file with target.json "translator" "command"; the translator itself is in
targets/xbox_x86/translator/ (unless config.local.json "translators" names another folder). This file only maps what
DP has for one function onto its API: the workspace's image.bin, image.json and catalog_inputs.json
(tools/catalog_inputs.py). --meta and --target-json are accepted for the contract and not read yet: the slice needs
no signature, because every function has the one form void xb_fn_ADDR(XbCpu *c).

usage: python translate.py --repo DIR --workspace DIR --addr HEX --out FILE [--meta FILE] [--target-json FILE]
Exit 0: --out holds the C. Exit 3: no translation ("not translated: <mnemonic or feature>" on stderr). Anything
else: the translator crashed.
"""
import argparse
import pathlib
import sys

NO_TRANSLATION = 3


def main():
    ap = argparse.ArgumentParser()
    for k in ("--repo", "--workspace", "--addr", "--out"):
        ap.add_argument(k, required=True)
    for k in ("--meta", "--target-json"):
        ap.add_argument(k)
    a = ap.parse_args()
    sys.path.insert(0, a.repo)
    from xbx86 import func, workspace
    ws = workspace.Workspace(a.workspace)
    addr = int(a.addr, 16)
    if addr not in ws.functions:
        print(f"xbx86: {a.addr} is not a function of catalog_inputs.json", file=sys.stderr)
        return NO_TRANSLATION
    res = func.translate(ws, addr)
    if res.c is None:
        print(f"xbx86: {res.why}", file=sys.stderr)
        return NO_TRANSLATION
    pathlib.Path(a.out).write_text(res.c, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
