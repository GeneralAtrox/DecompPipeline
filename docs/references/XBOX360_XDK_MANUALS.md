# Xbox 360 XDK manuals: what they hold for a PC port (2026-12-06)

The Xbox 360 development kit installers (16 of them, 2005 to 2011) carried a help library, two CPU manuals and some readmes. The installers were thrown away after this note was written, so this note and the extracted files are the only record. It is for anyone porting an Xbox 360 game or recognising library code in one.

**Where the manuals are.** `<Phangrade>\Tools\Xbox360\XDK-tools\<version>\docs\` (the Phangrade folder; LOCATIONS.md gives it per machine) on each machine that holds the kit folder. They are not in git (Microsoft documents). Paths below are relative to that `docs` folder. `Tools\Xbox360\XDK-tools\LOCATIONS.md` lists every kit's include, lib, symbols and docs folders.

**What this note is.** Facts read from the manuals, in our words. Names of functions, constants and structure fields are quoted because they are facts; no manual text is copied. Where a point was not checked in the manuals, it says so. Section 4 lists what could not be read.

**How the manuals were read.** Each kit's `doc\1033\xbox360sdk.chm` is an ordinary compiled-HTML help file that 7-Zip unpacks into plain pages (7,407 files for the 2099.11 kit, 10,134 for 6534.4, 12,914 for 20764.6). The newest kit's help holds every topic of the older ones plus the "What's New" page of every monthly release from May 2005 to May 2011, so it was the main source. The oldest and a middle kit were unpacked too, to confirm the older help is the same library at an earlier stage.

## 1. What each installer held

Every installer is a self-extracting program wrapping 2 to 14 cabinet files (it opens with 7-Zip, never needs to be run). The manuals are the same set in each: an English help file and a Japanese-folder copy of it in the new Microsoft Help formats, plus readmes. From kit 20353 on, the Japanese folder holds an English-identical copy (same byte size).

| Kit | Release (from its help) | Help file date | chm (MB) | Other manuals | Doc files | Doc MB | Path |
|---|---|---|---|---|---|---|---|
| 2099.11 | August 2005 | 2005-09-23 | 10.9 | PowerPC and AltiVec PDFs | 26 | 78.3 | `2099.11\docs` |
| 2417.4 | November 2005 | 2005-11-18 | 13.9 | PDFs | 26 | 91.2 | `2417.4\docs` |
| 2638 | March 2006 | 2006-03-01 | 15.6 | PDFs | 26 | 100.0 | `2638\docs` |
| 2920 | May 2006 | 2006-04-26 | 17.3 | PDFs | 26 | 106.6 | `2920\docs` |
| 3215.1 | June 2006 | 2006-05-30 | 17.2 | PDFs | 26 | 105.9 | `3215.1\docs` |
| 3424 | July 2006 | 2006-06-29 | 17.9 | PDFs | 26 | 109.6 | `3424\docs` |
| 3529 | August 2006 | 2006-07-26 | 18.8 | none (PDFs dropped) | 24 | 83.8 | `3529\docs` |
| 4025 | September 2006 | 2006-09-05 | 20.2 | none | 24 | 89.9 | `4025\docs` |
| 4314 | October 2006 | 2006-09-27 | 21.2 | none | 24 | 93.6 | `4314\docs` |
| 4929 | December 2006 | 2006-12-02 | 21.6 | none | 24 | 95.3 | `4929\docs` |
| 6534.4 | November 2007 | 2007-12-06 | 28.2 | sample doc (.mht) | 26 | 120.5 | `6534.4\docs` |
| 6995 | March 2008 | 2008-02-29 | 32.0 | .mht | 26 | 138.0 | `6995\docs` |
| 7645 | June 2008 | 2008-05-28 | 34.7 | .mht | 26 | 149.8 | `7645\docs` |
| 11164.3 | February 2010 | 2010-02-02 | 52.0 | .mht, 4 avatar-art Word files | 30 | 241.8 | `11164.3\docs` |
| 20353 | November 2010 | 2010-11-09 | 59.2 | .mht, 8 Word files, Help Viewer content cabinets | 40 | 441.9 | `20353\docs` |
| 20764.6 | June 2011 | 2011-07-29 | 71.1 | .mht, 5 Word files, Help Viewer content cabinets | 37 | 498.1 | `20764.6\docs` |

Notes on the table:
- The release month is the title of the help's own "What's New" page. The help-file date is the build date inside the installer. The Help-file release month of 3215.1 (June) falls on the 30 May build date, so treat dates as plus or minus a month.
- Layout inside each `docs`: `doc\1033\` (English) and `doc\1041\` (Japanese) each hold `xbox360sdk.chm` (the help), `xbox360sdk.chi` (its index cache), `xbox360sdk.hxs` (the same help in the older Help 2 format) and five small `.hxc/.hxt/.hxk` collection files. From 20353 on there are also `gpdoc_..._xbox360developmentkit_20_en-us.cab` and `_1.cab` plus `helpcontentsetup.msha` (Help Viewer packaging of the same help). The `.hxs` is the same content as the `.chm`; only the `.chm` can be read with 7-Zip.
- Root files of each `docs`: `readme1st.txt` (console setup steps) and `relnotes.htm` (a stub that sends you to a web site, with no release notes inside), `cpu_documentation.htm` and its Japanese twin (stubs pointing at the PDFs), and `license.txt`. Duplicate names were kept with a `_1` suffix (for example `readme1st_1.txt`: the Japanese copy).
- `art\doc\*.doc` (20764.6, 20353, 11164.3) are the Avatar asset-creation manuals (asset creation, animation, testing, style guide) in Word format. `artLegacy\doc` in 20353 has the older avatar versions.
- Kits 2099.11 to 3424 carry `doc\1033\ppc_pem.pdf` (PowerPC programming environments manual, about 10.4 MB) and `doc\1033\altivec_pem.pdf` (AltiVec manual, about 4.3 MB). They were dropped from 3529 on; from there the CPU facts live in the help's white papers.
- For every kit the number of documentation files found in the installer equals the number extracted, with equal byte totals (the figures above). The only documentation not extracted is the `Source\Samples\...` readme `.txt` and `.htm` pages (1 in the oldest kit, 22 in the newest), which belong to the sample source, not the manuals.
- The only release-note information inside the kits is the help's "What's New" pages. `relnotes.htm` is a stub in every kit.

## 2. Topic map for a PC port

Unless a file is named, topics are pages inside `doc\1033\xbox360sdk.chm`; the page name given is the file name inside the unpacked help (so you can open it with `7z e xbox360sdk.chm <name>.htm`). The table of contents is `Xbox360SDK.hhc` in the same help. Top-level branches: Introduction, Getting Started, Development Environment, Graphics, Audio, Networking, LIVE and Multiplayer, Input, System, Test and Publishing, User Interface (XUI).

### 2.1 Hardware at a glance (`xenon_hw_overview.htm`)

- CPU: three cores at 3.2 GHz, two hardware threads each (six in all), PowerPC with VMX128. Each core has 32 KB of instruction and 32 KB of data cache, with a shared 1 MB L2 that a title can lock in segments (`XLockL2`).
- GPU: 500 MHz, 48 shader units shared between vertex and pixel work, 10 MB of embedded memory (EDRAM) for render targets.
- 512 MB of RAM, shared by CPU and GPU. The operating system is a cut-down Windows NT kernel; the graphics interface is described as a superset of Direct3D 9.
- The development kit has the same CPU, GPU and RAM. A special "XDK-GB" model has 1,024 MB (pages `XDKGB_guide_*.htm`).

### 2.2 Direct3D on Xbox 360 (differences from PC Direct3D 9)

| Topic | Page | Facts |
|---|---|---|
| GPU model | `xenon_gpu_overview.htm` | Commands go through a ring buffer, with up to eight sets of render state in flight. Vertices are grouped in vectors of 64 for shading, behind a post-transform cache. Hierarchical depth and stencil rejection happen before pixel shading. |
| Shaders | `microcode.htm` (Microcode xvs_3_0 and xps_3_0 branch), `hlsl_survival_guide.htm` | Shaders are compiled to GPU microcode (`xvs_3_0`, `xps_3_0`) by the HLSL compiler or assembled by `vsa.exe` and `psa.exe`. Inline microcode in HLSL, `vfetch` (custom vertex fetch) and memory export from shaders are supported (samples CustomVFetch, MicrocodeMemExport). A shader's constant table can be separated (`XGMicrocodeGetConstantTable`). `fxc.exe` is the effect compiler. |
| Tiling and EDRAM | `xenon_basic_predicated_tiling.htm`, `xenon_advanced_predicated_tiling.htm`, `predicated_tiling.htm`, `_dx_D3DTILING_constants_graphics.htm` | A 1280x720 2x-MSAA 32-bit surface is 7,372,800 bytes, and colour plus depth do not both fit in 10 MB, so a title renders in tiles. Predicated tiling is `BeginTiling` / `EndTiling` around the scene's draw calls, with `D3DRECT` tile rectangles, `D3DCREATE_BUFFER_2_FRAMES` at device creation, and flags `D3DTILING_SKIP_FIRST_TILE_CLEAR` and `D3DTILING_ONE_PASS_ZPASS`. Each tile is resolved and cleared at its end. A PC port can draw the scene in one pass; the tile loop, rectangles and per-tile predication are Xbox-only. |
| Resolve | `_dx_D3DRESOLVE_PARAMETERS_graphics.htm`, `sample_MSAAResolve.htm` | Render targets live in EDRAM and must be resolved to memory before sampling. `D3DRESOLVE_PARAMETERS` overrides colour format, exponent bias (`ColorExpBias`, range -32 to 31) and depth format; a colour format cannot be overridden by a depth format, nor 32-bit by 64-bit. Overlapping buffers in EDRAM (aliasing) is a documented technique (sample Aliasing 7e3). |
| HDR format | the tiling paper | A 32-bit HDR target exists (2:7e3:7e3:7e3, `A2B10G10R10F_EDRAM`) so that HDR fits in 10 MB. |
| Command buffers | `atoc_dx_CommandBuffers.htm`, `command_buffer.htm`, samples PrecompiledCommandBuffers, MultiDeviceRender | Precompiled command buffers (since March 2006) record draws and replay them; asynchronous versions were added in 2010. Predication of command buffers and shader loads exists (`SetPredication`, `GpuLoadShaders`). |
| Constants and fences | What's New, Aug 2005 and Aug 2006 | `GpuLoadVertexShaderConstantF4` and `GpuLoadPixelShaderConstantF4` write constants straight into the command stream, with `GetCurrentFence`; `SetShaderGPRAllocation` splits registers between pixel and vertex work. |
| Presentation | `synchronous_and_asynchronous_swaps_on_xbox_360.htm` | `D3DRS_PRESENTINTERVAL` and `D3DRS_PRESENTIMMEDIATE` control swaps; swaps can be synchronous or asynchronous. Stereoscopic 3D output (720p at 60 Hz) came in 2011. |
| Textures: layout | `xenon_texture_storage.htm`, `texture_and_render_target_layouts.htm` | Textures sit in physically contiguous memory and the GPU does not use a page table. The GPU works in tiles of 32x32 texels (uncompressed) or 128x128 texels for 4x4-block formats (DXT1, DXT2/3, DXT4/5, DXN, CTX1, DXT3A, DXT5A). Linear (untiled) textures need a row pitch that is a multiple of 256 bytes. Tiled textures are rearranged by position; `XGraphics` has the tile and untile functions (sample FastUntile). Mipmap tails are packed; `XGGetTextureLayout`, `XGSetTextureHeaderPair` and `XGAddress2DTiledExtent` describe layout. Format names are `GPUTEXTUREFORMAT_*`; the 16-bit-float DXT variants and 32_AS_8 packed formats exist. |
| Textures: byte order | not located | Whether texture and vertex data are stored big-endian and how the GPU swaps bytes was not found in the pages read. `GPUTEXTUREFORMAT.htm` and `texture_and_render_target_layouts.htm` (sections on component swizzle and channel order) are the places to look. |
| Memory-mapped views | `Kernel_Write_Combined.htm`, sample MemoryViews | The GPU reads write-combined memory; `GPU_CONVERT_CPU_TO_CPU_CACHED_READONLY_ADDRESS` and similar macros convert between views of the same memory. |
| Video modes | `HD_recs_for_Xbox_titles.htm`, `xenon_high_def.htm` | The 720p and anti-aliasing requirements (TCR 19 and 20) were retired in the March 2009 kit, so a title's resolution and MSAA are its own choice (720p with 4x MSAA is the advice). Widescreen use is separate. |
| Image formats | `_dx_dds_file_format_graphics.htm`, `graphics_tools_*` | DDS files are the PC-side source; tools convert to tiled data. Advanced texture compression (MCT, then ZTC in 2010) is a title-library feature (April 2007 and June 2010). |

### 2.3 Audio

| Topic | Page | Facts |
|---|---|---|
| Hardware | `xenon_introducing_audio.htm`, `audio_overview_xma.htm` | XMA is a console-tuned relative of Windows Media Audio Pro, decoded by a hardware decoder on the south bridge (hundreds of mono streams, multichannel interleaving built in, 5.1 at no CPU cost). Typical compression is 8:1 to 12:1. Looping is sample-exact on 128-sample boundaries. Encoders are `xmaencode.exe` and `xma2encode.exe`; XMA2 (a seekable, loopable file format) arrived in the May 2006 kit. |
| XMA stream layout | `How_To_Parse_The_XMA_Bitstream.htm`, `Authoring_Loop_Points...`, `XMA_Packing.htm`, `audio_reference_xma.htm` | The bitstream white paper is the document to use when writing a PC decoder. A decoder already exists at `Tools\Xbox360\xma-decoder`. Low-level access is the XMA hardware abstraction (`XMAHAL`, sample XMAHAL). |
| XAudio | `xaudio_to_xaudio2.htm` | The first-generation engine (XAudio, with XACT, XHV and XMedia on top). `XAudioGetSpeakerConfig` (Aug 2005) tells the title the user's speaker setting. XAudio was marked obsolete in November 2008 and removed in June 2009. |
| XAudio2 | `audio_overview_xaudio2.htm`, `XAudio2_Routing_Mixing.htm`, `audio_reference_xaudio2.htm` | A cross-platform (Windows and Xbox 360) voice-and-mixing API: source voices, submix voices, a mastering voice, DSP plug-ins (XAPO, plus the XAPOFX effect set). Beta in August 2007; approved March 2008. Replacements: XACT to XACT3, XHV to XHV2, XMedia to XMedia2, QNet to QNetXAudio2. The PC DirectX XAudio2 is the closest match, so a port can keep this layer and swap only XMA decoding. |
| xWMA | `audio_overview_xwma.htm` | Software-decoded WMA-based format in XAudio2 and XACT3 (March 2008), plus `xWMADecode.lib` for straight decoding (June 2010). |
| 3D and effects | `audio_overview_x3daudio.htm` | X3DAudio computes emitter and listener pan and attenuation; listener cones and per-source radius and elevation were added in June 2007; the `X3DAUDIO_CALCULATE_ZEROCENTER` flag gives a 4.0 pan. |
| XACT | `audio_xact_overview.htm`, `XACT_XboxWin.htm`, `XACT_data_management.htm` | Authoring tool plus runtime (wave banks, sound banks, cues, runtime parameter controls, reverb presets, categories). `XACT_XboxWin.htm` lists the differences between the Windows and the Xbox runtime. `XACTCreateEngine` can create several engines (Oct 2006). |
| Music and voice | `audio_overview_xmp.htm`, `atoc_ov_voice.htm` | XMP is the console's own music player (a title can capture its output, `XMPCaptureOutput`); XHV is the voice (chat) library; XMic is microphone input (2008). |

### 2.4 Input

| Topic | Page | Facts |
|---|---|---|
| XInput | `Xinput_atoc.htm` and its children | Controller state, rumble, and headset voice. The calls match the PC XInput closely (`XInputGetState` and so on). |
| XInput2 | `system_XInput2_overview.htm` | New in the November 2008 kit: a wider device model for other peripherals (guitars, drums, wheels, dance pads, arcade sticks, with subtypes; drum-kit subtype added Feb 2010). Pages `InputDevices_*.htm` describe each device. |
| Others | What's New Aug 2006, Sep 2006, Aug 2007 | Force feedback for the wireless racing wheel (preview Aug 2006, sample ForceFeedback). `XSim` (library `xsim`) simulates a controller from code for testing. Mouse access is a debug-channel feature only. Kinect (NUI) arrived in 2010 (libraries `nuiapi`, `nuispeech`, `nuihandles`, `st`). |

### 2.5 Storage and content

| Topic | Page | Facts |
|---|---|---|
| File systems | `Kernel_File_Systems.htm` | Three: the game disc file system (GDFX: read-only, names to 255 characters, files under 4 GB, 2 KB clusters), FATX on the hard drive (42-character names, 240-character paths, 4,096 files per directory, 4 KB to 64 KB clusters), and STFS (the signed, transacted package system: 40-character names, up to 65,534 files, 4 KB clusters, file size up to 4 GB minus 4,096 bytes). Hard-drive writes are not delayed (no lazy writes). Scatter/gather reads exist (`ReadFileScatter`). |
| Content packages | `XContentCreateEx.htm`, `XContentCreate` family, `Kernel_File_Systems.htm` | Saves and downloadable content are STFS packages opened with `XContentCreate(Ex)`: a title picks a device with `XShowDeviceSelectorUI`, fills `XCONTENT_DATA` (device ID, display name, file name, content type), names a drive (root name), and later reads and writes through normal file I/O on that drive. User index 0 to 3. Result `XCONTENT_CREATED_NEW` or `XCONTENT_OPENED_EXISTING`. Each package has a file cache from the title heap (at least 20 KB). `XContentFlush` reclaims space (Aug 2005). Content is found with `XContentCreateEnumerator` / `XEnumerate`. `XContentLaunchImageFromFile` starts an executable from a package (May 2011). |
| Cache drive | `XMountUtilityDrive.htm`, `Performance_Issues_of_the_Xbox_360_Hard_Drive_Cache.htm`, `XFlushUtilityDrive.htm` | `XMountUtilityDrive` mounts a 2 GB cache partition as drive `cache:`. There are two cache partitions and the oldest is reused by the next title. A title that depends on cache data must handle it being empty. |
| Disc caching | `game_disc_caching.htm`, `XFileCacheInit.htm` | Optional copying of disc files to the hard drive while playing (Dec 2006). |
| USB and unified storage | `developing_with_xbox_360_unified_storage.htm`, `usb_storage_device_support_on_Xbox_360.htm` | Memory units, hard drives and USB sticks all appear as devices (USB support, Feb 2010). |
| Compression | `atoc_compression.htm` | `XMemCompress` / `XMemDecompress` (LZX, with a stream form, June 2007) and a PC-side `xbcompress.exe`; the game-data files are often LZX. |
| Executables | `dev_overview_files.htm`, `atoc_dev_imagexex.htm`, `atoc_xbes.htm`, sample XEXResource | The executable format is XEX, made by the linker via `ImageXEX`; the linker also writes an `.xdb` symbol file (a reduced PDB, for certification). A title's entry is `default.xex`. Resources can be embedded in XEX sections. Internals of the XEX header and compression were not found in the pages read; our own notes on the header's library records are in `XBOX360_BUILD_VERSIONS.md`. |
| Packaging and update | `Title_Updates_on_Xbox_360.htm` | The console compares the title version with the Live service; a title update is a differential patch applied to the executable in memory at launch. Updates are authored in XLAST. |

### 2.6 System services a title calls at boot

| Topic | Page | Facts |
|---|---|---|
| Notifications | `system_overview_notifications.htm`, `XNotifyCreateListener.htm`, `XNotify_IDs.htm` | A title calls `XNotifyCreateListener` with a category mask (`XNOTIFY_SYSTEM`, `XNOTIFY_LIVE`, `XNOTIFY_ALL` and so on), then polls `XNotifyGetNext` each frame. Names in the system set: `XN_SYS_UI` (system UI shown or hidden: pause the game), `XN_SYS_SIGNINCHANGED`, `XN_SYS_STORAGEDEVICESCHANGED`, `XN_SYS_PROFILESETTINGCHANGED`, `XN_SYS_MUTELISTCHANGED`, `XN_SYS_INPUTDEVICESCHANGED`, `XN_SYS_INPUTDEVICECONFIGCHANGED`, `XN_SYS_PLAYTIMERNOTICE`, `XN_SYS_AVATARCHANGED`, `XN_SYS_DEVICEREMAP`, `XN_SYS_AUDIOLATENCYCHANGED`, `XN_SYS_INPUTACTIVITYCHANGED` and the NUI ones. Live: `XN_LIVE_CONNECTIONCHANGED`, `XN_LIVE_INVITE_ACCEPTED`, `XN_LIVE_LINK_STATE_CHANGED`, `XN_LIVE_CONTENT_INSTALLED`, `XN_LIVE_MEMBERSHIP_PURCHASED`, `XN_LIVE_PRESENCE_CHANGED`. Friends: `XN_FRIENDS_PRESENCE_CHANGED`, `_FRIEND_ADDED`, `_FRIEND_REMOVED`. Others: `XN_CUSTOM_ACTIONPRESSED`, `XN_CUSTOM_GAMERCARD`, `XN_XMP_STATECHANGED`, `XN_XMP_PLAYBACKBEHAVIORCHANGED`, `XN_XMP_PLAYBACKCONTROLLERCHANGED`, `XN_PARTY_MEMBERS_CHANGED`. |
| Sign-in | `XNotify_IDs.htm`, `XUserGetSigninState.htm`, `XEnableGuestSignin.htm` | After `XN_SYS_SIGNINCHANGED`, ignore its value except as a bit mask of valid players (bit 0 is user 0) and call `XUserGetSigninState` and `XUserGetXUID` to learn the current state, because state may have changed again. Guests are handled by the system (since May 2005). A stub that reports "player 0 signed in, offline" and ignores the rest is the minimal answer. |
| Profile and achievements | `gamer_profile_tech_notes.htm`, `achievements_best_practices.htm`, `atoc_profiles_reference.htm` | Achievements, contexts, properties and rich presence are declared in an XLAST project (exported as a `.spa` file the title carries); the title writes them (`XUserWriteAchievements`, profile settings `XUserReadProfileSettings`). A PC port can accept these calls and keep a local list. |
| Guide and UI | `user_guide_overview.htm`, `profiles_display_information_overview.htm`, `system_resource_reservation.htm` | The Guide is always available and reserves part of the system's memory, CPU, GPU and network; titles call the `XShow...UI` family (device selector, sign-in, marketplace, message box). Each call is asynchronous (`XOVERLAPPED`, `XGetOverlappedResult`, see `live_asynchronous.htm`). |
| Launch and region | `XGetLanguage.htm`, `XGetGameRegion.htm`, sample LaunchData | `XGetLanguage` and `XGetGameRegion` return the language and region a title localises on; `XGetLaunchData` / `XSetLaunchData` / `XLaunchNewImage` pass data between executables. |
| Live and multiplayer | `atoc_live.htm` branch | Sessions, matchmaking, TrueSkill, statistics and leaderboards, party, friends, presence, marketplace and in-game store, avatars. The networking stack: XNet (a Winsock-like layer with secure addressing), XRNM (peer messaging, approved Feb 2007), QNet (session layer, approved June 2007). A port can mock Live as offline. |

### 2.7 Kernel, threads, memory and timing

| Topic | Page | Facts |
|---|---|---|
| Virtual memory | `Kernel_Memory_Overview.htm` | 32-bit addresses, 4 GB space; the 512 MB of RAM is mapped in 4 KB or 64 KB pages; there is no demand paging. Most virtual allocations land in the lower 2 GB; thread stacks and physical allocations in the upper 2 GB. Since August 2005 the main heap (`HeapAlloc`, `malloc`, `new`) uses 64 KB pages. |
| Physical memory | `XPhysicalAlloc.htm`, `D3DPhysicalAlloc.htm`, `XEnableSmallPagesOverride.htm`, `xbox_360_memory_page_sizes.htm` | `XPhysicalAlloc(size, physicalAddress, alignment, protect)` returns contiguous memory the GPU can see, with `PAGE_NOCACHE` or `PAGE_WRITECOMBINE`. `MEM_LARGE_PAGES` (64 KB) is used for large pages; `XEnableSmallPagesOverride` turns all large-page allocations into 4 KB for diagnosis. Each core's address translation cache holds 64 entries of 4 KB. |
| Write-combined memory | `Kernel_Write_Combined.htm` | Writes bypass the caches; reads cost about 610 cycles; some instructions (`dcbz128`, `lvlx`, `lvrx`, `stvlx`, `stvrx`) fault on it. |
| Threads | `Kernel_Threads_Synchronization_and_Scheduling.htm`, `atoc_threads.htm`, `intro_multithread_programming.htm`, `coding_for_multiple_cores.htm` | Preemptive scheduling, about a 20 ms slice, six hardware threads. Default stack 64 KB (minimum 12 KB). A title places threads on hardware threads with `XSetThreadProcessor`; most of the Win32 thread and synchronisation calls exist. Lock-free helpers (`XMCore`, library `xmcore`, August 2007) and new Interlocked Acquire and Release forms (Jul 2006) exist; see `lockless_programming.htm`. |
| Time | `atoc_time.htm` | The usual timer and tick functions. A frame is driven by the swap, not by a display timer. |
| Structured exceptions and errors | `atoc_seh.htm`, `error_codes.htm` | Win32-style exceptions and error codes. |

### 2.8 CPU, compiler and linker

| Topic | Page | Facts |
|---|---|---|
| CPU model | `xenon_cpu_overview.htm`, `xenon_cpu_pipelines.htm`, `xbox_360_cpu_best_practices.htm`, `PowerPC Instructions` branch, ppc_pem.pdf | PowerPC, big-endian, in-order, two hardware threads per core, no out-of-order. Instruction and pipeline detail is in the PowerPC manual PDF of the older kits and the pipeline white paper. A dot-product instruction exists. The tool `PipelineData\*.txt` in the installers (not kept) described stalls. |
| VMX128 | `atoc_ov_vmx128.htm`, `vmx128_new_instructions.htm`, `vmx128_instruction_summary.htm`, altivec_pem.pdf | AltiVec with 128 vector registers (the extended ones are what the compiler uses for `__vector4`). The Xbox math library (`XMVECTOR`, `XMMATRIX`, later XNAMath 2.x) wraps the instructions. `/QVMXRESERVE` reserves registers VR64 to VR95. |
| Alignment | `xenon_cpu_data_alignment.htm` | Misaligned floats or doubles raise an alignment interrupt (a crash). Integers are forgiven in cached memory, but crossing a 32-byte line costs 40 to 60 cycles through microcode. Unaligned access to uncached or write-combined memory crashes whatever the type. VMX loads and stores ignore the low four address bits. |
| Load-hit-store and caches | `xenon_cpu_caches.htm`, `atoc_CPU_cache_overviews.htm`, PIX white papers | A store followed soon by a load of the same address stalls the pipe (the manual names it load-hit-store); PIX reports it per source line (Aug 2006). |
| Compiler | `xenon_compiler_technology.htm`, What's New pages | The compiler front end is Visual C++'s and was moved forward over time (about Visual Studio 2005 in Feb 2006, Visual Studio 2008 in Nov 2008, then 2010 in Nov 2010); the back end derives from the old Visual C++ 4.2 Macintosh cross-compiler and was extended in-house. Executables run about 20 percent bigger than x86. Exact `cl` version numbers per kit are not in the manuals; `XBOX360_BUILD_VERSIONS.md` records them from game symbol files (14.00.2909 and neighbours). |
| Calling convention | `atoc_ov_callingstandard.htm` | The PowerPC calling standard and register use. |
| Libraries and variants | `xbox360_build_profiling_best_practices.htm` | Each runtime library comes in plain, `d` (debug), `i` (instrumented for profiling) and `ltcg` flavours: for example `d3d9`, `d3d9d`, `d3d9i`, `d3d9ltcg`, `xapilib`, `xapilibd`, `xapilibi`. Profile builds use the `i` libraries; retail builds use the plain or LTCG ones. C runtime: `libcmt`, `libcmtd`, `libcpmt`, `libcpmtd`, `nothrownew`. |
| Build switches | `xbox360_build_profiling_best_practices.htm`, What's New | Link-time code generation (LTCG) for retail; `/opt:noicf` for profiling and `/opt:icf`, `/opt:ref` for release (so identical functions are merged in retail, which hides function boundaries); `/Ot` (fast code) over `/Os`; PGO is described as fragile and PGOLite (a link-order tool, Aug 2007) is the recommended replacement; `/AutoDEF` for export files (Oct 2006); `__declspec(passinreg)` (Oct 2006). A new compiler in April 2007 made LTCG links at least twice as fast; February 2011 shipped a compiler preview that writes PDBs for optimised code. |

## 3. Version history: dating a game by what it links

The library names below are the file names found in each kit's `lib\xbox` folder (already held in the project) and are the best clue to date a game; the What's New pages explain the change. The library files exist in plain, `d`, `i` and `ltcg` variants unless noted. The full per-kit library sets are in `docs/references/xdk/kit_libraries.tsv`.

### 3.1 Library appearance and removal by kit

| Kit | Release | Appears or changes |
|---|---|---|
| 2099.11 | Aug 2005 | First final-hardware kit. Libraries: `xapilib`, `xboxkrnl`, `d3d9`, `d3dx9`, `xgraphics`, `xaudio`, `xact`, `xhv`, `xmedia`, `x3daudio`, `xnet`, `xonline`, `xmp`, `xcam`, XUI (`xuirun`, `xuirender`, `xuivideo`), `libcmt`, `libcpmt`, `libpmcpb`, `tracerecording`, `vcomp`, `xbdm`. Also `xapi`, `xsv` (gone from the next kit). STFS and `XContentFlush` appear. |
| 2417.4 | Nov 2005 | `xhvpv` (preview high-quality voice). System update package required on discs that use this release or later. |
| 2638 | Mar 2006 | `xuihtml`. Precompiled command buffers; asynchronous XMP. |
| 2920 | May 2006 | `xcampv` (camera preview). XMA2 file format; HLSL attributes; Xbox Live server platform (XLSP). |
| 3215.1 | Jun 2006 | `xime` (Japanese input method), `xuirenderltcg`, `xuirunltcg`, `ffpreview`. Visual Studio 2005 fully supported; old shader back end deprecated. |
| 3424 | Jul 2006 | `d3d9ltcgi`, `d3dx9i`, `multidisc`. New Interlocked Acquire and Release forms; automatic z-prepass shaders. |
| 3529 | Aug 2006 | `xffb` (force feedback), `nothrownew`. PDFs dropped from the docs. `XGSetTextureHeaderPair`, `XGGetTextureLayout`, camera motion engine. |
| 4025 | Sep 2006 | `xapiprevlib`, `xonlineprev`, `xnetprev` (preview of the fall system update: marketplace in game, consumables, session host migration). `SetViewportF`. |
| 4314 | Oct 2006 | `xapiprevlib` still. `/AutoDEF`, `XbMovie` capture, `[ifAny]` and `[ifAll]` HLSL attributes. |
| 4929 | Dec 2006 | `xrnm` (peer messaging, preview). Disc file caching, `XMemCompress` API, D3D10-style HLSL subset. The `*prev` libraries are gone. |
| 6534.4 | Nov 2007 | A large step (102 libraries): `xaudio2`, `xact3`, `xhv2`, `xmedia2`, `xmcore`, `xsim`, `xapobase`, `qnet` (still beta), `xmassiveadclient`. Note kit 4929 to 6534.4 skips the Feb, Apr, Jun and Aug 2007 builds (5426, 5632, 6132 and 6274 per the retirement notes). |
| 6995 | Mar 2008 | Approved XAudio2, XACT3, XHV2, XMV2; xWMA decoding; asynchronous GPU resource locks; updated compiler (conditional trap intrinsics, better VMX allocation); `nuiapi` is not yet present. |
| 7645 | Jun 2008 | `qnetxaudio2`, `xapofx`. Last kit with `xaudio`, `xact`, `xhv`, `xmedia`, `qnet`. Shader debug-print in HLSL. |
| 11164.3 | Feb 2010 | Between 7645 and this kit the builds 7776 (Aug 2008), 7978 (Nov 2008, Visual Studio 2008, XInput2, avatars, play from hard drive), 8276 (Mar 2009) and the June 2009 release are not held. New libraries: `xinput2`, `xinputremap`, `xmic`, `xparty`, `xmahal`, `xavatar`, `xavatartp`, `nuiapi`, `nuispeech`, `st`, `stltcg`. `xaudio` is gone (removed June 2009). Visual Studio 2005 no longer supported. USB storage. |
| 20353 | Nov 2010 | `nuihandles`, `xwmadecode`, `xstudio`, `xavatar2` (Avatars version 2) with `xavatarlegacy`, `xadvertising`. The Feb 2010 `xavatar` and `xavatartp` are gone. Visual Studio 2010 preview, a compiler based on Visual C++ 2010, faster sampler-state calls, `QueryPerfCounters` inside tiling brackets. Kinect libraries approved from July 2010. |
| 20764.6 | Jun 2011 (what's new is titled June 2011, built July 2011) | `nuiaudio`, `nuiapi_preview`, `st_preview`, `xsocialpost`. In-game advertising removed (`xadvertising` and `xmassiveadclient` gone). Stereoscopic 3D, `IDirect3DOcclusionQueryBatch9`, multithreaded XAudio2, Game Add-On licence tool, NUIWave. |

### 3.2 Release-by-release notes (from the "What's New" pages; builds are from the retirement notes)

Builds known only from these notes (kits not held): 2732 (Apr 2006), 4802 (an Oct 2006 branch), 5426 (Feb 2007), 5632 (Apr 2007), 6132 (Jun 2007), 6274 (Aug 2007), 7776 (Aug 2008), 7978 (Nov 2008), 8276 (Mar 2009). The Sep 2006 page calls build 3529 "June 2006", but the Dec 2006 page and the sequence of kits make 3529 the August 2006 release; treat that one note as a slip in the manual.

- **May 2005 (alpha kit, in the 2099.11 help):** all 512 MB usable; guide extensibility; Live guests; the XMA encoding library; the math library revised for VMX128; saved-game cross-device enumeration.
- **Jun 2005:** compiler now emits VMX128 native code; new HLSL back end; Dolby Digital 5.1 over S/PDIF.
- **Jul 2005:** inline microcode in HLSL; video scaling set up in `CreateDevice`; XMA streaming; XMP changes (`XMPCaptureOutput` added, `XMPCreateSongEnumerator` removed, `XMPCreatePlaylist` changed to a title playlist form).
- **Aug 2005 (2099.11):** final hardware; library set approved for retail; USB DVD emulation; the secure transacted file system; new render states (`D3DRS_PRESENTINTERVAL`, `D3DRS_PRESENTIMMEDIATE`, discard band); `XAudioGetSpeakerConfig`; the heap moved to 64 KB pages; `XLockL2`; gamer pictures.
- **Oct 2005:** XMV video player performance more than doubled.
- **Nov 2005 (2417.4):** a system update package must be on any game disc made with this kit or later; XMV returns i420 data and uses `XMemAlloc`; `XHVPV.LIB` voice preview.
- **Feb 2006:** compiler brought up to Visual Studio 2005 level; `/QVMXRESERVE`; a hardware abstraction layer for XMA; XUI HTML.
- **Mar 2006 (2638):** precompiled command buffers; `/Xmaxtempreg` shader switch; `SetFrequencyScale` in XAudio.
- **Apr 2006 (2732):** Visual Studio 2005 preview support; predicated tiling with fewer z-prepass costs; custom XUI renderer.
- **May 2006 (2920):** XMA2; HLSL attributes; constant-table splitting; XLSP; web services for stats and friends.
- **Jun 2006 (3215.1):** spring system update (2858); XIME; `[reduceTempRegUsage]`; XACT uses XMA2.
- **Jul 2006 (3424):** new Interlocked functions; auto z-only shaders; CPU trace cache simulation in PIX.
- **Aug 2006 (3529):** interleaved texture headers, layout queries, faster clears, predicated shader loads; force-feedback preview.
- **Sep 2006 (4025):** fall system update preview; the X3DAudio zero-centre flag; `SetViewportF`.
- **Oct 2006 (4314 and 4802):** 1080p preview; `XACTCreateEngine` multiple instances; `/AutoDEF`.
- **Dec 2006 (4929):** XRNM preview; game-disc caching; compression API; XPS threading; D3D10 HLSL subset; Korean and Traditional Chinese IME.
- **Feb 2007 (5426):** pre-release development consoles unsupported; XRNM approved; QNet preview; HLSL pixel-input modifiers.
- **Apr 2007 (5632):** new compiler (LTCG links twice as fast, better float compares); `XMemCpyStreaming`; MCT texture compression.
- **Jun 2007 (6132):** Service Pack 1 for Visual Studio 2005 required; QNet approved; `setjmp` preserves VMX registers; `XMemCompressStream`.
- **Aug 2007 (6274):** XAudio2 beta 1; `XMCore`; `XSim`; in-game advertising libraries.
- **Nov 2007 (6534.4):** XAudio2 improvements; XACT3, XHV2 and XMV2 beta; PGOLite; compiler update; faster cache partitions (`XMountUtilityDrive`).
- **Mar 2008 (6995):** XAudio2 family approved; xWMA; async GPU locks; updated compiler.
- **Jun 2008 (7645):** shader debug print; QNet with XAudio2; xAPO effects (`XAPOFX`).
- **Aug 2008 (7776):** notch filter in XAudio2, echo effect in XAPOFX.
- **Nov 2008 (7978):** avatars, play from hard drive, XInput2, XMic; Visual Studio 2008 compiler; XAudio deprecated; 64-bit PC-side graphics libraries.
- **Mar 2009 (8276):** new game-disc authoring tools; avatar library improvements; the 720p and anti-aliasing certification rules retired.
- **Jun 2009:** XAudio removed; avatar props and awards; XIME as a loadable module; XNA Math strict mode.
- **Feb 2010 (11164.3):** compiler updated with draft C++0x parts; Visual Studio 2005 dropped; USB storage; Kinect; mute list functions (`XUserMuteListSetState`, `XUserMuteListQuery`); XNAMath 2.02.
- **Mar 2010 and May 2010:** Kinect tech previews with all libraries unapproved.
- **Jun 2010:** wide-band voice codec for XHV; ZTC texture codec; compiler preview conditionally approved; `xWMADecode.lib`.
- **Jul 2010:** Kinect libraries approved.
- **Sep 2010:** memory hashing routines; command buffers can be built on one thread and inserted from another.
- **Nov 2010 (20353):** Visual Studio 2010 preview; compiler based on Visual C++ 2010; `D3DPERFQUERY_PREDICATE`; fast sampler-state setting.
- **Feb 2011:** compiler technical preview (a second compiler and linker in `TechPreview\Feb11Compiler`, not kept); debugging of optimised code via PDB; XMP library additions; stereoscopic 3D; multithreaded XAudio2.
- **May 2011 and Jun 2011 (20764.6):** `XContentLaunchImageFromFile`, `XUserGetAgeGroup`, NUIAudio, `XAudio2::SetMusicVoice`, lower Kinect speech cost.

## 4. What was not readable or not found

- The `.hxs` files (Microsoft Help 2 format) cannot be opened by 7-Zip. Their content is the same as the `.chm` in the same folder, which opens fine; no information is lost.
- The `.chi` files are index caches for the `.chm`; they are kept but hold no pages.
- The Help Viewer packages (`gpdoc_*.cab`, `helpcontentsetup.msha`, kits 20353 and 20764.6) were not opened; they repeat the `.chm`.
- The PowerPC and AltiVec PDFs (kits 2099.11 to 3424) and the avatar Word documents were extracted but not read for this note.
- The Japanese-folder copies (`doc\1041`) were not read; the sizes differ from English in the older kits (so they are translated) and match from 20353 on.
- Not found in the pages read: the byte order and swizzle details of vertex and texture data, the XEX header and compression format, and the C compiler version number of each kit. The manuals do not publish the compiler's `_MSC_VER` for the Xbox 360 target.
- Release notes for each kit exist only on a web site the stubs point to; they were not in the installers.
- The What's New pages were read through a keyword filter (audio, graphics, storage, network, compiler, library and system topics); tools-only items (PIX, XUI designer, XbPerfView) were skipped, so the history above is not exhaustive.
- Not extracted by design (the project does not hold them): samples' source, tools (`bin`), redistributables, art packs, the Feb 2011 compiler preview, Visual Studio integration. See the report that went with this note for sizes.
