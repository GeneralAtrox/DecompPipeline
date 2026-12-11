/* Too Human's own XMA driver (xb_game.h, XB_XMA_WINDOW) drives the console's XMA decoder through registers, which the kit keeps as plain memory at
 * 0x7FEA0000. This is a decoder behind them: XMACreateContext hands out contexts from an array whose physical address is in register 0x1800, as on the
 * console, and a host thread consumes each context's input buffers and fills its output ring, a frame (512 samples) for each frame the packets hold: decoded
 * through xma_decoder.dll (decoded(), below), mono or stereo, or silence without the library (or, for a stereo voice, with a build too old for one). The game's voices then play out and end as they would. XB_XMA_SILENT=1 leaves every voice silent; XB_XMA_NONE=1 refuses every context.
 *
 * Nearest existing: xb_xma_dll.c, which decodes whole XACT waves for Mega Man 10; Too Human feeds the hardware's contexts itself, packet by packet.
 *
 * A context is 64 bytes, big-endian words (the layout Xenia documents, which the driver's set-up at 82a06534 matches: index = (physical - array) / 64):
 *   +0  input buffer 0 packets (bits 0..11), loop count (12..19), buffer 0 valid (20), buffer 1 valid (21), output blocks (22..26), output write offset (27..31)
 *   +4  input buffer 1 packets (0..11), loop subframes (12..19), decode blocks (20..23), padding (24..26), sample rate (27..28), stereo (29), output valid (31)
 *   +8  input read offset in bits (0..25), +12 loop start, +16 loop end (0..25) and current input buffer (31)
 *   +20 input buffer 0, +24 input buffer 1, +28 output buffer: physical addresses
 *   +36 output read offset (0..4)
 * The registers are not watched: two kicks written to one word before a look would leave one, so a context works whenever its output is valid and an
 * input buffer is, as the decoder does for an enabled one. The driver's busy test (82a06940 reads 0x1818) sees 0, never one of its contexts. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xb.h"
#include "xb_game.h"
#include "xb_xma_dll.h"

#ifdef XB_XMA_WINDOW
#define XMA_REGS 0x7FEA0000u
#define XMA_CONTEXTS 320u
#define PACKET_BYTES 2048u
#define BLOCK_BYTES 256u
#define INPUT_VALID (3u << 20)
#define LOOP_COUNT (255u << 12)
#define WRITE_OFFSET (31u << 27)
#define PADDING (7u << 24)
#define OUTPUT_VALID (1u << 31)
#define CURRENT_BUFFER (1u << 31)

static u32 s_array;                       /* guest address of context 0 */
static SRWLOCK s_lock = SRWLOCK_INIT;
static volatile LONG s_used[XMA_CONTEXTS];
static int s_silent;
static volatile LONG64 s_frames, s_buffers;
static volatile LONG64 s_merged, s_seeks;
static volatile LONG s_kinds[2][4];       /* voices that made a frame, by stereo and sample rate (24, 32, 44.1, 48 kHz), for the report */
static volatile LONG s_counted[XMA_CONTEXTS];

static u32 guest_of(u32 phys) { return phys + 0x20000000u; }   /* MmGetPhysicalAddress (import 190) is the address less the base */

/* Merge only decoder-owned fields. A guest seek or new padding value in a
 * shared field takes precedence. Retry the merge if the driver writes again. */
static void merge(u32 at, u32 was, u32 now, u32 owned, u32 shared)
{
    if (!((was ^ now) & (owned | shared))) return;
    volatile LONG *word = (volatile LONG *)(tc_base + at);
    u32 fresh = rd32(at);
    for (;;) {
        u32 mask = owned | (((fresh ^ was) & shared) ? 0u : shared);
        u32 value = (fresh & ~mask) | (now & mask);
        if (value == fresh) return;
        u32 prev = _byteswap_ulong((u32)InterlockedCompareExchange(word, (LONG)_byteswap_ulong(value), (LONG)_byteswap_ulong(fresh)));
        if (prev == fresh) {
            if (fresh != was) InterlockedIncrement64(&s_merged);
            return;
        }
        fresh = prev;
    }
}

/* The packet header and frame lengths determine the cursor. A DLL may leave its cursor in
 * padding once a frame has been decoded, especially when the next frame straddles a packet. */
#define PACKET_BITS (PACKET_BYTES * 8u)
#define OFFSET_MASK 0x3ffffffu
#define WINDOW 3u
typedef struct {
    void *dec;
    u32 n, pos, left;                      /* cached packets, next frame bit, frame starts left in packet 0 */
    u32 buf, addr, pkt, packet[WINDOW];      /* active guest buffer, next packet to copy, cached indices */
    u32 held;                              /* prefix copied from buffers we have already returned */
    u32 off, ch, rate, skip, first, last;
    int sync, audible;
    float pcm[512 * 2];                    /* a decoded frame can outlive a ring write */
    u8 win[WINDOW * PACKET_BYTES + 4u];     /* room for a lookahead header after a complete frame */
} Voice;
static Voice *s_voice;
static volatile LONG64 s_decoded, s_bad, s_resumed, s_loops;
static volatile LONG s_loop_seen;

typedef struct {
    u32 addr, blocks, wr, room, quantum;
} Output;

static int xma2(u32 h) { return (h >> 8 & 7u) == 1u; }

static u32 header(const u8 *p)
{
    return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3];
}

static u32 bit(const Voice *v, u32 at)
{
    return v->win[at / 8u] >> (7u - at % 8u) & 1u;
}

/* Zero means that more packet data is needed, ~0u means an invalid frame length. */
static u32 frame_end(const Voice *v, u32 pos)
{
    u32 at = pos, len = 0;
    for (u32 k = 0; k < 15u; k++, at++) {
        if (!(at % PACKET_BITS)) at += 32u;
        if (at >= v->n * PACKET_BITS) return 0;
        len = len << 1 | bit(v, at);
    }
    if (len < 15u || len == 0x7fffu) return ~0u;
    while (len > PACKET_BITS - pos % PACKET_BITS) {
        len -= PACKET_BITS - pos % PACKET_BITS;
        pos = (pos / PACKET_BITS + 1u) * PACKET_BITS + 32u;
    }
    return pos + len;
}

/* Copy the next packet for this stream. Return an exhausted guest buffer even if its
 * last packet is still needed: the producer may wait for this before queuing more. */
static int append(Voice *v, u32 c, u32 *d0, u32 d1, int keep_buffer)
{
    if (!(*d0 & INPUT_VALID)) return 0;
    if (!(*d0 >> (20u + v->buf) & 1u)) v->buf ^= 1u;
    for (u32 k = 0; k < 2u; k++) {
        u32 valid = 1u << (20u + v->buf), count = (v->buf ? d1 : *d0) & 0xfffu;
        if (!(*d0 & valid)) return 0;
        u32 buf = v->buf, pkt = v->pkt;
        if (keep_buffer && pkt >= count) {
            /* A loop-end frame can borrow its tail from the next slot, but the
             * slot containing the loop must stay valid for the jump. */
            buf ^= 1u;
            pkt -= count;
            if (!(*d0 >> (20u + buf) & 1u) || pkt >= ((buf ? d1 : *d0) & 0xfffu)) return 0;
            count = pkt + 1u;
        }
        if (pkt < count) {
            u8 *p = v->win + v->n * PACKET_BYTES;
            u32 addr = rd32(c + (buf ? 24u : 20u));
            memcpy(p, tc_base + guest_of(addr) + pkt * PACKET_BYTES, PACKET_BYTES);
            if (buf == v->buf) v->addr = addr;
            v->packet[v->n++] = v->pkt;
            u32 h = header(p), skip_mask = xma2(h) ? 0xffu : 0x7ffu, skip = h & skip_mask;
            v->pkt += skip == skip_mask ? 1u : skip + 1u;
            return 1;
        }
        *d0 &= ~valid;
        v->pkt -= count;
        v->held = v->n;
        v->addr = 0;
        v->pos = v->n ? v->pos : 32u;
        InterlockedIncrement64(&s_buffers);
        if (!(*d0 & INPUT_VALID)) break;
        v->buf ^= 1u;
    }
    return 0;
}

static void drop_packet(Voice *v)
{
    v->n--;
    memmove(v->win, v->win + PACKET_BYTES, v->n * PACKET_BYTES);
    memmove(v->packet, v->packet + 1, v->n * sizeof v->packet[0]);
    if (v->held) v->held--;
    v->sync = 1;
    v->pos = 32u;
}

/* XMA1 uses the trailing bit for further frame starts. Its header has a
 * sequence number where XMA2 stores a frame count. */
static void advance_frame(Voice *v, u32 end)
{
    u32 h = header(v->win);
    v->pos = end;
    v->left = xma2(h) ? v->left - 1u : end < PACKET_BITS && bit(v, end - 1u);
}

/* Initialize from the first frame advertised by this packet. When a guest seeks
 * inside the packet, count past the frames before its requested start. */
static void sync_packet(Voice *v)
{
    u32 h = header(v->win), first = 32u + (h >> 11 & 0x7fffu), seek = v->pos;
    u32 skip_mask = xma2(h) ? 0xffu : 0x7ffu;
    v->left = first < PACKET_BITS && (h & skip_mask) != skip_mask ? (xma2(h) ? h >> 26 : 1u) : 0;
    v->pos = first;
    while (v->left && v->pos < seek) {
        u32 end = frame_end(v, v->pos);
        if (!end || end >= PACKET_BITS) v->left = 0;
        else advance_frame(v, end);
    }
    v->sync = 0;
}

static void output(Output *out, Voice *v, u32 count)
{
    for (u32 b = 0; b < count; b++) {
        u8 *dst = tc_base + out->addr + (out->wr + b) % out->blocks * BLOCK_BYTES;
        u32 first = (v->first + b) * 128u;
        for (u32 k = 0; k < 128u; k++) {
            u32 sample = first + k;
            float f = v->audible ? v->pcm[sample % v->ch * 512u + sample / v->ch] : 0.0f;
            s32 q = f >= 32767.0f ? 32767 : f <= -32768.0f ? -32768 : (s32)f;
            dst[k * 2u] = (u8)((u32)q >> 8);
            dst[k * 2u + 1u] = (u8)q;
        }
    }
    out->wr = (out->wr + count) % out->blocks;
    out->room -= count;
    v->first += count;
}

static void open_voice(Voice *v, u32 rate, u32 ch)
{
    static const u32 rates[4] = {24000u, 32000u, 44100u, 48000u};
    void *dec = s_silent ? NULL : xb_xma_packets_open(v->dec, rates[rate], ch);
    if (dec) v->dec = dec;
    v->audible = dec != NULL;
}

static void work(u32 i)
{
    u32 c = s_array + i * 64u, d0 = rd32(c), d1 = rd32(c + 4u), d2 = rd32(c + 8u), d4 = rd32(c + 16u);
    u32 n0 = d0, n1 = d1, cur = d4 >> 31, off = d2 & OFFSET_MASK, ch = (d1 >> 29 & 1u) + 1u, rate = d1 >> 27 & 3u;
    u32 blocks = d0 >> 22 & 31u, rd = rd32(c + 36u) & 31u, wr = d0 >> 27;
    if (!(d1 & OUTPUT_VALID) || !blocks) return;
    rd %= blocks;
    wr %= blocks;
    Voice *v = &s_voice[i];
    if (!(d0 & INPUT_VALID) && v->first == v->last) return;
    Output out = {guest_of(rd32(c + 28u)), blocks, wr, rd > wr ? rd - wr : rd + blocks - wr, d1 >> 20 & 15u};
    if (!out.quantum) out.quantum = 1;
    u32 loop_start = rd32(c + 12u) & OFFSET_MASK, loop_end = d4 & OFFSET_MASK;
    if (loop_start < 32u) loop_start = 32u;
    u32 addr = rd32(c + (cur ? 24u : 20u));
    if ((d0 >> 12 & 255u) && !s_loop_seen && !InterlockedExchange(&s_loop_seen, 1))
        port_log("xma: active loop count %u, start %u end %u, subframe fields %03x\n",
                 d0 >> 12 & 255u, loop_start, loop_end, d1 >> 12 & 0xfffu);
    if (v->off != off || v->buf != cur || v->ch != ch || v->rate != rate ||
        (v->n > v->held && v->addr != addr)) {
        if (v->off != ~0u && v->off != off) InterlockedIncrement64(&s_seeks);
        open_voice(v, rate, ch);
        v->ch = ch, v->rate = rate, v->n = 0, v->held = 0, v->skip = 0;
        v->first = v->last = 0;
        v->buf = cur, v->addr = addr, v->pkt = off / PACKET_BITS, v->pos = off % PACKET_BITS, v->sync = 1;
    }
    for (u32 steps = 0; steps < 64u; steps++) {
        u32 padding = n1 >> 24 & 7u, left = v->last - v->first;
        u32 count = left ? left : 4u * ch;
        if (count > out.quantum) count = out.quantum;
        if (out.room < count + padding) break;
        if (left) {
            output(&out, v, count);
            continue;
        }
        u32 end, pos, bits;
        if (!v->n && !append(v, c, &n0, d1, 0)) break;
        if (v->sync) sync_packet(v);
        if (!v->left) {
            drop_packet(v);
            continue;
        }
        u32 loops = n0 >> 12 & 255u, first = v->skip, last = 4u;
        int jump = loops && !v->held && loop_start <= loop_end &&
                   v->packet[0] * PACKET_BITS + v->pos == loop_end;
        if (jump && (d1 >> 14 & 7u) < 3u) last = (d1 >> 14 & 7u) + 1u;
        if (padding && first + padding < 4u) first += padding;
        if (first > last) first = last;
        end = frame_end(v, v->pos);
        if (!end || (end != ~0u && end > v->n * PACKET_BITS)) {
            if (v->n < WINDOW && append(v, c, &n0, d1, jump)) continue;
            if (v->n < WINDOW) break;
            end = ~0u;
        }
        pos = v->pos;
        bits = v->n * PACKET_BITS;
        if (end != ~0u && v->held && end > v->held * PACKET_BITS) {
            /* If the producer started a new wave, its first frame begins
             * immediately, so it cannot complete the previous wave's tail. */
            u8 *next = v->win + v->held * PACKET_BYTES;
            if (!(header(next) >> 11 & 0x7fffu)) {
                while (v->held) drop_packet(v);
                open_voice(v, rate, ch);
                v->skip = 0;
                continue;
            }
        }
        if (end != ~0u) {
            /* Supply lookahead for a complete frame at the edge of the window. The
             * synthetic header is never used as frame data or to choose the next frame. */
            memset(v->win + bits / 8u, 0, 4u);
            if (!v->audible || xb_xma_packets_frame(v->dec, v->win, bits + 32u, &pos, 0, v->pcm) == 1) {
                v->first = first * ch;
                v->last = last * ch;
                n1 &= ~PADDING;
                if (v->audible) InterlockedIncrement64(&s_decoded);
                else InterlockedIncrement64(&s_frames);
                if (v->held && end > v->held * PACKET_BITS) InterlockedIncrement64(&s_resumed);
                if (!InterlockedExchange(&s_counted[i], 1)) InterlockedIncrement(&s_kinds[ch - 1u][rate]);
                v->skip = 0;
                if (jump) {
                    /* Keep the transform overlap across the jump. Any loop-end
                     * samples still queued above are drained before decoding again. */
                    if (loops != 255u) n0 -= 1u << 12;
                    v->skip = d1 >> 17 & 7u;
                    v->n = 0, v->pkt = loop_start / PACKET_BITS, v->pos = loop_start % PACKET_BITS, v->sync = 1;
                    InterlockedIncrement64(&s_loops);
                    continue;
                }
                advance_frame(v, end);
                if (end < PACKET_BITS) continue;
                while (end >= PACKET_BITS && v->n) {
                    drop_packet(v);
                    end -= PACKET_BITS;
                }
                continue;
            }
        }
        InterlockedIncrement64(&s_bad);
        drop_packet(v);
    }
    v->off = v->n && !v->held ? v->packet[0] * PACKET_BITS + v->pos : 32u;
    if (!v->n && (n0 >> (20u + v->buf) & 1u)) {
        v->off = v->pkt * PACKET_BITS + (v->pos > 32u ? v->pos : 32u);
        v->off &= OFFSET_MASK;
    }
    /* Equal offsets with output valid cleared signal full; a concurrent reader
     * that already moved past the original offset has made room for more. */
    if (!out.room && (rd32(c + 36u) & 31u) % blocks == rd) n1 &= ~OUTPUT_VALID;
    merge(c + 8u, d2, v->off, 0, OFFSET_MASK);
    merge(c + 16u, d4, v->buf << 31, 0, CURRENT_BUFFER);
    merge(c + 4u, d1, n1, (d1 ^ n1) & OUTPUT_VALID, PADDING);
    /* Return exhausted slots after publishing the cursor and PCM position.
     * A producer can refill a returned slot as soon as its valid bit clears. */
    u32 consumed = (d0 & ~n0) & INPUT_VALID;
    u32 written = (d0 >> 27) == out.wr ? 0u : WRITE_OFFSET;
    merge(c, d0, (n0 & ~WRITE_OFFSET) | out.wr << 27, consumed | written, LOOP_COUNT);
}

static DWORD WINAPI decoder(LPVOID p)
{
    (void)p;
    for (;;) {
        for (u32 i = 0; i < XMA_CONTEXTS; i++) {
            if (!s_used[i]) continue;
            AcquireSRWLockExclusive(&s_lock);
            if (s_used[i]) work(i);
            ReleaseSRWLockExclusive(&s_lock);
        }
        Sleep(1);
    }
}

/* XMACreateContext(u32 *context out): 0, or E_OUTOFMEMORY (0x8007000E) with every context in use */
u32 xb_xma_create(u32 out_p)
{
    u32 i;
    if (getenv("XB_XMA_NONE")) return 0x8007000Eu;   /* E_OUTOFMEMORY, the kernel's answer with every context in use */
    AcquireSRWLockExclusive(&s_lock);
    if (!s_array) {
        s_voice = calloc(XMA_CONTEXTS, sizeof *s_voice);
        if (!s_voice) {
            ReleaseSRWLockExclusive(&s_lock);
            return 0x8007000Eu;
        }
        s_silent = getenv("XB_XMA_SILENT") != NULL;
        s_array = xb_alloc_block(XMA_CONTEXTS * 64u, 0x1000u);
        *(u32 *)(tc_base + XMA_REGS + 0x1800u) = s_array & 0x1fffffffu;   /* little-endian, as the driver reads it (lwbrx at 829fdbdc) */
        CreateThread(NULL, 1u << 20, decoder, NULL, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
        port_log("xma: %u contexts at %08x (register 0x1800 = %08x): %s\n", XMA_CONTEXTS, s_array, s_array & 0x1fffffffu,
                 s_silent ? "every voice silent (XB_XMA_SILENT)" : "voices decoded when xma_decoder.dll can (stereo ones need its xma_packets_open_channels)");
    }
    for (i = 0; i < XMA_CONTEXTS && s_used[i]; i++) {}
    if (i < XMA_CONTEXTS) {
        memset(tc_base + s_array + i * 64u, 0, 64u);
        InterlockedExchange(&s_counted[i], 0);
        s_voice[i].off = ~0u;
        s_voice[i].first = s_voice[i].last = 0;
        InterlockedExchange(&s_used[i], 1);
        wr32(out_p, s_array + i * 64u);
    }
    ReleaseSRWLockExclusive(&s_lock);
    return i < XMA_CONTEXTS ? 0u : 0x8007000Eu;
}

/* XMAReleaseContext(context) */
void xb_xma_release(u32 context)
{
    u32 i = (context - s_array) / 64u;
    if (s_array && context >= s_array && i < XMA_CONTEXTS) {
        AcquireSRWLockExclusive(&s_lock);
        InterlockedExchange(&s_used[i], 0);
        ReleaseSRWLockExclusive(&s_lock);
    }
}

/* For the run's last lines */
void xb_xma_report(void)
{
    if (!s_array) return;
    port_log("xma: %lld frames decoded, %lld silent frames made, %lld input buffers given back, %lld frames that could not be read\n", (long long)s_decoded,
             (long long)s_frames, (long long)s_buffers, (long long)s_bad);
    port_log("xma: %lld frames resumed across input buffers, %lld hardware loop jumps (loop count %s)\n",
             (long long)s_resumed, (long long)s_loops, s_loop_seen ? "observed" : "unused");
    port_log("xma: %lld merged concurrent writes, %lld decoder resets after input repositioning\n",
             (long long)s_merged, (long long)s_seeks);
    port_log("xma: voices by kind (24/32/44.1/48 kHz): mono %ld/%ld/%ld/%ld, stereo %ld/%ld/%ld/%ld\n", s_kinds[0][0], s_kinds[0][1], s_kinds[0][2],
             s_kinds[0][3], s_kinds[1][0], s_kinds[1][1], s_kinds[1][2], s_kinds[1][3]);
}
#endif
