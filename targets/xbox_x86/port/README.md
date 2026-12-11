# Original Xbox port kit

The original Xbox's machine for the port base (`port/base`). The title's translated functions (`targets/xbox_x86/translator`,
judge form, unchanged) run as native x64 over 64 MB of little-endian guest RAM. The xboxkrnl exports are host code. The XDK's
hardware libraries (D3D8, DSOUND, XInput) are cut at their API by libmatch's names. The window, device, log, pads, pacing,
menu and settings belong to the base.

## The loop

```
py -3.12 tools/jobreg.py run --why "..." -- py -3.12 targets/xbox_x86/port/tools/gen_xbox_x86.py bringup \
    --ws PORT_DIR/ws --out PORT_DIR/build --game-dir PORT_DIR --iso DISC.iso [--jobs N] [--seconds 15] [--no-patches]
```

`bringup` runs four steps; each can also run alone with the same options:

- `translate`: every catalogue function through `xbx86.func.translate`, in a process pool, cached by translator revision.
- `port`: writes `gen/tables.c` and `port.json`.
- `build`: MSVC x64 `/O1 /fp:strict`, with `/W4 /WX` for kit sources and `/W3` for the other sources. Links the base and SDL3 into `xbp_run.exe`.
- `run`: headless, bounded by `--seconds`, logging to `build/run.log`.

`PORT_DIR` is the game's own folder, outside DecompPipeline, and git-ignored except `game.json`. It holds:

- `xbe/default.xbe` (from `tools/disc_xbe.py`);
- `ws/` (`catalog_inputs.py default.xbe PORT_DIR/ws --port-only`);
- `lib/xdk_functions.tsv` (`libmatch.py`);
- `game.json` (`id`, `name`).

For titles with a same-XBE Ghidra XDK signatures report, `port` and `bringup` accept `--xdk-signatures signatures.csv`.
The kit checks the reported D3D function entries and stack cleanup and maps LTCG register arguments to the host D3D ABI.

The workspace the translator reads is an overlay, `build/ws`, made by `xbp_overlay.py`. It is the image with one kind of
patch. An `int3` that follows a call to a kernel export that never returns becomes `ret`. The exports are PsTerminateSystemThread,
HalReturnToFirmware, KeBugCheck and KeBugCheckEx. Nothing executes the patched byte; the patch only lets the
translator close the function. `--no-patches` turns the overlay off.

## Parts

| File | What |
|---|---|
| `runtime/xbp.h` | the kit's interface: RAM layout, the function table's shape, roles, kernel objects |
| `runtime/xbp_mem.c` | the 64 MB of RAM (title, kernel 0x80000000 and physical views), device registers (0xFD000000..) counted per page, flash as zeros; `rd*`/`wr*`; the null page stops the run |
| `runtime/xbp_call.c` | `xb_call`/`xb_calli`: a binary search of `gen/tables.c`, then a translated body, a role, a kernel export reached through its thunk slot, or a loud stop; the call stack, last calls and functions touched |
| `runtime/xbp_thread.c` | guest threads as host fibers, switched at kernel waits, delays and yields; the PCR's current thread, stack base and TLS per switch; deadlock found and reported |
| `runtime/xbp_xbe.c` | the XBE: header checks against the tables (base, timestamp, entry), preload sections, kernel thunk data exports, XeLoadSection |
| `runtime/xbp_disc.c` | XDVDFS reader over the ISO (redump or xiso partition offsets) |
| `runtime/xbp_kernel.c` | `xb_kernel_call` (every stub in `runtime/xb_kernel_stubs.c` lands here; an export with no host body stops with its name), PCR/KTHREAD, TLS, Rtl strings, time, critical sections, settings (NTSC), data exports |
| `runtime/xbp_kernel_mem.c` | the page allocator behind NtAllocateVirtualMemory, MmAllocateContiguousMemory(Ex), ExAllocatePool and the rest |
| `runtime/xbp_kernel_sync.c` | handles and dispatcher objects (events, mutants, timers, threads), waits with timeouts, PsCreateSystemThreadEx, NtClose |
| `runtime/xbp_kernel_io.c` | file exports over the disc (`D:`, `\Device\CdRom0`), symbolic links, the DVD drive's device controls (MODE SENSE page 0x3E answers an authenticated disc) |
| `runtime/xbp_kernel_hdd.c` | the hard disk over the host folder `build/hdd`: `partitionN\` paths are real files and folders, `partitionN` alone is its raw device (`partitionN.raw`, zeros past its end), 16 KB clusters, the retail partition table |
| `runtime/xbp_hle.c` | the cut libraries' roles: Direct3D_CreateDevice and DirectSoundCreate hand out objects, Swap/Present ends a frame, XInput reports one pad at rest; `XBP_RUN=d3d,dsound,xinput` runs a family translated instead |
| `runtime/xbp_libc.c` | host answers for LIBCMT and XAPI leaf functions the translator refuses: memmove/memcpy, strcpy, strstr, the 64-bit divide and shift helpers, QueryPerformanceCounter, OutputDebugStringA |
| `runtime/xbp_libc_fmt.c` | `_output` and `_woutput` (every printf and wprintf) through the guest FILE and the title's own `_flsbuf`/`_flswbuf` |
| `runtime/xbp_main.c` | options, boot (disc, XBE, kernel, TLS), the stop and its report, the per-frame hook |
| `runtime/console_xbox.c` | the base's console identity and actions (A B X Y Black White Start Back triggers d-pad sticks) |
| `tools/gen_xbox_x86.py` | the loop's steps |
| `tools/xbp_tx.py` | the translation pool |
| `tools/xbp_bound.py` | the library boundary: D3D8, DSOUND and XInput roles; `jmp [slot]` import stubs as kernel calls; the libc roles |
| `tools/xbp_overlay.py` | the workspace overlay (the `int3` after a never-returning export) |

## The run log

`build/run.log` holds the following, in order:

- the XBE (sections, imports, TLS);
- each first kernel export and library call, and each thread made and ended;
- the hard disk's and the disc's device controls;
- the stop: its kind, the call stack, the last 32 calls, the registers and the PCR's TLS;
- the counts: functions touched, kernel calls per export, library calls, memory, threads, files, hard disk, device-register pages.

`run.log.touched` lists every function that ran.

## Not here yet

- Direct3D 8 to Direct3D 11. The cut roles hand out a device and count frames; nothing is drawn.
- DirectSound to the base's audio.
- XInput to the base's pads.
- Instructions the translator refuses. These stop the run when reached; the translator owns them:
  - `jmp [table]` without proven bounds: 88;
  - out-of-body jumps: 50;
  - transcendental x87: 27;
  - `int3`: 10;
  - MMX: 10;
  - `in`: 7;
  - `bsf`: 4;
  - `rcr`: 5;
  - `shld`: 3.

  The libc roles cover the C runtime's share.
- Disc directory listing (NtQueryDirectoryFile on `D:`).
- Hard-disk rename.
- Memory units.
- Real interrupts and DPCs. Timers are initialised but never fire.
