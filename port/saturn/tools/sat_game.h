/* sat_game.h for sat_gpu_replay.exe alone: the replay draws a pack with no game, so it has no game's values (a game's
 * own sat_game.h comes from port/tools/gen_saturn.py; SAT_GROUND_SHADOW_PMOD among them stays undefined here).
 *
 * Nearest existing: the generated sat_game.h of each game - this exe links no game. */
#ifndef SAT_GAME_H
#define SAT_GAME_H
#define SAT_GAME_NAME "GPU pack replay"
#define SAT_FRAME_HZ 60u
#endif
