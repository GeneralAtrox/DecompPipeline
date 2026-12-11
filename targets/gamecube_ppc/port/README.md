# GameCube port kit

The GameCube's machine for the port base (`port/base`): the game's translated functions (`targets/gamecube_ppc/translator`)
run over guest memory and Flipper's registers, the GX command stream becomes host draws, and MusyX either runs as the
game's own translated code with its DSP command lists mixed on the host (`musyx: run`) or is cut at its API (`cut`).
The window, device, log, pads, pacing, menu, settings and play stats are the base's.

## The loop

```
py -3.12 tools/jobreg.py run --why "..." -- py -3.12 targets/gamecube_ppc/port/tools/gen_gc.py bringup \
    --ws WORKSPACE --out PORT_DIR/build --game-dir PORT_DIR --iso DISC.iso [--jobs 8] [--seconds 15] [--shot-frames N,..] [--input SCRIPT]
```

`bringup` is `translate` (every catalogue function, judge form, in `compile_all.py`'s bounded workers), `port` (the port
form and `gen/tables.c`), `build` (MSVC, x64, on the base; `gc_run.exe`) and `run` (headless, bounded by `--seconds`).
Each step can run alone with the same options. `translate` regenerates functions when their bodies or the return-kind
analysis changes. `PORT_DIR` is the game's own folder, outside DecompPipeline. Its
`game.json` holds what the kit knows of the game by address (`id`, `name`, `libraries.musyx`, `musyx`: `cut` or `run`).

The DVD reader accepts raw ISO and GameCube CISO. The port's translation uses register arguments inferred from the
executable, keeping live arguments for native indirect calls. Oracle jobs still use their harness signatures.
The port build compiles the kit's runtime with `/W4 /WX`.

For a game that loads REL modules, list their disc paths in `game.json`'s `rels` array (a member of a Yaz0 or RARC archive as
`/ARCHIVE.arc:folder/x.rel`, or `"all"` for every REL on the disc) and stage a workspace with the
selected modules linked into its DOL.

```powershell
py -3.12 targets/gamecube_ppc/port/tools/gc_port_rels.py --project WORKSPACE/project.json --game PORT_DIR/game.json --iso DISC.ciso --out REL_WORKSPACE
py -3.12 tools/jobreg.py run --why "Catalogue the port's REL functions" -- py -3.12 decomp.py --project REL_WORKSPACE setup
```

Use `REL_WORKSPACE` as `--ws` for bringup. At runtime the translated OS still links the modules from disc. The port
uses the OS section table to resolve translated addresses and dispatch calls into the live modules.
For games using the AX DSP, `"dsp": "ax"` enables the AX task handshake. JAudio's own microcode is `"dsp": "zelda"`.

## The port form (`tools/gc_port_form.py`)

The translator's judge form starts every function on the same stack pointer and folds it into literal addresses. The
port form rewrites those literals relative to the function's entry stack pointer, which its thunk `gx_ADDR` takes from
the kit's running `gc_sp` and lowers by the function's own frame (its `stwu r1,-N(r1)`). The stack starts where the
boot code puts it (`__init_registers`' `lis r1` / `ori r1`). When the translator gets a port form of its own (as the
Xbox 360 one's `Facts.port`), this rewrite goes.

The judge form reads the time base as a constant, so the SDK's time-base functions are host roles instead: the 64-bit
read, the 32-bit read and the short spin, found by their instruction shape (`time_role`). MWCC's 64-bit runtime helpers (`__div2u` .. `__shr2i`) are host roles too (`helper_role`):
their result's low word is r4, and the translator's return kinds stop at 32 bits, so a translated helper loses it.

## Parts

| File | What |
|---|---|
| `runtime/gc_port.h` | what the generated C includes: `tc_rt.h`, `gc_sp`, the thunk and table shapes |
| `runtime/gc.h` | the kit's own interface |
| `runtime/gc_mem.c` | MEM1 (and its uncached and physical views), the locked cache, ARAM; `rd*`/`wr*`; the EFB window (0xc8000000: peeks read back, pokes dropped); a CPU read by a physical MEM1 address reads it (as Dolphin without the MMU; counted); any other fault stops the run |
| `runtime/gc_call.c` | `tc_call`: one table slot per text word, thunk or role, the last call's r3/r4/f1 (as the callee found them unless it or its calls replace them), call stack and trace |
| `runtime/gc_irq.c` | MSR[EE] (OSDisable/Enable/RestoreInterrupts as roles), PI causes taken at calls and in spins into the OS's own handlers (found from the exception stubs at 0x80003000), the decrementer (PPCMtdec/PPCMfdec), `gc_spin`; a device's completion raised a little later, dropped if the device is acknowledged or masked first |
| `runtime/gc_thread.c` | the OS's threads as host fibers: OSSaveContext (wrapped role) binds a context to its fiber, OSLoadContext (role) returns from an interrupt, resumes another fiber or starts a new thread |
| `tools/gc_callbacks.py` | jump-table cases outside every body (given to the function that switches) and functions named only by pointer (callbacks) found in the code gaps; `gen_gc.py` adds both to an overlay workspace in OUT/ws, and translates again a function whose body changed |
| `runtime/gc_hw.c` | Flipper's registers: a plain store first, PI/CP answers, dispatch to the devices, interrupt causes counted |
| `runtime/gc_vi.c` | VI: the beam position and display interrupts from the time base (NTSC), the frame buffer address |
| `runtime/gc_dvd.c` | the disc image, DI commands (read, inquiry, ...) completed at once, the IPL's and apploader's boot |
| `runtime/gc_si.c` | SI: port 1 a standard controller from the base's pad (`host_pads_read` once a frame: keyboard, gamepads, `--input`), polled at each retrace as SIPOLL asks (RDST, RDSTINT); ports 2 to 4 empty |
| `runtime/gc_exi.c` | EXI: no memory card, the IPL ROM, clock and SRAM read as zeros |
| `runtime/gc_dsp.c` | DSP mailboxes speaking the SDK's task protocol (boot greeting, DSP_INIT, MusyX frames then DSP_RESUME), ARAM DMA (the address registers' 10 high bits and 32-byte units), the audio DMA's registers, AI's sample counter |
| `runtime/gc_dsp_zelda.c` | JAudio's DSP microcode (`"dsp": "zelda"`: The Wind Waker, Sunshine, Pikmin): its boot handshake, command queue and frame loop answered as the microcode does, voices not mixed yet (silent) |
| `runtime/gc_musyx_dsp.c` | MusyX's microcode at the level of its command lists: voices (DSP ADPCM, PCM16, PCM8 from ARAM, loops and streams, 4-point resampling, envelope, nine sends, sub-frame updates), studios, aux buses, the final mix into the AI buffer |
| `runtime/gc_ai.c` | the audio DMA played on the time base: each block group into the base's sound output (none headless), `GC_WAV`, AID; a block waits for the last AID to be taken and, with MusyX, for the frame it mixes |
| `runtime/gc_os.c` | the boot block in low memory, the time base (40.5 MHz from the host's counter), the host roles (time base, 64-bit helpers) |
| `runtime/gc_gx_fifo.c` | the write-gather pipe: decode linked GX writes, record unlinked writes into guest display lists, track PI and CP FIFO pointers |
| `runtime/gc_gx_state.c` | CP, XF and BP state; vertex sizes; indexed XF loads; draw-done, tokens; the TEV colour and konstant registers |
| `runtime/gc_gx_vtx.c` | a draw's vertices from the descriptor and attribute tables: direct and 8/16-bit indexed, every component and colour format |
| `runtime/gc_gx_xf.c` | XF on the CPU: position matrix, projection (GX depth to Direct3D's), RGB and alpha lighting, texgens, dual-texture post matrices |
| `runtime/gc_gx_tex.c` | texture formats into RGBA8 (I4, I8, IA4, IA8, RGB565, RGB5A3, RGBA8, C4, C8, C14X2, CMPR); TLUT loads into TMEM |
| `runtime/gc_gx_texcache.c` | the textures each map names, kept by address, format, size and palette, checked against memory once a frame; samplers; EFB copies kept as textures |
| `runtime/gc_gx_tev.c` | TEV as one generic pixel shader over the stages' BP words: inputs, compare modes, swap tables, konstants, alpha test |
| `runtime/gc_gx_d3d.c` | draws on the base's Direct3D 11 device into a 640x528 EFB: viewport, scissor, face culling, depth and blend modes, the TEV shader |
| `runtime/gc_gx_efb.c` | EFB copies: to the XFB the frame (scaled into the base's frame target, shown, the frame's work ends), to a texture a GPU copy; clears |
| `runtime/gc_gx_shot.c` | `--shot-frames N,N,...`: frames as `shots/frame_NNNN.png` beside the log, with how much is not black; `console_capture_bmp` |
| `runtime/gc_gx_trace.c` | `GC_GX_TRACE=N`: frame N's draws logged with their state and its EFB copies in place (debugging) |
| `runtime/gc_snd.c` | `musyx: cut`: MusyX's entries (from outside its range) as host roles that answer 0 and log |
| `runtime/gc_main.c` | `port_main`: boot, entry, watchdog, the run's report |
| `runtime/console_gc.c` | the base's console interface |

## The run's log

`run --shot-frames 100,250` saves those frames (copies to the XFB, from 1) as `OUT/shots/frame_NNNN.png` and logs each
one's share of pixels that are not black; `run --input START@1400+6,A@2150+6` presses buttons at those frames (the base's
script, `[Pn.]NAME@FRAME[+FRAMES]`). `GC_WAV=PATH` writes the audio played as a WAV file (the log's `ai:` line gives its
level either way). Debugging runs: `GC_GX_TRACE=N` (frame N's draws and state; `GC_GX_TRACE_FROM=K` logs draws from K in
full again), `GC_GX_TEXDUMP=1`
(decoded textures as PNGs in `shots`), `GC_XF_WATCH=ADDR` (XF writes to one word with the call stack), `GC_GX_FRAMES=1`
(every frame's draw count), `GC_CALL_WATCH=ADDR[,ADDR..]` (each call's arguments and result; `GC_CALL_WATCH_N`,
`GC_CALL_WATCH_DUMP=N` or `*N`, `GC_CALL_WATCH_FROM=FRAME`), `GC_WATCH_FROM=FRAME` (the memory watch from that frame).
Delete what they write.

`OUT/run.log` ends with `STOP` (`missing_function`, `fault`, `timeout`, ...), the call stack and the last calls, the
functions touched (`run.log.touched` lists them), the most-read hardware registers (a poll the run sits in shows
there), the interrupt causes raised (and any line the storm guard masked, with DSPCSR and SICSR), the DVD reads, the
GX pipe's commands and draws, and sound: `dsp:` (mails, MusyX frames, ARAM DMAs), `musyx dsp:` (voices, voice and out
peaks) and `ai:` (blocks played, the share not silent, peak, RMS), or with `cut` the MusyX entries called.

## Not here yet

- **A 64-bit return kind in the translator.** Any function returning r3:r4 other than the helpers above (the SDK's own
  are time-base roles) still loses r4; the translator's `frames.generic_ret` needs a `u64` kind.
- **Exact GX.** The logos, the 3D intro, the title, the menus, the story scenes and battles draw right; logic ops are
  blending (exact for 0 and 255 operands, as Skies' story composite uses them); not done yet: lines
  and points, fog, indirect textures, mipmaps, TMEM-preloaded textures, the bounding box, z-textures, depth copies (kept as colour; other copy
  formats are a view applied when the copy is sampled), copies written back to guest memory, and TEV's integer
  arithmetic (floats here). The blend rule is Dolphin's (`BlendingState::Generate`): destination alpha in an EFB without
  alpha reads as 1, subtract only with blending on.
- **Exact MusyX.** Resampling is Catmull-Rom, not the microcode's polyphase filter; ITD, HRTF and the FIR are not done.
- **Saves.** No memory card (the game asks to continue without saving).
- **The launcher path.** `console_check_image` refuses until the kit installs from a disc.

## Port-form rewrites (gc_port_form.py)

- OS roles by exact instruction shape (`os_role`): interrupt switches, decrementer, OSSaveContext, OSLoadContext.
- Negated stack literals: an indexed stack address the judge form folded to `i - 0x7e80XXXXu` is rebased like the plain ones
  (Skies' script evaluator 801f6120 kept its operand stack there).
- A generic function typed u32 whose return the translator could not settle (r3 and f1 both written) reports f1 at exit
  (`tc_xrf(1u, f1)`, translator `frames.exit_f1`); its thunk hands both back (kind 4).
- An empty loop that waits on memory (`do {} while (rd..)` or `while (rd..) {}`) gets `gc_spin()`: interrupts are taken there.
- A thunk's frame comes from the translated back-chain store (`wr32(tc_spe - N, tc_spe)`), not only the DOL scan, which missed some.

## GX frame capture and replay

Pass `--fcap-pack DIR:FRAME` to `gc_run.exe` for a normalized capture of the
one-based XFB frame. Set `GC_WRITE_GPUPACK=DIR` to record its FIFO input and the
MEM1 pages GX reads. Set `GC_GPUPACK_FRAME` to select an XFB frame (default 1).
The pack includes the preceding EFB, depth, TMEM, and cached EFB textures when
they exist. Its `stream.bin` starts with raw, big-endian GX register writes.
Each blob's optional `fifo_offset` is the byte position at which to apply it
(default 0). Multiple updates to an address are applied in manifest order.

Run these commands from the repository root with the configured x64 MSVC tools.

```powershell
py -3.12 targets/gamecube_ppc/port/tools/gc_gpu_oracle.py build --exe build/gc_gpu_replay.exe
py -3.12 targets/gamecube_ppc/port/tools/gc_gpu_oracle.py import-dff capture.dff build/gc-pack --frame 0
build/gc_gpu_replay.exe --pack build/gc-pack --out build/gc-candidate --warp
```

The DFF importer accepts GameCube recordings in versions 2 through 6. Its
frame index is zero-based. Earlier frames warm up the GX state before capture.
A DFF starts with registers and texture memory, so EFB contents from before
the start of the recording cannot be recovered. The runner's `--max-draw N`
stops after draw attempt N, including attempts in display lists, and captures
the resulting EFB. The shared `port/tools/gpu_oracle.py replay` compares the
output with a reference capture and can use those prefixes to bisect a mismatch.
Use the GameCube oracle's `synthetic SCENE --pack DIR --ref DIR` subcommand to
generate a FIFO and its independent reference capture.
