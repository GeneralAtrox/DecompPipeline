# GPT agent scans of the kit, 2026-12-03

Three read-only jobs by GPT agents: an audit of the open checklist rows, and waste scans of the Python tools and of the C runtime. About one finding in six was real when checked against the code. One was measured and fixed: the Dreamcast judge gather loop, kit 2ece8387 (80,000 stand-in jobs 157 to 16 s).

## The jobs (chatgpt skill, gpt-6.2-sol high; everything under the session folder)
`--cwd` file access fails on this machine (CreateProcessAsUserW access denied): embed the data in the items.
| Job | Items | Agents | Tokens | Pilot | Spot-check |
|---|---|---|---|---|---|
| Open checklist rows audit (`pilot2\`, `report.md`) | 92 of 97 open rows | 13 | 0.42 M | 4 of 5 | one tick taken |
| Python tools waste scan (`fout\`, `scan_report.md`) | 717 pieces of 657 files | 32+32+25 | 4.77 M | 7 of 7 | 24 checked: 4 real, 16 trivial, 4 wrong |
| C runtime waste scan (`cout\`, `cscan_report.md`) | 504 pieces | 32+32 | 3.48 M | 7 of 7 | 20 checked: 3 real, 13 trivial, 4 wrong |
The agents mark nearly everything "high": their ranking is no guide. `fixed_worker_count` true answers that a regex
does not confirm were right 2 of 6. Use the reports as leads; time each before working on it.

## Verified leads not yet worked (read from code by a Sonnet check, none timed)
- `targets/gamecube_ppc/translator/tools/dp_judge.py:163`: every rerun re-translates and re-judges every function (the
  Dreamcast judge has `--keep-translation`; GameCube has no reuse).
- `targets/dreamcast_sh4/translator/tools/dp_judge.py` `mirror()`: with `--harness-from` each harness and packets
  folder is removed and recopied before the signature compare can skip it.
- `port/tools/readable_parity.py:38`: two builds in a serial loop (a diagnostic tool).
- C runtime: the AICA `arm7.c:393` fallback interpreter (Power Stone 2 play path; `a->executed` counts exist: count
  per frame which path runs first); `mpv_mb.c:107` VLC table (movies only); `xb_d3d_const.h:125` (Xbox 360 only).
- `core/` has about 8 separate ThreadPoolExecutor blocks and no shared fan-out module (`core/fanout.py` does not
  exist; my GPT prompt wrongly named it). That is the user's "one shared library" requirement, still open.
- The audit's five uncaptured open rows (Boot 3, Nativiser 2) were not audited.

