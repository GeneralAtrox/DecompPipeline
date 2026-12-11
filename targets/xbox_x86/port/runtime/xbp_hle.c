/* The XDK libraries that drive the console's hardware, cut at their API: every function libmatch.py names in D3D8
 * and DSOUND, and XAPI's controller functions, is answered here instead of its translated body (which would program
 * the NV2A, the APU and the USB host controller). D3D8 is drawn by xbp_d3d*.c (by name); what it does not
 * know, and the other families, keep D3D8 is drawn by xbp_d3d*.c (by name); what it does not
 * know, and the other families, keep M0's answers: success and nothing played; the device and
 * DirectSound objects are zeroed blocks; D3DDevice_Swap ends a frame; port 1 holds a controller, read from the base's
 * pads (keyboard, gamepads, --input scripts) once a frame. Each library call lets DirectSound's mixer catch up. Each cut
 * function's calls are counted for the run's report. XBP_RUN=d3d,dsound,xinput runs a family's translated bodies
 * instead (the switch every cut keeps).
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_snd.c (MusyX cut at its entries); the Xbox's cuts are by
 * library name, per function, and later stages replace these answers with Direct3D 11, XAudio2 and the base's pads. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp.h"
#include "xbp_d3d.h"
#include "xbp_dsound.h"
#include "base.h"

static u32 *s_count, s_run_mask = 0xFFFFFFFFu, s_frames, s_changes_told;

static u32 family(u32 role)
{
    if (role == XBP_ROLE_D3D || role == XBP_ROLE_D3D_CREATE || role == XBP_ROLE_PRESENT) return 1u;
    if (role == XBP_ROLE_DSOUND || role == XBP_ROLE_DSOUND_CREATE) return 2u;
    return 4u;
}

int xbp_role_cut(u32 role)
{
    if (s_run_mask == 0xFFFFFFFFu) {
        const char *r = getenv("XBP_RUN");
        s_run_mask = 0;
        if (r && strstr(r, "d3d")) s_run_mask |= 1u;
        if (r && strstr(r, "dsound")) s_run_mask |= 2u;
        if (r && strstr(r, "xinput")) s_run_mask |= 4u;
    }
    return !(s_run_mask & family(role));
}

static u32 s_dsound;

static u32 object(void)
{
    u32 p = xbp_alloc(0x10000u, 0x1000u, 0, XBP_KRES, 1);
    if (p == 0xFFFFFFFFu) xbp_stop("memory", "no room for a cut library's object", 0x10000u);
    return XBP_KSEG | p;
}

#define A(i) rd32(c->esp + 4u + 4u * (i))

static s16 thumb(int v) { return (s16)(v * 256 > 32767 ? 32767 : v * 256 < -32768 ? -32768 : v * 256); }

/* XInputGetState(h, XINPUT_STATE {dwPacketNumber; wButtons, bAnalogButtons[8], sThumbLX, LY, RX, RY}): pad 1 by the
 * console's actions (console_xbox.c: A B X Y Black White Start Back L R Up Down Left Right LS RS), sampled once a frame;
 * the packet number moves when the state does */
static void pad_state(u32 st)
{
    static const u8 k_digital[8] = {10, 11, 12, 13, 6, 7, 14, 15}; /* D-pad, Start, Back, the stick clicks */
    static u32 at = 0xFFFFFFFFu, packet;
    static u8 cur[18];
    if (g_xd.frames != at) {
        HostPad pad[HOST_PADS], b;
        s8 rx = 0, ry = 0;
        u8 now[18];
        u32 held, w = 0;
        s16 t[4];
        at = g_xd.frames;
        (void)host_pads_read(pad);
        host_pad_right_stick(0, &rx, &ry);
        b = pad[0], b.x = b.y = 0; /* the stick reaches the game as the stick, not also as the D-pad */
        held = host_actions(&b);
        for (u32 k = 0; k < 8u; k++) w |= (held >> k_digital[k] & 1u) << k;
        now[0] = (u8)w, now[1] = 0;
        for (u32 k = 0; k < 6u; k++) now[2u + k] = (held >> k & 1u) ? 255u : 0;
        now[8] = (held >> 8 & 1u) ? (pad[0].l ? pad[0].l : 255u) : 0;
        now[9] = (held >> 9 & 1u) ? (pad[0].r ? pad[0].r : 255u) : 0;
        t[0] = thumb(pad[0].x), t[1] = thumb(-pad[0].y), t[2] = thumb(rx), t[3] = thumb(-ry);
        memcpy(now + 10, t, sizeof t);
        if (memcmp(now, cur, sizeof cur)) packet++, memcpy(cur, now, sizeof cur);
    }
    wr32(st, packet);
    for (u32 k = 0; k < 18u; k++) wr8(st + 4u + k, cur[k]);
}

static int d3d_role(const XbpFn *f, XbCpu *c, u32 *result)
{
    u32 esp = c->esp, stack = esp + 4u;
    u32 regs[] = {0, c->eax, c->ecx, c->edx, c->ebx, esp, c->ebp, c->esi, c->edi};
    int handled;
    if (f->fn && !strcmp(f->name, "D3D_FreeContiguousMemory")) {
        f->fn(c);
        return 2;
    }
    if (f->fn && (!strcmp(f->name, "D3D_DestroyResource") || !strcmp(f->name, "D3D::DestroyResource") ||
                  !strcmp(f->name, "D3DResource_Release"))) {
        u32 reg = f->arg_regs & 15u;
        u32 res = reg ? regs[reg] : A(0);
        /* The SDK's destructor returns its header to the guest heap. Kit
         * objects live in a separate kernel-view slab and use the HLE path. */
        if (res >= 0x10000u && res < XBP_RAM_SIZE) {
            xbp_push_flush();
            f->fn(c);
            return 2;
        }
    }
    if (!f->arg_regs) return xbp_d3d_role(f, c, result);
    /* The host D3D calls and capture use the standard ABI. Form that argument list
     * below the live guest stack, with space for every word the capture reads. */
    c->esp -= 36u;
    wr32(c->esp, rd32(esp));
    for (u32 i = 0; i < 8u; i++) {
        u32 reg = (f->arg_regs >> (4u * i)) & 15u;
        u32 value = 0;
        if (reg) value = regs[reg];
        else if (stack - esp <= f->purge) value = rd32(stack), stack += 4u;
        wr32(c->esp + 4u + 4u * i, value);
    }
    handled = xbp_d3d_role(f, c, result);
    c->esp = esp;
    return handled;
}

/* XInputGetCapabilities returns the packed XID subtype and supported controls. */
static u32 pad_caps(XbCpu *c)
{
    u8 *cap = xbp_ram(A(1), 25u);
    if (A(0) != 0x00C0FFEEu) return 1167u; /* ERROR_DEVICE_NOT_CONNECTED */
    if (!cap) return 87u; /* ERROR_INVALID_PARAMETER */
    cap[0] = 1u; /* XINPUT_DEVSUBTYPE_GC_GAMEPAD */
    cap[1] = 0xFFu;
    cap[2] = 0;
    memset(cap + 3, 0xFF, 22u);
    return 0;
}

void xbp_role(const XbpFn *f, XbCpu *c)
{
    u32 i = (u32)(f - xbp_fn_table), r = 0;
    int d3d = 0;
    if (!s_count && !(s_count = (u32 *)calloc(xbp_fn_count, sizeof *s_count))) xbp_stop("memory", "the role counts", 0);
    if (!s_count[i]++) port_log("library: first %s\n", f->name ? f->name : "?");
    xds_pump();
    if (family(f->role) == 1u) d3d = d3d_role(f, c, &r);
    if (d3d == 2) return; /* the translated function already adjusted the guest stack */
    if (d3d) { /* xbp_d3d*.c: Direct3D 8 on Direct3D 11 */
        c->eax = r;
        c->esp += 4u + f->purge;
        return;
    }
    if (family(f->role) == 2u && xbp_dsound_role(f, c, &r)) { /* xbp_dsound.c: objects, buffers, streams */
        c->eax = r;
        c->esp += 4u + f->purge;
        return;
    }
    switch (f->role) {
    case XBP_ROLE_D3D_CREATE: wr32(A(5), object()); break;          /* Direct3D_CreateDevice(..., ppDevice) */
    case XBP_ROLE_PRESENT: xbp_tick_end(); s_frames++; break;
    case XBP_ROLE_DSOUND_CREATE: /* DirectSoundCreate(guid, ppDS, outer): one object, as the library keeps one */
        if (!s_dsound) s_dsound = object();
        wr32(A(1), s_dsound);
        break;
    case XBP_ROLE_XIN_DEVICES: r = A(0) ? 1u : 0; break;            /* XGetDevices: a gamepad in port 1 */
    case XBP_ROLE_XIN_CHANGES:                                       /* XGetDeviceChanges(type, *inserted, *removed) */
        wr32(A(1), s_changes_told ? 0 : 1u), wr32(A(2), 0);
        r = !s_changes_told, s_changes_told = 1;
        break;
    case XBP_ROLE_XIN_OPEN: r = A(1) == 0 ? 0x00C0FFEEu : 0; break; /* XInputOpen(type, port, slot, params) */
    case XBP_ROLE_XIN_STATE: pad_state(A(1)); break;                /* XInputGetState(h, state) */
    case XBP_ROLE_XIN_CAPS: r = pad_caps(c); break;
    default: break;
    }
    c->eax = r;
    c->esp += 4u + f->purge;
}

void xbp_hle_report(void)
{
    char line[1400];
    int n = sprintf_s(line, sizeof line, "library calls (cut):");
    u32 kinds = 0, total = 0;
    for (u32 i = 0; s_count && i < xbp_fn_count; i++)
        if (s_count[i]) {
            kinds++, total += s_count[i];
            if (n < 1250) n += sprintf_s(line + n, sizeof line - n, " %s x%u", xbp_fn_table[i].name, s_count[i]);
        }
    port_log("%s (%u functions, %u calls, %u frames swapped)\n", line, kinds, total, s_frames);
}
