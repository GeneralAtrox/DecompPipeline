/* The SCSP's parts that share state: the register file and sound RAM (sat_scsp.c), the 32 voices and their mix
 * (sat_scsp_mix.c), and the wave out (sat_audio.c). */
#ifndef SAT_SCSP_H
#define SAT_SCSP_H
#include "sat.h"

#define SAT_SCSP_RATE 44100u

/* the register file, as the 68K and the SH-2 both see it: big-endian bytes at offsets 0..0xfff */
extern u8 sat_scsp_regs[0x1000];
extern u8 sat_sound_ram_bytes[0x80000];

/* the voices: a write to a slot register (offset < 0x400), the key-on strobe, and one output sample of all voices */
void sat_mix_slot_written(u32 reg);
void sat_mix_keyex(void);
void sat_mix_sample(s32 *left, s32 *right);
void sat_mix_block(s16 *out, u32 n); /* n (at most 16) samples, the same as n of sat_mix_sample, made a voice at a time */
void sat_mix_reset(void);
u32 sat_mix_active(void);
u32 sat_mix_call_address(u32 slot); /* CA: the 4096-sample page a voice is reading, 0..15 */

/* sat_scsp.c: waits for a frame of sound running on the sound thread (and sends its samples out); every kit entry that
 * reads or changes the sound side from the SH-2's thread calls it first. Nothing to wait for: returns at once. */
void sat_scsp_sync(void);

/* the sound out */
void sat_audio_enable(int on);
void sat_audio_wav(const char *path);
void sat_audio_snap(void); /* the blank's fast forward and black screen state, for the next frame of samples pushed */
void sat_audio_push(const s16 *stereo, u32 frames);
u32 sat_audio_ahead(void); /* sat_audio.c: frames of sound queued past the margin and a video frame (a real-clock replay waits them out) */
int sat_audio_silent(void); /* sat_audio.c: the last frame of mixed sound was all zero */
void sat_audio_fade(s16 *out, const s16 *in, u32 frames, int up); /* sat_audio.c: a frame faded in (up) or out (fast forward) */
void sat_audio_close(void);

#endif
