# No tests: the triage of every test file (2026-11-25)

The user (2026-11-25): "I don't want test cases, they are a waste of time and tech debt. We make games, not enterprise software." Each file is CHECK (the fault it guards became a check built into a tool), COVERED (the judge or a replay on a game proves it anyway) or UNSURE (kept, with the reason).

Before: 405 files, 3059 test functions, 76125 lines. After: 17 files, 155 test functions, 4681 lines.

| Group | Files | Tests | CHECK | COVERED | UNSURE |
|---|---|---|---|---|---|
| policy and lint | 16 | 136 | 7 | 9 | 0 |
| port kit and runtime | 104 | 591 | 3 | 101 | 0 |
| translator, oracle and judge | 152 | 890 | 9 | 128 | 15 |
| pipeline tools | 84 | 869 | 0 | 84 | 0 |
| readable stage | 49 | 573 | 0 | 47 | 2 |
| **all** | 405 | 3059 | 19 | 369 | 17 |

Support files deleted with them: `tests/autoload_test.c`, `tests/data/gc_fixture_zstd.rvz`, `tests/data/gc_zstd_frames.zst`, `tests/data/x360_vmx_p1_plants.json`, `tests/dc_gdi_test.c`, `tests/dc_state_test.c`, `tests/fails_before_waived.txt`, `tests/fixtures/native_game/five_section_1469f100e.json`, `tests/fixtures/native_game/five_section_1469f100e.ptrec`, `tests/fixtures/native_game/native_dummy.c`, `tests/fixtures/native_game/port_config.h`, `tests/fixtures/pvr_twiddle_reference.c`, `tests/gc_ppc_ref.py`, `tests/java/SaturnStub.java`, `tests/java/TcAlignDropStub.java`, `tests/java/TcAlignStub.java`, `tests/java/TcBankStub.java`, `tests/java/TcBoundStub.java`, `tests/java/TcBudgetStub.java`, `tests/java/TcCatalogStub.java`, `tests/java/TcDirsStub.java`, `tests/java/TcFpscrStub.java`, `tests/java/TcFrameStub.java`, `tests/java/TcGcCallsStub.java`, `tests/java/TcGcFrameSnapStub.java`, `tests/java/TcGcHintRetStub.java`, `tests/java/TcGcRepairStub.java`, `tests/java/TcGcRetPtrStub.java`, `tests/java/TcGcSwitchBodyStub.java`, `tests/java/TcGcSwitchHitsStub.java`, `tests/java/TcGcSwitchPassStub.java`, `tests/java/TcHwStub.java`, `tests/java/TcOutStub.java`, `tests/java/TcP4Stub.java`, `tests/java/TcRegHintStub.java`, `tests/java/TcRetFnStub.java`, `tests/java/TcSatGbrStub.java`, `tests/java/TcSeedxStub.java`, `tests/java/TcSrStub.java`, `tests/java/TcStrictStub.java`, `tests/java/TcTextStub.java`, `tests/java/TcTflagStub.java`, `tests/java/TcVmxGateStub.java`, `tests/java/TcVmxP1Stub.java`, `tests/java/TcVmxP2Stub.java`, `tests/java/X360ExitStub.java`, `tests/java/X360OracleStub.java`, `tests/java/X360PtrSeedStub.java`, `tests/java/X360Stub.java`, `tests/java/X360TrackStub.java`, `tests/kbm_game_test.c`, `tests/kbm_test.c`, `tests/netplay_check.c`, `tests/pvr_parts_driver.py`, `tests/sat_bios_test.c`, `tests/sat_bup_test.c`, `tests/sat_cd_play_test.c`, `tests/sat_dmac_test.c`, `tests/sat_ground_shadows_test.c`, `tests/sat_image_test.c`, `tests/sat_inb_test.c`, `tests/sat_input_test.c`, `tests/sat_interp_test.c`, `tests/sat_m68k_test.c`, `tests/sat_part_test.c`, `tests/sat_save_dir_test.c`, `tests/sat_scsp_mix_test.c`, `tests/sat_scsp_thread_test.c`, `tests/sat_scsp_timer_test.c`, `tests/sat_smpc_test.c`, `tests/sat_task_test.c`, `tests/sat_text_test.c`, `tests/sat_text_v2_test.c`, `tests/sat_vdp2_rot_test.c`, `tests/sat_vdp_fb_test.c`, `tests/save_state_test.c`, `tests/show_count_test.c`, `tests/sizes_over_400.txt`.

Support files kept: `tests/goldens_provenance.json`, `tests/java/TcEstimateStub.java`, `tests/java/TcFiprStub.java`, `tests/java/TcFixupsStub.java`, `tests/java/TcFmacStub.java`, `tests/java/TcFscaStub.java`, `tests/java/TcNaNStub.java`, `tests/java/TcPairedStub.java`, `tests/java/TcShiftStub.java`, `tests/java/TcTailStub.java`, `tests/java/TcTrackBitsStub.java`, `tests/java/TcTrackPathStub.java`, `tests/java/TcTrackPpcBankStub.java`, `tests/java/TcTrackPpcBitsStub.java`, `tests/java/TcTrackSh2Stub.java`, `tests/java/TcTrackStub.java`, `tests/patterns.json`.

| File | Group | Tests | Decision | Why |
|---|---|---|---|---|
| `tests/test_batch26b.py` | policy and lint | 11 | CHECK | merge_check `path` (machine paths in tracked files, config.json machine keys null) |
| `tests/test_launcher_test.py` | policy and lint | 2 | CHECK | merge_check `kill` (no kill by image name anywhere in tracked code) |
| `tests/test_port_base.py` | policy and lint | 19 | CHECK | merge_check `drift` (port/tools/base_drift.py scan); its build/session cases COVERED by replays |
| `tests/test_sizes.py` | policy and lint | 5 | CHECK | merge_check `size` (tools/sizes.py over-cap scan; allow-list tools/merge_allow.txt) |
| `tests/test_tool_index.py` | policy and lint | 4 | CHECK | merge_check `index` (docstring, Nearest existing line, docs/TOOLS.md list; --write-index) |
| `tests/test_x360_port_forbidden.py` | policy and lint | 2 | CHECK | merge_check `x360hw` (its RULES moved there; export_names.py imports them from it) |
| `tests/test_menu_data.py` | port kit and runtime | 5 | CHECK | already built in: port/tools/play_keys.py refuses malformed menu_choices |
| `tests/test_port_kit.py` | port kit and runtime | 27 | CHECK | merge_check `game` (its game-material scan of port/); the kit build/run cases are COVERED by replays |
| `tests/test_check_audit.py` | translator, oracle and judge | 3 | CHECK | judge self-check (core/judge_selfcheck.py: a deliberately wrong function first, a PASS stops the run) |
| `tests/test_gate.py` | translator, oracle and judge | 3 | CHECK | already built in: core/gate.py check 4 (the watcher gate's broken control) |
| `tests/test_is5cab_refusals.py` | translator, oracle and judge | 4 | CHECK | already built in: tools/is5cab.py refuses those inputs itself |
| `tests/test_mutation_audit.py` | translator, oracle and judge | 10 | CHECK | judge self-check; tools/mutation_audit.py stays the deeper audit |
| `tests/test_replay_compare.py` | translator, oracle and judge | 9 | CHECK | already built in: port/tools/replay_compare.inputs_only refuses |
| `tests/test_strict_judge_exit.py` | translator, oracle and judge | 2 | CHECK | judge self-check (planted wrong answers the judge passed) |
| `tests/test_tx_edits.py` | translator, oracle and judge | 4 | CHECK | already built in: port/tools/tx_edits.py stops on a missing or doubled find |
| `tests/test_tx_entry_reads.py` | translator, oracle and judge | 7 | CHECK | already built in: sh4-translate refuses the unset register itself |
| `tests/test_x360_judge_jtplant.py` | translator, oracle and judge | 2 | CHECK | judge self-check (a plant that must FAIL) |
| `tests/test_batch21.py` | pipeline tools | 13 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_batch21_runs.py` | pipeline tools | 2 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_broker_fast_start.py` | pipeline tools | 8 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_build_prune.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_cache_ttl.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_cheat_names.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_checkout_state.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_compiler_identity.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_dashboard.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_divergence.py` | pipeline tools | 15 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_dp_judge_checkpoint.py` | pipeline tools | 2 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_finish_no_attempts.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_game_setup.py` | pipeline tools | 10 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gamecube_disc.py` | pipeline tools | 21 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gamecube_match.py` | pipeline tools | 11 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gamecube_rel.py` | pipeline tools | 20 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gc_ciso.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gc_seed.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gc_truth.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_gdrom_iso_tracks.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ghidra_broker.py` | pipeline tools | 44 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ghidra_identity.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ghidra_peak.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ghidra_server.py` | pipeline tools | 17 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_handover.py` | pipeline tools | 8 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_handover_noise.py` | pipeline tools | 8 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_harness_reuse.py` | pipeline tools | 20 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_hint_search.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_idle_prepare.py` | pipeline tools | 19 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_install_lang.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_joined.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_kill_cost.py` | pipeline tools | 8 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_land_smoke.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ledger_rows.py` | pipeline tools | 9 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ledger_truth.py` | pipeline tools | 1 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_locks_systems.py` | pipeline tools | 13 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_machine_size.py` | pipeline tools | 15 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_mid_entries.py` | pipeline tools | 9 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard.py` | pipeline tools | 7 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_fallback.py` | pipeline tools | 0 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_gaps.py` | pipeline tools | 34 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_gc.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_sat.py` | pipeline tools | 36 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_sync.py` | pipeline tools | 17 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_tool.py` | pipeline tools | 44 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_onboard_x360.py` | pipeline tools | 17 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_prefetch.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_prepare_list_resume.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_prepare_list_serve.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_prepare_list_stale.py` | pipeline tools | 2 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_readable_model.py` | pipeline tools | 8 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_records.py` | pipeline tools | 13 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_ref_fast.py` | pipeline tools | 12 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_regress_copies.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_regress_targets.py` | pipeline tools | 8 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_requeue_rejudge.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_restage.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_saturn_sh2.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_scope.py` | pipeline tools | 18 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_scope_runs.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_scorecard.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_scorecard_records.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_scorecard_runtime.py` | pipeline tools | 11 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_shared_prefix.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_stale_skips.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_verdict_memo.py` | pipeline tools | 18 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_warm_check.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_wave.py` | pipeline tools | 22 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_wave_game.py` | pipeline tools | 37 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_wave_game_stream.py` | pipeline tools | 7 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_worktree_prune.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_catfeed.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_hints.py` | pipeline tools | 12 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_scope_gate.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_scope_vmx.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_seedoffset.py` | pipeline tools | 5 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_seedx.py` | pipeline tools | 20 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_tails.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_x360_vote.py` | pipeline tools | 6 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_xb_join.py` | pipeline tools | 4 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_xbox360_ppc.py` | pipeline tools | 7 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_xbox360_scripts.py` | pipeline tools | 14 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_xmatch_prefer.py` | pipeline tools | 3 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_xmatch_ties.py` | pipeline tools | 2 | COVERED | tool behaviour: the tool runs on every real job and stops loudly when it breaks |
| `tests/test_autoonboard_reach.py` | policy and lint | 2 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_jobreg.py` | policy and lint | 18 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_launcher_check_script.py` | policy and lint | 3 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_port_contract.py` | policy and lint | 24 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_reach.py` | policy and lint | 15 | COVERED | a hygiene check whose fault shows the first time a tool runs |
| `tests/test_requirements.py` | policy and lint | 1 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_rtx_job_names.py` | policy and lint | 1 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_run_suite.py` | policy and lint | 2 | COVERED | about the suite or repo hygiene; a fault shows the first time the tool runs |
| `tests/test_test_rules.py` | policy and lint | 23 | CHECK | merge_check `landing` (a fix without a Fails-before: trailer, via tools/fails_before.problems) |
| `tests/test_type_sizes_cache.py` | policy and lint | 4 | COVERED | a hygiene check whose fault shows the first time a tool runs |
| `tests/test_aica_bank.py` | port kit and runtime | 13 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_arm7_native.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_arm7_scan.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_asan_landing.py` | port kit and runtime | 16 | CHECK | merge_check `landing` (a kit host-C change without an ASan: line, via tools/asan_landing.problems) |
| `tests/test_autoload.py` | port kit and runtime | 0 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_build_gc.py` | port kit and runtime | 19 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_dc_gdi_tracks.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_dc_state.py` | port kit and runtime | 0 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_dpimg.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_export_copy.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_fault_plant.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_file_menu.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_fn_values.py` | port kit and runtime | 8 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_game_log.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_game_o2.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_game_options.py` | port kit and runtime | 10 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_game_speed.py` | port kit and runtime | 13 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_gen_hw_alias.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_gen_port_fresh.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_gfx_aspect.py` | port kit and runtime | 7 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_host_libm.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_host_pace.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kbm.py` | port kit and runtime | 0 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_bu_game.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_buimage.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_diag.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_gdfs.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_guest_mirrors.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_kamui1_flip.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_kamui2.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_media.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_pad.py` | port kit and runtime | 7 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_small.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_kit_vmulcd.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_live_input.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_lockstep.py` | port kit and runtime | 20 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_lockstep_emu.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_motion_check.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_move_tables.py` | port kit and runtime | 8 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_net_inputs.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_net_link.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_netplay.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_overlay_native.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_overlay_slots.py` | port kit and runtime | 12 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_overlays.py` | port kit and runtime | 11 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pack_builds.py` | port kit and runtime | 10 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_part_draw.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_perf_late.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_perf_report.py` | port kit and runtime | 12 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_play_stats.py` | port kit and runtime | 8 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_arm7.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_audio.py` | port kit and runtime | 7 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_buttons.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_c.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_commit_stamp.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_coop.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_map.py` | port kit and runtime | 31 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_pad_assign.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_port_regress_filled.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_present_nowait.py` | port kit and runtime | 0 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_blend.py` | port kit and runtime | 12 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_decode_same.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_depth.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_modvol.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_pack.py` | port kit and runtime | 8 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_pack_bundled.py` | port kit and runtime | 9 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_pack_mips.py` | port kit and runtime | 7 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_palette.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_parts.py` | port kit and runtime | 15 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_shading.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_pvr_vram_dump.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_sat_perf.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_save_state.py` | port kit and runtime | 0 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_scene_dump_console.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_scene_dump_states.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_session_resume.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_show_count.py` | port kit and runtime | 0 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_sq_queue_only.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_ta_digest.py` | port kit and runtime | 10 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_tx_port.py` | port kit and runtime | 22 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_tx_stack.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_vram_init.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_vramread.py` | port kit and runtime | 10 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_window_place.py` | port kit and runtime | 9 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_work_counts.py` | port kit and runtime | 7 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_call_perf_hook.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_cb_delta.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_eh.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_hash_kept.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_kit_pool.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_mem_readable.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_native_82a03608.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_replay_race.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_replay_stream.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_setjmp.py` | port kit and runtime | 5 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_shader_bytecode.py` | port kit and runtime | 6 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_stencil.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_tex_fast.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_tex_gamma.py` | port kit and runtime | 4 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_thread_list.py` | port kit and runtime | 1 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_vconv.py` | port kit and runtime | 2 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_x360_vtx_rows.py` | port kit and runtime | 3 | COVERED | port behaviour: a replay of a game compared with the live build shows it |
| `tests/test_asm_module.py` | readable stage | 20 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch18.py` | readable stage | 11 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch19.py` | readable stage | 8 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch20.py` | readable stage | 27 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch22.py` | readable stage | 12 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch23.py` | readable stage | 27 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch24.py` | readable stage | 4 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch24_lean.py` | readable stage | 12 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch25_lean.py` | readable stage | 18 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch25a.py` | readable stage | 13 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch26.py` | readable stage | 11 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch27.py` | readable stage | 15 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch28.py` | readable stage | 3 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch29.py` | readable stage | 13 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch30.py` | readable stage | 13 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch31.py` | readable stage | 4 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_batch32.py` | readable stage | 40 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_branch_cov.py` | readable stage | 7 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_float_gaps.py` | readable stage | 9 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_global_infer.py` | readable stage | 9 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_headers.py` | readable stage | 14 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_helper_abi.py` | readable stage | 10 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_judge_window.py` | readable stage | 9 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_lean_cap.py` | readable stage | 3 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_mirror.py` | readable stage | 11 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_name_pass.py` | readable stage | 9 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_param_unread.py` | readable stage | 18 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_pch_c4505.py` | readable stage | 2 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_ptr_views.py` | readable stage | 6 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_raw_runs_cache.py` | readable stage | 6 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_rd_runner_reuse.py` | readable stage | 5 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_be.py` | readable stage | 18 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_ca.py` | readable stage | 6 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_jump_tables.py` | readable stage | 4 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_lint_final.py` | readable stage | 6 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_optin.py` | readable stage | 5 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_outrun_probe.py` | readable stage | 3 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_placement_note.py` | readable stage | 3 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_stack_arg_names.py` | readable stage | 2 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_stores.py` | readable stage | 12 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_readable_tx.py` | readable stage | 32 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_ret_width.py` | readable stage | 23 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_stack_overread.py` | readable stage | 11 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_stack_window.py` | readable stage | 11 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_stale_out.py` | readable stage | 7 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_unchecked_args.py` | readable stage | 8 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `tests/test_x360_readable.py` | readable stage | 19 | COVERED | readable C: the readable judge decides every attempt on real harnesses |
| `targets/xbox360_ppc/translator/tests/test_carry.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `targets/xbox360_ppc/translator/tests/test_compile_all.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `targets/xbox360_ppc/translator/tests/test_decode.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `targets/xbox360_ppc/translator/tests/test_registers.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `targets/xbox360_ppc/translator/tests/test_structure_speed.py` | translator, oracle and judge | 9 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `targets/xbox360_ppc/translator/tests/test_vmx.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_catalog_hw.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_dc_fpscr.py` | translator, oracle and judge | 12 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_dc_runtime_code.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_dc_sz_entry.py` | translator, oracle and judge | 10 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_dsflow_scan.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_fmac_lint.py` | translator, oracle and judge | 11 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_fsca_cache.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_fslot_scan.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gap_facts.py` | translator, oracle and judge | 10 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_behaviour.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_callfx.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_calls.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_fparam.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_hintret.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_io.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_lastf.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_paint.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_r11.py` | translator, oracle and judge | 10 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_rd_paint.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_recf1.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_refused_harness.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_retptr.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_savechain.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_stackp.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_switch_body.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_switch_hits.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_switch_pass.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_system.py` | translator, oracle and judge | 10 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_gc_thin.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_genretfn.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_hw_ops.py` | translator, oracle and judge | 16 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_junk_ram.py` | translator, oracle and judge | 28 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_junkout_scan.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_late_returns.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_mova_pool.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_nan_store.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_native_game.py` | translator, oracle and judge | 17 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_oracle_budget.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_oracle_limits.py` | translator, oracle and judge | 11 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_oracle_window.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_p4_window.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_prebuilt_runtime.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_prebuilt_runtime_rd.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_r14_live.py` | translator, oracle and judge | 13 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_raw_runner_reuse.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_reghint.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_regout.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_run_flag.py` | translator, oracle and judge | 12 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_run_flag_set.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_bios.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_bup.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_call_sites.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_callee_pops.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_cd_play.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_dmac.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_exit_regs.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_frame_bound.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_gbr.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_ground_shadows.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_inb.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_input.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_interp.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_launcher.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_m68k.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_odd_jump.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_part.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_rd_strict.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_scsp_mix.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_scsp_thread.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_scsp_timer.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_smpc.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_sr.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_task.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_text.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_vdp2_rot.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sat_vdp_fb.py` | translator, oracle and judge | 0 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_saturn_hw.py` | translator, oracle and judge | 13 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sh2_count_steps.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sh2_fixes.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sh2_tx.py` | translator, oracle and judge | 27 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sh4_align.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sh4_rt_align.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sh_paint.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_spin.py` | translator, oracle and judge | 15 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sq_callee.py` | translator, oracle and judge | 9 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sq_dce.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sq_fast.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sq_unaligned.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sr_sq.py` | translator, oracle and judge | 9 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_strict_judge.py` | translator, oracle and judge | 16 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_strict_runtime.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_sysarea.py` | translator, oracle and judge | 6 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_targeted_vectors.py` | translator, oracle and judge | 9 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_tflag.py` | translator, oracle and judge | 12 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_tflag_scan.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_tooling.py` | translator, oracle and judge | 15 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_translate_stage.py` | translator, oracle and judge | 22 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_tx_fix.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_ca32.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_codeptr.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_cr0_low_word.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_dead_after_table.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_f64_gpr.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_fences.py` | translator, oracle and judge | 5 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_fp_nan.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_judge_exit.py` | translator, oracle and judge | 9 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_judge_exit_oracle.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_judge_gaps.py` | translator, oracle and judge | 16 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_judge_seed.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_oracle_runs.py` | translator, oracle and judge | 7 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_other_result_copy.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_ptrseed.py` | translator, oracle and judge | 10 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_rd_strict.py` | translator, oracle and judge | 1 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_sigkind.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_table_in_code.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_vector_letters.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_vmx_gate.py` | translator, oracle and judge | 8 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_vmx_p1.py` | translator, oracle and judge | 3 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_x360_vmx_p2.py` | translator, oracle and judge | 4 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_xbox360_glue.py` | translator, oracle and judge | 12 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_xbox360_helpers.py` | translator, oracle and judge | 2 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_zeroread.py` | translator, oracle and judge | 9 | COVERED | translator/oracle behaviour: the judge decides every function on real harnesses, and a wrong translation is a FAIL there |
| `tests/test_retire.py` | readable stage | 19 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_sync.py` | readable stage | 15 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_dc_double.py` | translator, oracle and judge | 4 | UNSURE | kept: double precision (PR=1) in the oracle and translator against exact values; neither the judge nor a replay can see an answer-key error |
| `tests/test_fipr.py` | translator, oracle and judge | 8 | UNSURE | kept: the SH-4 oracle's FIPR/FTRV rounding against exact arithmetic; neither the judge nor a replay can see an answer-key error |
| `tests/test_fmac.py` | translator, oracle and judge | 6 | UNSURE | kept: the SH-4 oracle's FMAC rounding against exact arithmetic; neither the judge nor a replay can see an answer-key error |
| `tests/test_fsca_rm.py` | translator, oracle and judge | 10 | UNSURE | kept: the oracle's FSCA table under FPSCR.RM, every side; neither the judge nor a replay can see an answer-key error |
| `tests/test_gc_estimate.py` | translator, oracle and judge | 5 | UNSURE | kept: the GameCube oracle's fres/frsqrte against the 750CL's tables; neither the judge nor a replay can see an answer-key error |
| `tests/test_gc_exit_hw.py` | translator, oracle and judge | 16 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_gc_nan.py` | translator, oracle and judge | 4 | UNSURE | kept: the GameCube oracle's NaN results on Ghidra's FloatFormat; neither the judge nor a replay can see an answer-key error |
| `tests/test_gc_paired.py` | translator, oracle and judge | 4 | UNSURE | kept: the GameCube oracle's paired-single rules; neither the judge nor a replay can see an answer-key error |
| `tests/test_gc_r4_hw.py` | translator, oracle and judge | 6 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_gc_shift.py` | translator, oracle and judge | 2 | UNSURE | kept: the GameCube oracle's slw/srw results on Ghidra's p-code; neither the judge nor a replay can see an answer-key error |
| `tests/test_gc_single.py` | translator, oracle and judge | 2 | UNSURE | kept: the GameCube oracle's single-precision results; neither the judge nor a replay can see an answer-key error |
| `tests/test_own_translators.py` | translator, oracle and judge | 21 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_prepare_timing.py` | translator, oracle and judge | 7 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_tail.py` | translator, oracle and judge | 8 | UNSURE | kept unchanged: an UNSURE file imports from it |
| `tests/test_track.py` | translator, oracle and judge | 18 | UNSURE | kept: the judge's NaN-looking-word rule (judge holes 4 and 5) on three targets; neither the judge nor a replay can see an answer-key error |

## Merged onto master 377786d03 (2026-11-25)

Master gained these test files after the branch was cut (404f03491). None is an answer-key check, so each goes by the same criteria:

| File | Group | Tests | Decision | Why |
|---|---|---|---|---|
| `tests/test_nativiser.py` | pipeline tools | 22 | COVERED | the nativiser's copies are judged, and its build proven by one replay against the raw C build |
| `tests/test_nativiser_report.py` | pipeline tools | 7 | COVERED | tool behaviour: the report runs on every benchmark and stops loudly when it breaks |
| `tests/test_nativiser_threads.py` | pipeline tools | 7 | COVERED | tool behaviour: the report runs on every benchmark and stops loudly when it breaks |
| `tests/test_perf_split.py` | pipeline tools | 2 | COVERED | tool behaviour: the split runs on every benchmark and stops loudly when it breaks |

Master also modified five files this branch deleted (`tests/sat_interp_test.c`, `tests/test_play_stats.py`, `tests/test_raw_runner_reuse.py`, `tests/test_x360_call_perf_hook.py`, `tests/test_x360_thread_list.py`): none is kept, so the deletion stands.
