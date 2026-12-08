# Xbox 360 (Xenon PowerPC) target

DecompPipeline's Xbox 360 target. The baseline title is Too Human. It is built like `targets/gamecube_ppc/`, with
64-bit registers, the XEX2 container and the Xbox 360 memory map.

- **DESIGN.md:** how it works and the open questions.
- **PROOF_PLAN.md:** the first Ghidra run (not started; it waits for the go).
- **REFERENCES.md:** what was consulted.

## Status

| Part | State |
|---|---|
| Disc → `default.xex` → loaded image (`tools/xiso.py`, `xex.py`, `aes.py`) | done, offline, tested on the real disc |
| Catalog inputs (`tools/ppcscan.py`, `catalog_inputs.py`) | done: 88,193 functions, 86,565 in phase 1 |
| C runtime and runner (`runtime/`) | done, tested bit for bit in both fma modes |
| Judge glue (`x360_check.py`, `x360_compare.py`, `x360_agent.py`, `hooks.py`) | done, tested |
| Ghidra scripts (`ghidra_scripts/`, `template/`, `tools/ghidra_setup.py`, `decode_audit.py`) | written; they compile and their pure parts are tested; **never run in Ghidra yet** (PROOF_PLAN.md) |
| Readable C (`runtime_rd/`, `x360_readable*.py`, `readable_task.md`, the `readable_*` hooks) | done: a 64-bit readable runtime with guest memory at its own addresses; parity and a Too Human sample in docs/proofs/2026-11-06/x360_readable.md; the design in docs/READABLE_SATURN_GAMECUBE.md |
| VMX128 (vector) functions | judged since phase 2 (DESIGN.md §5): stand-ins in Ghidra, `TcVmx` oracle executor, `vmx.py` helpers; estimates, Direct3D pack/unpack and vector-ABI functions stay refused |

## Commands

Retail titles are encrypted with the console's key. It is never committed: put it in DecompPipeline's git-ignored
`config.local.json` as `"xex_retail_key": "<32 hex digits>"`, or set `DP_XEX_RETAIL_KEY`.

Make a workspace in one command, from the disc or from `default.xex`: the catalog inputs, the roots (`--roots FILE`,
or `--pick` for proof_pick's 50; none sets up the whole catalog), Ghidra's setup list, `project.json` and
`oracle/TcInputs.java`, then Ghidra's setup and the decode audit (gate G2) through the broker. The audit covers every
function the setup made: the roots, everything they reach, which the oracle runs through, and TcSetup's thunks and
helpers (`ghidra WS --audit roots` checks the roots only). `--no-ghidra` stops before Ghidra; `x360setup.py ghidra WS`
runs that step later:

```
python tools/bounded.py 3600 -- python targets/xbox360_ppc/tools/x360setup.py setup DISC.iso WS --name NAME --roots ROOTS.txt
```

A game's hand-written oracle hints are tracked here, in `games/<game>/hints/<addr>.txt`, with `games/<game>/game.json`
naming the image (`binary_sha256`). Setup copies them into the new workspace's `oracle/hints` (`tools/game_hints.py`),
and setup and `translator/tools/dp_judge.py` print one WARNING line when a workspace's set differs from them (a file
missing, extra or with other content). Too Human's 8 are in `games/too_human/hints`. A dp_judge check that compared
every vector, none wrong, on fewer than `min_valid_vectors` in a set is NO_VECTORS (`x360_check.finish`), never PASS.

The steps one by one follow. Make the catalog inputs from the disc or from `default.xex` (about 8 s):

```
python targets/xbox360_ppc/tools/catalog_inputs.py DISC.iso OUT_DIR
```

List the disc, or pull one file out of it:

```
python targets/xbox360_ppc/tools/xiso.py DISC.iso list
python targets/xbox360_ppc/tools/xiso.py DISC.iso extract default.xex OUT.xex
```

Pick the proof's 50 functions again (the same inputs give the same list):

```
python targets/xbox360_ppc/tools/proof_pick.py OUT_DIR targets/xbox360_ppc/proof_set.json
```

Write Ghidra's setup list (the functions TcSetup creates; `--proof` keeps the proof's 50 and what they call):

```
python targets/xbox360_ppc/tools/ghidra_setup.py OUT_DIR/catalog_inputs.json WORKSPACE/ghidra_setup.txt --proof targets/xbox360_ppc/proof_set.json
```

Readable C runs as on the other targets (`refine.py --project WS run ADDR...`); the agent's Bash runs `python
check.py`, so `python` must be on the PATH of the machine that runs the agents (MAGNUS has only the `py` launcher on
it: put the Python 3.12 folder first).

## XDK library names from the XDK's own .lib files (`tools/libmatch.py`)

`py -3.12 targets/xbox360_ppc/tools/libmatch.py --xex <default.xex or disc.iso> --xdk <folder of XDK builds> --out <folder> [--ws <workspace>]`
names the statically linked XDK functions of any game. It reads the XEX's static-library table, finds each library in
`<xdk>/<build>/lib/xbox` by its build record, fingerprints it once (`tools/xdklib.py` reads the archive, objects and
relocations; `tools/xdkfp.py` keeps name, length, hashes and relocation list per function in
`.work/xdk_fp/<build>/<library>.fp.z`, never in git: derived from Microsoft's libraries) and scans the image's code.
Output: `xdk_functions.tsv` (address, name, library, object, length, confidence: unique / resolved-by-calls / resolved-by-order /
ambiguous with every candidate), `xdk_referenced.tsv` (leads: addresses matched code refers to by name) and
`xdk_report.json`. `--force-build` reads another XDK build's libraries (the version check), `--plant` runs the
planted-fault check. The `*ltcg.lib` libraries hold compiler intermediate code, not machine code, and cannot be
fingerprinted; the plain build of the same library is tried in their place and reported as its "twin".
With `--ws` holding `image.bin` and `image.json` the image comes from the workspace and only the XEX's header is read,
so a retail XEX needs no key there.

In the route: the symbols stage (`tools/AutoOnboard/onboard_xdklib.py`) runs it with no hand step when the kit of the
XEX's library table is held in the kits folder (`"xdk_kits"` in `config.local.json`, else `Xbox360/XDK-tools` above the
checkout), and says in one line why not otherwise. Unique and by-calls names go into
`.work/onboard/symbols/names.json` (tiers `xdk-unique`, `xdk-calls`, `xdk-order`; a PDB's or MAP's name is kept) and every match
into the workspace's `state/library_functions.json` with its library and confidence; ambiguous places are recorded with
their candidates and not named. Library functions are still translated and judged; `tools/batch_summary.py` and GAPS.md
count game code and library code apart and list a named function whose translated C fails the judge as "library name
under doubt"; `"library_last": true` (config or `project.json`) translates game code first (`tools/libclass.py`).
Too Human through the route (2026-12-05, kit 6995, the workspace's census as function starts): 6,260 named (6,157 unique,
103 by calls), the same addresses and names as the standalone run on the decrypted XEX; 3,680 ambiguous places; 17 s.
The 6,296 below is the standalone figure with .pdata starts: the census knows more functions, so 36 more hits fall
inside a known function and are dropped.

Measured on Too Human (XDK 6995, 2026-12-05): 6,296 functions named, 22.7% of the code bytes, in 5 s; the 6534 kit
names 1,183 (0.9%), the 7645 kit 5,685 (17.4%).
