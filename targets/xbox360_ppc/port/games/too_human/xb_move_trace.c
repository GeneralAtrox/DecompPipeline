/* XB_MOVELOG=1 installs observers before the first guest call. Each observer
 * runs the original thunk and only reads guest memory. See the kit README. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xb.h"
#include "xb_game.h"

static const u32 XINPUT_GET_STATE = 0x82a45cf0u;  /* tail-calls xam#401, state pointer in r4 */
static const u32 GET_LEFT_STICK_WORLD_VEC = 0x828c9b20u;
static const u32 UPDATE_CAMERA_INFO = 0x828c28c8u;
static const u32 UPDATE_TURN = 0x82621388u;
static const u32 TURN_ATAN2 = 0x82a4e678u;       /* used by UPDATE_TURN at 0x82621554 */

enum {
    STICK_X = 0x90,                /* CEngineInput::Stick[0].X and .Y */
    RAW_X = 0x220,                 /* TrueStick[0].X and .Y, set by InputAxis */
    VIEW_YAW = 0x66c,              /* yaw in the view cache copied by GetPlayerViewPoint (828c2810) */
    TWEEN_YAW = 0x678,             /* m_PlayerCamRotTween.Yaw used by UPDATE_TURN */
    CONTROLLER_INPUT = 0x7a0,
    CONTROLLER_PAWN = 0x7b0,
    PAWN_LOCATION = 0x26c,         /* Actor::Location in retail, also read at 828c2880 */
    PAWN_YAW = 0x294,              /* Actor::Rotation.Yaw */
    PAWN_DESIRED_YAW = 0x2a0       /* Actor::DesiredRotation.Yaw */
};

typedef struct { u32 packet; int lx, ly; } Pad;
typedef struct { f32 x, y, z; } Vec;
typedef struct { f32 x, y, raw_x, raw_y; } Stick;
typedef struct { u32 pawn, frame; LONG idle_polls; Vec pos; } Position;

static XbThunk s_xinput, s_project, s_camera, s_turn, s_atan2;
static volatile LONG64 s_player1;  /* packet and both axes from the same xam#401 result */
static volatile LONG s_idle_polls;  /* break the displacement chain even if a release falls between turn calls */
static __declspec(thread) Position s_previous;

static u32 field(u32 base, u32 offset, u32 bytes)
{
    u64 address = (u64)base + offset;
    return base && address <= UINT32_MAX && xb_mem_readable((u32)address, bytes) ? (u32)address : 0;
}

static Vec vector_at(u32 address)
{
    Vec v = {rdf32(address), rdf32(address + 4), rdf32(address + 8)};
    return v;
}

static int stick_at(u32 input, Stick *stick)
{
    u32 xy = field(input, STICK_X, 8), raw = field(input, RAW_X, 8);
    if (!xy || !raw) return 0;
    *stick = (Stick){rdf32(xy), rdf32(xy + 4), rdf32(raw), rdf32(raw + 4)};
    return 1;
}

static int decode_held(u64 sample, Pad *pad)
{
    *pad = (Pad){(u32)(sample >> 32), (s16)(sample >> 16), (s16)sample};
    return abs(pad->lx) >= 4096 || abs(pad->ly) >= 4096;
}

static int held(Pad *pad)
{
    return decode_held((u64)InterlockedCompareExchange64(&s_player1, 0, 0), pad);
}

static void trace_xinput(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    u32 user = (u32)r[0], state = (u32)r[1];
    Pad pad;
    u64 sample = 0;
    s_xinput(r, f, r3, f1);
    if (user != 0) return;
    if ((u32)*r3 == 0 && field(state, 0, 12))
        sample = ((u64)rd32(state) << 32) | rd32(state + 8);
    int active = decode_held(sample, &pad);
    if (!active) InterlockedIncrement(&s_idle_polls);
    InterlockedExchange64(&s_player1, (LONG64)sample);
    if (active)
        port_log("movelog: pad v%u packet=%u xinput=(%d,%d)\n",
                 xb_frame_number(), pad.packet, pad.lx, pad.ly);
}

static void trace_project(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    Pad pad;
    Stick stick = {0};
    u32 input = (u32)r[1], out = (u32)r[0];
    /* The by-value FRotator is packed as Pitch:Yaw in r5 and Roll in the high word of r6. */
    s32 yaw = (s32)r[2];
    int trace = held(&pad) && stick_at(input, &stick);
    s_project(r, f, r3, f1);
    if (trace && field(out, 0, 12)) {
        Vec v = vector_at(out);
        port_log("movelog: project v%u packet=%u xinput=(%d,%d) caller=%08x input=%08x "
                 "stick=(%.9g,%.9g) raw=(%.9g,%.9g) move_yaw=%d world=(%.9g,%.9g,%.9g)\n",
                 xb_frame_number(), pad.packet, pad.lx, pad.ly, xb_caller(1), input,
                 stick.x, stick.y, stick.raw_x, stick.raw_y, yaw, v.x, v.y, v.z);
    }
}

static void trace_camera(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    Pad pad;
    u32 controller = (u32)r[0];
    s_camera(r, f, r3, f1);
    if ((u32)*r3 && held(&pad) && field(controller, VIEW_YAW, TWEEN_YAW - VIEW_YAW + 4))
        port_log("movelog: camera v%u packet=%u controller=%08x view_yaw=%d tween_yaw=%d\n",
                 xb_frame_number(), pad.packet, controller, (s32)rd32(controller + VIEW_YAW),
                 (s32)rd32(controller + TWEEN_YAW));
}

static void trace_atan2(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    Pad pad = {0};
    int trace = xb_caller(1) == UPDATE_TURN && held(&pad);
    f64 y = f[0], x = f[1];
    s_atan2(r, f, r3, f1);
    if (trace)
        port_log("movelog: atan2 v%u packet=%u y=%.17g x=%.17g radians=%.17g\n",
                 xb_frame_number(), pad.packet, y, x, *f1);
}

static void trace_turn(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    u32 controller = (u32)r[0];
    Pad pad;
    Stick stick = {0};
    u32 input = 0, frame = xb_frame_number();
    s32 view_yaw = 0, turn_yaw = 0;
    int trace = held(&pad) && field(controller, VIEW_YAW, CONTROLLER_PAWN - VIEW_YAW + 4);
    LONG idle_polls = InterlockedCompareExchange(&s_idle_polls, 0, 0);
    if (trace) {
        input = rd32(controller + CONTROLLER_INPUT);
        view_yaw = (s32)rd32(controller + VIEW_YAW);
        turn_yaw = (s32)rd32(controller + TWEEN_YAW);
        trace = stick_at(input, &stick);
    }
    s_turn(r, f, r3, f1);
    u32 pawn_slot = trace ? field(controller, CONTROLLER_PAWN, 4) : 0;
    u32 pawn = pawn_slot ? rd32(pawn_slot) : 0;
    if (!field(pawn, PAWN_LOCATION, PAWN_DESIRED_YAW - PAWN_LOCATION + 4)) {
        s_previous.pawn = 0;
        return;
    }
    Vec pos = vector_at(pawn + PAWN_LOCATION), delta = {0};
    int delta_valid = s_previous.pawn == pawn && s_previous.idle_polls == idle_polls;
    if (delta_valid)
        delta = (Vec){pos.x - s_previous.pos.x, pos.y - s_previous.pos.y, pos.z - s_previous.pos.z};
    port_log("movelog: turn v%u packet=%u xinput=(%d,%d) controller=%08x input=%08x pawn=%08x "
             "stick=(%.9g,%.9g) raw=(%.9g,%.9g) view_yaw=%d turn_basis_yaw=%d "
             "pawn_yaw=%d desired_yaw=%d pos=(%.9g,%.9g,%.9g) delta_valid=%d from_v=%u delta=(%.9g,%.9g,%.9g)\n",
             frame, pad.packet, pad.lx, pad.ly, controller, input, pawn, stick.x, stick.y, stick.raw_x, stick.raw_y,
             view_yaw, turn_yaw, (s32)rd32(pawn + PAWN_YAW), (s32)rd32(pawn + PAWN_DESIRED_YAW),
             pos.x, pos.y, pos.z, delta_valid, delta_valid ? s_previous.frame : 0, delta.x, delta.y, delta.z);
    s_previous = (Position){pawn, frame, idle_polls, pos};
}

void xb_th_move_trace_start(void)
{
    const char *setting = getenv("XB_MOVELOG");
    if (!setting || strcmp(setting, "1")) return;

    const struct { u32 addr; XbThunk observer; XbThunk *original; } hooks[] = {
        {XINPUT_GET_STATE, trace_xinput, &s_xinput},
        {GET_LEFT_STICK_WORLD_VEC, trace_project, &s_project},
        {UPDATE_CAMERA_INFO, trace_camera, &s_camera},
        {UPDATE_TURN, trace_turn, &s_turn},
        {TURN_ATAN2, trace_atan2, &s_atan2}
    };
    XbFn *slots[_countof(hooks)];
    for (unsigned i = 0; i < _countof(hooks); ++i) {
        unsigned lo = 0, hi = xb_fn_count;
        while (lo < hi) {
            unsigned mid = (lo + hi) / 2;
            if (xb_fn_table[mid].addr < hooks[i].addr) lo = mid + 1;
            else hi = mid;
        }
        if (lo == xb_fn_count || xb_fn_table[lo].addr != hooks[i].addr) {
            port_log("movelog: unavailable, rebuild with translated function %08x\n", hooks[i].addr);
            return;
        }
        slots[i] = &xb_fn_table[lo];
    }
    for (unsigned i = 0; i < _countof(hooks); ++i) {
        *hooks[i].original = slots[i]->fn;
        slots[i]->fn = hooks[i].observer;
    }
    port_log("movelog: on, P1 XInput 401, threshold 4096 on either left axis, yaw in 65536 units/turn\n");
}
