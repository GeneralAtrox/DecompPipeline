/* DirectSound 8 cut at its API (role dsound), answered by name like xbp_d3d.c: the objects a title creates are real
 * blocks in guest memory, so it can hold and call them. A sound buffer keeps its bytes (Lock hands out one or two
 * windows on them, across the end; SetBufferData points them at the title's own) and is a voice of xbp_dsound_mix.c:
 * Play, Stop, the play cursor, the loop region, frequency and volume act on it, and the mixer plays it through the
 * base's sound output on the machine's clock, so a movie player that times its pictures by the cursor moves on. A
 * stream gets the vtables its constructor writes (gen/tables.c xbp_dsound_stream_vt) and finishes each packet it is
 * given at once, as if played, signalling the packet's event. A name not here keeps M0's answer (0) and is logged.
 * Methods are found by the class and the method, so the C API (IDirectSoundBuffer_Play) and the C++ one
 * (DirectSound::CDirectSoundBuffer::Play, `this` 0x1C below the interface) are one answer.
 *
 * Nearest existing: xbp_hle.c's M0 answers (one zeroed block for DirectSoundCreate); port/saturn/sat_audio.c (a
 * console's voices on the base's output). */
#include <math.h>
#include <string.h>
#include "xbp_dsound.h"
#include "base.h"

#define A(i) rd32(c->esp + 4u + 4u * (i))
#define OBJ_BYTES 0x100u
#define MAGIC_STREAM 0x52545358u

static u32 s_buffers, s_streams, s_packets, s_unknown, s_calls;

static u32 block(u32 bytes)
{
    u32 p = xbp_alloc(bytes, 32u, 0, XBP_KRES, 1);
    if (p == 0xFFFFFFFFu) xbp_stop("memory", "no room for a DirectSound object", bytes);
    for (u32 k = 0; k < bytes; k += 4u) wr32(XBP_KSEG | (p + k), 0);
    return XBP_KSEG | p;
}

/* CreateSoundBuffer's DSBUFFERDESC {dwSize, dwFlags, dwBufferBytes, lpwfxFormat, lpMixBins, dwInputMixBin} */
static void new_buffer(u32 desc, u32 pp)
{
    u32 o = block(OBJ_BYTES), n = desc ? rd32(desc + 8u) : 0, data = 0;
    wr32(o + 0x80u, XDS_MAGIC);
    if (n && n <= 0x01000000u) data = block((n + 31u) & ~31u);
    else n = 0;
    wr32(o + 0x88u, data); /* the bytes the kit made, freed with the object at the last Release */
    xds_voice_new(o, desc ? rd32(desc + 12u) : 0, data, n);
    if (pp) wr32(pp, o);
    s_buffers++;
}

static void new_stream(u32 pp)
{
    u32 o = block(OBJ_BYTES);
    for (u32 k = 0; xbp_dsound_stream_vt[k] != 0xFFFFFFFFu; k += 2u)
        wr32(o + xbp_dsound_stream_vt[k], xbp_dsound_stream_vt[k + 1u]);
    wr32(o + 0x80u, MAGIC_STREAM);
    if (pp) wr32(pp, o);
    s_streams++;
}

static void put(u32 at, u32 v)
{
    if (at) wr32(at, v);
}

/* Lock(this, offset, bytes, ppv1, pdw1, ppv2, pdw2, flags): a window to the end, and the rest from the start */
static void lock(XbCpu *c, const XdsVoice *v)
{
    u32 size = v ? v->size : 0, off = A(1), n = A(2), first;
    if (A(7) & 1u && v) off = xds_write_cursor(v); /* DSBLOCK_FROMWRITECURSOR */
    if (A(7) & 2u) off = 0, n = size;              /* DSBLOCK_ENTIREBUFFER */
    if (!size) off = n = 0;
    else off %= size;
    if (n > size) n = size;
    first = n < size - off ? n : size - off;
    put(A(3), first ? v->data + off : 0), put(A(4), first);
    put(A(5), n > first ? v->data : 0), put(A(6), n - first);
}

/* SetVolume's hundredths of a decibel (0 loudest, -10000 silent) as a gain */
static f32 volume(u32 l)
{
    s32 db = (s32)l;
    if (db >= 0) return 1.0f;
    return db <= -10000 ? 0.0f : powf(10.0f, (f32)db / 2000.0f);
}

/* The method of a class's function: "IDirectSoundBuffer_Play" or "DirectSound::CDirectSoundBuffer::Play" -> "Play" */
static const char *method(const char *name, const char *cls)
{
    const char *p = strstr(name, cls);
    size_t n = strlen(cls);
    if (!p || (p[n] != '_' && p[n] != ':')) return NULL;
    for (p += n; *p == '_' || *p == ':'; p++) {}
    return p;
}

static int buffer_call(const char *m, XbCpu *c, u32 *ret)
{
    XdsVoice *v = xds_voice(A(0));
    if (!strcmp(m, "Lock")) lock(c, v);
    else if (!v) return 0;
    else if (!strcmp(m, "SetBufferData")) v->data = A(1), v->size = A(2), v->pos = 0, v->blk_at = 0;
    else if (!strcmp(m, "Play") || !strcmp(m, "PlayEx")) xds_play(v, (A(3) & 1u) != 0); /* (r1, r2 | timestamp, flags) */
    else if (!strcmp(m, "Stop") || !strcmp(m, "StopEx")) v->playing = 0;
    else if (!strcmp(m, "GetStatus")) put(A(1), v->playing ? 1u | (v->looping ? 4u : 0) : 0); /* PLAYING, LOOPING */
    else if (!strcmp(m, "GetCurrentPosition")) xds_pump(), put(A(1), xds_cursor(v)), put(A(2), xds_write_cursor(v));
    else if (!strcmp(m, "SetCurrentPosition")) xds_set_cursor(v, A(1));
    else if (!strcmp(m, "SetLoopRegion")) v->loop_start = A(1), v->loop_len = A(2);
    else if (!strcmp(m, "SetFrequency")) v->freq = A(1);
    else if (!strcmp(m, "SetVolume")) v->gain = volume(A(1));
    else if (!strcmp(m, "SetFormat")) xds_format(v, A(1));
    else if (!strcmp(m, "AddRef")) *ret = ++v->ref;
    else if (!strcmp(m, "Release")) {
        *ret = v->ref ? --v->ref : 0;
        if (!*ret) {
            u32 o = v->obj, data = rd32(o + 0x88u);
            xds_voice_free(v);
            if (data) xbp_free(data);
            xbp_free(o);
        }
    } else return 0;
    return 1;
}

/* Process(this, input, output): XMEDIAPACKET {pvBuffer, dwMaxSize, pdwCompletedSize, pdwStatus, hCompletionEvent} */
static void process(XbCpu *c)
{
    u32 p = A(1);
    if (!p) return;
    if (rd32(p + 8u)) wr32(rd32(p + 8u), rd32(p + 4u));
    if (rd32(p + 12u)) wr32(rd32(p + 12u), 0); /* XMEDIAPACKET_STATUS_SUCCESS */
    if (rd32(p + 16u)) xbp_event_signal(rd32(p + 16u));
    s_packets++;
}

static int is(const char *name, const char *tail)
{
    size_t n = strlen(name), t = strlen(tail);
    return n >= t && !strcmp(name + n - t, tail);
}

int xbp_dsound_role(const XbpFn *f, XbCpu *c, u32 *ret)
{
    const char *n = f->name, *m;
    *ret = 0;
    if (!n || !strcmp(n, "DirectSoundCreate")) return 0; /* xbp_hle.c's object */
    s_calls++;
    if ((m = method(n, "DirectSoundBuffer")) != NULL && buffer_call(m, c, ret)) return 1;
    if (is(n, "CreateSoundBuffer")) new_buffer(A(1), A(2)); /* IDirectSound_ and CDirectSound:: (this, desc, pp) */
    else if (is(n, "CreateSoundStream")) new_stream(A(2));
    else if (!strcmp(n, "DirectSoundCreateBuffer")) new_buffer(A(0), A(1));
    else if (!strcmp(n, "DirectSoundCreateStream")) new_stream(A(1));
    else if (!strcmp(n, "XFileCreateMediaObjectAsync")) {
        put(A(2), 0);
        *ret = 0x80004001u; /* E_NOTIMPL: no file media object was created */
    }
    else if (!strcmp(n, "WmaCreateDecoder") || !strcmp(n, "WmaCreateDecoderEx")) {
        put(A(7), 0);
        *ret = 0x80004001u; /* E_NOTIMPL: no WMA media object was created */
    }
    else if (!strcmp(n, "IDirectSound_GetTime")) {
        if (!A(1)) *ret = 0x80070057u;
        else xbp_query_system_time(A(1));
    }
    else if (is(n, "Stream::Process") || is(n, "Stream_Process")) process(c);
    else if (is(n, "Stream::GetStatus") || is(n, "Stream_GetStatus")) put(A(1), 1u); /* DSSTREAMSTATUS_READY */
    else if (is(n, "GetStatus")) put(A(1), 0);
    else if (is(n, "DoWork")) xds_pump();
    else if (is(n, "GetCurrentPosition")) put(A(1), 0), put(A(2), 0);
    else if (is(n, "GetInfo")) {
        for (u32 k = 0; k < 16u; k += 4u) wr32(A(1) + k, 0);
    } else {
        if (s_unknown++ < 32u) port_log("dsound: %s answered 0 (not modelled)\n", n);
        return 0;
    }
    return 1;
}

void xbp_dsound_report(void)
{
    port_log("dsound: %u buffers, %u streams, %u packets finished; %u named calls, %u not modelled\n", s_buffers, s_streams,
             s_packets, s_calls, s_unknown);
    xds_mix_report();
}
