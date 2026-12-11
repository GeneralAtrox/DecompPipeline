# Original Xbox (x86-32) target

DecompPipeline's original Xbox target. Design, measurements, staged plan and the work order:
`docs/XBOX_X86_TARGET.md`. The first title is ATV3 Lawless (a prototype with its linker map).

## Status

| Part | State |
|---|---|
| XBE reader, linker map reader (`translator/xbx86/xbe.py`, `mapfile.py`) | done; built-in checks refuse a map of another build |
| Catalog inputs and a kit project (`tools/catalog_inputs.py`) | done for titles with a map; without one it refuses |
| Decoder (`decode.py`, `decode_ext.py`, `decode_sse.py`, `opnames.py`) | sizes for the whole one-byte and 0F maps; meaning for integer, string, SSE1 |
| Lifter and function walk (`lift.py`, `lift_ext.py`, `lift_sse.py`, `func.py`) | integer with exact flags, string ops, `div`, `lahf`/`sahf`, `fs:`, indirect calls, proven jump tables, kernel imports by name, SSE1 |
| Runtime interface (`runtime/xb_rt.h`, `xb_sse.h`, `xb_kernel.h`) | one function form, `void xb_fn_ADDR(XbCpu *c)`; kernel imports are named loud stubs (`tools/gen_kernel.py`) |
| Our own reference (`xbref/`) | integer, string and SSE1, with AF and exact floats; chooses the vectors (repair, edges) and is the second answer key |
| Slice judge (`tools/slice_translate.py`, `slice_judge.py`, `slice_ref.py`, `slice_compare.py`, `answer_key.py`) | C against Ghidra and xbref; x87 functions against xbref alone; `job_key.txt` is the job Ghidra gets |
| Kit path (`tools/kit_catalog.py`, `census_starts.py`, `disc_xbe.py`, `hooks.py`, `xb_prepare.py`, `tools/kit_harness.py`, `xb_check.py`, `tools/xb_build.py`) | catalogue files; `decomp.py prepare` and `tools/prepare_list.py` without Ghidra (dev and hidden vectors, the Ghidra key where a machine has one); `decomp.py check` per set with MSVC or clang; `tools/wave.py run --game WS --stop-after translate`; ledger rows; `batch_summary.py` |
| Planted faults (`tools/xb_plants.py`) | the target's plants as mutants for the kit's `tools/mutation_check.py --planted` |
| x87 (`decode_x87.py`, `lift_x87.py`, `runtime/xb_x87*.c`, `xbref/x87.py`, `fpu.py`, `x87_check.py`) | exact 80-bit integer arithmetic at 24, 53 and 64 bits; transcendentals are not translated; `slice_judge.py selfcheck N` checks xbref against a second oracle |
| MMX (`decode_mmx.py`, `lift_mmx.py`, `runtime/xb_mmx.h`, `xbref/ops_mmx.py`) | the plain MMX set and the Pentium III additions, cvtpi2ps/cvtps2pi/cvttps2pi; mm n is the significand of x87 physical register n, so an MMX function's x87 state (tags, TOP, registers) is compared and it is judged against xbref alone, like x87 |

## Commands

```
python targets/xbox_x86/tools/catalog_inputs.py Default.xbe WS --map Default.map
python targets/xbox_x86/tools/slice_translate.py WS OUT           # C per function, job.txt, mem.bin, the blocker ranking
python targets/xbox_x86/tools/slice_judge.py run OUT WS           # build (/W4 /WX) and run -> OUT/got.txt
python targets/xbox_x86/tools/slice_judge.py ref OUT WS           # our own reference -> OUT/ref.txt
python targets/xbox_x86/tools/slice_judge.py compare OUT          # OUT/expected.txt is the Ghidra answer key
python targets/xbox_x86/tools/slice_judge.py plant OUT WS lea-scale
python targets/xbox_x86/tools/slice_judge.py selfcheck 3000       # xbref's x87 against its second oracle
python targets/xbox_x86/tools/x87_precision.py WS                 # which functions write the x87 control word
python decomp.py --project WS prepare ADDR                         # packet and harness, no Ghidra
python decomp.py --project WS check ADDR --work C_FILE [--json]    # DP_JUDGE_CC=clang for clang
python tools/wave.py run --game WS --stop-after translate --tx-chunk 100 --fn-seconds 60 --fn-seconds-late 300 [--only @LIST]
python tools/batch_summary.py --text WS
python targets/xbox_x86/tools/xb_plants.py WS plants.json [@LIST]  # then:
python tools/mutation_check.py --project WS --planted plants.json --report
python targets/xbox_x86/tools/check_decoder.py WS                 # optional developer cross-check
```

The answer key is a Ghidra job. On the kit path a prepare batch runs it by itself on a machine whose config has
`ghidra_home` (project.json `"xb_ghidra_key": "off"` stops it, e.g. on the main laptop). The slice judge's whole-job
key runs on a build machine through the job registry (`answer_key.py` splits the job over several headless Ghidra
processes and joins the parts):

```
py -3.12 tools/jobreg.py run --why "xbox_x86 slice answer key" -- py -3.12 targets/xbox_x86/tools/answer_key.py
    --ghidra GHIDRA_DIR --image WS/image.bin --job OUT/job_key.txt --mem OUT/mem.bin --out OUT/expected.txt --work DIR --procs 6
```

Game files are the user's: the XBE is read and decoded, never run, and no workspace is committed.
