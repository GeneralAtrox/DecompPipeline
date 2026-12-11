/* xb_imports.c, more kernel and XAM answers (one translation unit with it; here for the 400-line cap). The ordinals the roll-up of every onboarded
 * game found called by most of them (.work/X360_ROLLUP_2026-12-08.md, section 2), each written when a run stopped on it, game-agnostic: no game's
 * address decides an answer. First stops are Full Auto's (XDK 2417) */

/* XamLoaderSetLaunchData / GetLaunchData: the data a title hands the next one it launches (or itself, across a relaunch). Held for this run only */
static unsigned char s_launch[0x400];
static u32 s_launch_n;
static int s_launch_set;

static int krnl3_call(const XbImp *imp, const TcArgs *a, u64 *r3)
{
    switch (imp->ord) {
    case 3: {     /* DbgPrint(format, ...): Full Auto, under 82338758 (its main) and 82143e48. The format alone goes to the log, at most 200 lines a run */
        static volatile LONG said;
        char t[200];
        unsigned i;
        u32 f = (u32)a->r[0];
        for (i = 0; f && i < sizeof t - 1 && rd8(f + i); i++) t[i] = (char)rd8(f + i);
        t[i] = 0;
        while (i && (t[i - 1] == '\n' || t[i - 1] == '\r')) t[--i] = 0;
        if (InterlockedIncrement(&said) <= 200) port_log("DbgPrint: %s\n", t);
        *r3 = 0;
        return 1;
    }
    case 82:      /* KeBugCheck(code): the console stops; so does the run, with the code */
    case 83: {    /* KeBugCheckEx(code, p1, p2, p3, p4): Full Auto's 8233a700 and 8233b460 (its heap's checks) */
        char d[120];
        sprintf_s(d, sizeof d, "bug check %08x (%08x %08x %08x %08x) from %08x", (u32)a->r[0], (u32)a->r[1], (u32)a->r[2], (u32)a->r[3],
                  (u32)a->r[4], xb_caller(0));
        xb_stop("bug_check", d, (u32)a->r[0]);
        return 1;
    }
    case 40:      /* HalReturnToFirmware(routine): the title leaves to the dashboard; the run ends as the game's own exit */
        port_exit("the game returned to the dashboard", 0);
        return 1;
    case 107:     /* KeLockL2(...) and KeUnlockL2(...): a hint to keep a range in the L2 cache; the host has nothing to lock */
    case 108:
        return no_effect(imp, r3);
    case 129:     /* KeQueryBasePriorityThread(thread): Soulcalibur IV, first stop 8270d47c under 823c1a60 (GetThreadPriority) as it starts a thread. 153 has
                   * no effect, so every thread keeps the base it was made with: 0, normal, as the kernel answers for one never changed */
        *r3 = 0;
        return 1;
    case 156:     /* KeSetDisableBoostThread(thread, disable): the scheduler's priority boost; the host's scheduler keeps its own. The previous setting, 0 */
        *r3 = 0;
        return 1;
    case 257:     /* NtYieldExecution(): Full Auto's spin waits (823383f0, 8233da08). The host thread yields; STATUS_NO_YIELD_PERFORMED (0x40000024) when
                   * no other thread was ready, as the kernel answers */
        *r3 = SwitchToThread() ? 0 : 0x40000024u; /* not the tick: the game's own yield */
        return 1;
    case 283: {   /* RtlCompareMemoryUlong(source, length, pattern): the bytes from source, in whole 32-bit words, that equal pattern before the first that
                   * does not. Full Auto's 82339c50 and 8233a190 (its heap checks a freed block's fill) */
        u32 p = (u32)a->r[0], n = (u32)a->r[1] & ~3u, v = (u32)a->r[2], i;
        for (i = 0; i < n && rd32(p + i) == v; i += 4) {}
        *r3 = i;
        return 1;
    }
    case 16: {    /* ExGetXConfigSetting(category, setting, buffer, size, u16 *size needed): Full Auto, first stop under its start-up, (3, 0x0A, a
                   * 4-byte block): the user category's video flags. The user category's 4-byte settings, as a console set up in English in the
                   * US with a widescreen HD display (XGetVideoMode, xam#977, answers wide 1280x720): time zone bias 0 (1), language English (9 = 1),
                   * video flags widescreen (0x0A = 0x40000), audio flags (0x0B = 0x10001), retail flags (0x0C = 0x40), country US (0x0E = 103), parental
                   * controls none (0x0F = 0). Any other: STATUS_INVALID_PARAMETER_2, as for a setting the console lacks */
        u32 cat = (u32)a->r[0], set = (u32)a->r[1], buf = (u32)a->r[2], room = (u32)a->r[3], need = (u32)a->r[4], v;
        if (cat != 3) { *r3 = 0xC00000F0u; return 1; }
        switch (set) {
        case 0x01: v = 0; break;
        case 0x09: v = 1; break;
        case 0x0A: v = 0x40000u; break;
        case 0x0B: v = 0x10001u; break;
        case 0x0C: v = 0x40u; break;
        case 0x0E: v = 103; break;
        case 0x0F: v = 0; break;
        default:
            port_log("import krnl#16 ExGetXConfigSetting (%u, %#x) not known: invalid parameter\n", cat, set);
            *r3 = 0xC00000F0u;
            return 1;
        }
        if (need) wr16(need, 4);
        if (buf && room < 4) { *r3 = 0xC0000023u; return 1; }   /* STATUS_BUFFER_TOO_SMALL */
        if (buf) wr32(buf, v);
        *r3 = 0;
        return 1;
    }
    case 198: {   /* MmQueryStatistics(MM_STATISTICS *): Full Auto, first stop under its start-up with a stack block. The block's own length word must
                   * be 0x68 (26 words), else STATUS_INVALID_PARAMETER, as the kernel checks. The console's 512 MB in 4 KB pages: the title's share
                   * free (448 MB), the kernel's, the rest the title's own. Counts of the kit's reserve would differ run to run; these do not */
        u32 p = (u32)a->r[0], i;
        if (rd32(p) != 0x68u) { *r3 = 0xC000000Du; return 1; }
        for (i = 4; i < 0x68u; i += 4) wr32(p + i, 0);
        wr32(p + 0x04, 0x20000u);      /* TotalPhysicalPages */
        wr32(p + 0x08, 0x100u);        /* KernelPages */
        wr32(p + 0x0c, 0x1C000u);      /* TitleAvailablePages */
        wr32(p + 0x10, 0x40000000u);   /* TitleTotalVirtualMemoryBytes */
        wr32(p + 0x18, 0x3F00u);       /* TitlePhysicalPages */
        wr32(p + 0x64, 0x1FFFFu);      /* HighestPhysicalPage */
        *r3 = 0;
        return 1;
    }
    case 294: {   /* RtlFillMemoryUlong(destination, length, pattern): whole 32-bit words */
        u32 p = (u32)a->r[0], n = (u32)a->r[1] & ~3u, v = (u32)a->r[2], i;
        for (i = 0; i < n; i += 4) wr32(p + i, v);
        *r3 = 0;
        return 1;
    }
    case 212: {   /* NtCreateMutant(HANDLE *out, attributes, initial owner): Soulcalibur IV (XDK 6534), first stop 8270ddfc (CreateMutex) under 82546990 on its
                   * start-up. A guest thread is a host thread, so the host mutex's owner is the kernel's: recursive, released only by its owner */
        HANDLE h = CreateMutexA(NULL, (u32)a->r[2] != 0, NULL);
        if (!h) xb_stop("import_failed", "CreateMutex", GetLastError());
        wr32((u32)a->r[0], handle_new(h));
        *r3 = 0;
        return 1;
    }
    case 242: {   /* NtReleaseMutant(handle, s32 *previous count): the pair of 212. The host does not tell the previous count: a release by the owner
                   * answers 0 there (the count the XDK's ReleaseMutex ignores); by another thread STATUS_MUTANT_NOT_OWNED, as the kernel does */
        HANDLE h = host_handle((u32)a->r[0]);
        WS_SIGNAL(h);
        if (!ReleaseMutex(h)) { *r3 = 0xC0000046u; return 1; }
        if ((u32)a->r[1]) wr32((u32)a->r[1], 0);
        *r3 = 0;
        return 1;
    }
    case 251: {   /* NtSignalAndWaitForSingleObjectEx(signal, wait, mode, alertable, s64 *timeout): one step on the host as on the console. The signalled
                   * object may be an event, a semaphore or a mutant (all host objects here); the answer as 253's, 0x80 for an abandoned mutant */
        HANDLE s = host_handle((u32)a->r[0]), w = host_handle((u32)a->r[1]);
        u32 tp = (u32)a->r[4];
        DWORD ms = INFINITE, got;
        if (tp) { s64 t = (s64)rd64(tp); ms = t >= 0 ? 0 : (DWORD)((-t + 9999) / 10000); }
        WS_SIGNAL(s);
        got = SignalObjectAndWait(s, w, ms, FALSE);
        if (got == WAIT_FAILED) xb_stop("wait_object", "the host's signal and wait failed", GetLastError());
        if ((u32)a->r[3] && got == WAIT_TIMEOUT && xb_apc_run(a)) { *r3 = STATUS_USER_APC_; return 1; }
        *r3 = got == WAIT_TIMEOUT ? 0x102u : got;
        return 1;
    }
    case 205:     /* NtCancelTimer(handle, u8 *current state): the pair of 250. The host does not tell a timer's state without consuming it, and the
                   * XDK's CancelWaitableTimer passes none: not signalled */
        *r3 = CancelWaitableTimer(host_handle((u32)a->r[0])) ? 0u : XB_STATUS(0xC0000001u);
        if ((u32)a->r[1]) wr8((u32)a->r[1], 0);
        return 1;
    }
    return 0;
}

static int xam2_call(const XbImp *imp, const TcArgs *a, u64 *r3)
{
    switch (imp->ord) {
    case 400: {   /* XamInputGetCapabilities(user, flags, XINPUT_CAPABILITIES *): Full Auto, first stop under its start-up, (0, 1 = gamepads only, a
                   * stack block). A pad connected as XamInputGetState (401) answers: a gamepad (type 1, sub-type 1) whose every button, trigger, stick
                   * and both motors report full range; the 20-byte record, big endian. Else ERROR_DEVICE_NOT_CONNECTED */
        u32 c = (u32)a->r[2], i;
        XbPadState p;
        if (!xb_pad_state((u32)a->r[0], &p)) { *r3 = 0x48Fu; return 1; }
        wr8(c, 1), wr8(c + 1, 1), wr16(c + 2, 0);
        wr16(c + 4, 0xF3FFu), wr8(c + 6, 0xFF), wr8(c + 7, 0xFF);   /* every button the pad has (bits 10 and 11 unused) */
        for (i = 8; i < 16; i += 2) wr16(c + i, 0xFFFFu);
        wr16(c + 16, 0xFFFFu), wr16(c + 18, 0xFFFFu);
        *r3 = 0;
        return 1;
    }
    case 422: {   /* XamLoaderSetLaunchData(data, size): kept for XamLoaderGetLaunchData; 0 is success */
        u32 i, n = (u32)a->r[1] < sizeof s_launch ? (u32)a->r[1] : (u32)sizeof s_launch;
        for (i = 0; i < n; i++) s_launch[i] = rd8((u32)a->r[0] + i);
        s_launch_n = n, s_launch_set = 1;
        *r3 = 0;
        return 1;
    }
    case 423:     /* XamLoaderGetLaunchDataSize(u32 *size): Kameo, first stop 820b7f60 under 820b8058 at start-up. The size 422 kept, else ERROR_NOT_FOUND
                   * (0x490) as for a title started from the dashboard, as 424 answers */
        if (!s_launch_set) { *r3 = 0x490u; return 1; }
        wr32((u32)a->r[0], s_launch_n);
        *r3 = 0;
        return 1;
    case 424: {   /* XamLoaderGetLaunchData(buffer, size): Full Auto, first stop under its start-up (r4 0x3fc). A title started from the dashboard has
                   * none: ERROR_NOT_FOUND (0x490), as the console answers */
        u32 i, n = (u32)a->r[1] < s_launch_n ? (u32)a->r[1] : s_launch_n;
        if (!s_launch_set) { *r3 = 0x490u; return 1; }
        for (i = 0; i < n; i++) wr8((u32)a->r[0] + i, s_launch[i]);
        *r3 = (u32)a->r[1] < s_launch_n ? 0xEAu : 0u;   /* ERROR_MORE_DATA when the buffer is smaller than the data */
        return 1;
    }
    case 504:     /* XMsgCancelIORequest(overlapped, wait): Kameo, first stop 826c1c70 under 826c2380 (from 822b1ed0 at start-up), r4 1. The kit completes every
                   * request at once (503, 508), so none is pending to cancel: success, as for a request already done */
        *r3 = 0;
        return 1;
    case 780:     /* XamVoiceCreate(user, flags, void **voice): Kameo, first stop 826c2380's caller under 822b1ed0 at start-up, user 0, flags 0xf. The port has no
                   * headset or voice device: no voice object and ERROR_DEVICE_NOT_CONNECTED, as the console answers for a pad without a headset */
        if ((u32)a->r[2]) wr32((u32)a->r[2], 0);
        *r3 = 0x48Fu;
        return 1;
    case 781:     /* XamVoiceHeadsetPresent(voice): Kameo, first stop 826cf5ec right after 780 gave no voice (r3 0). No headset: 0 */
    case 782:     /* XamVoiceSubmitPacket(voice, ...): no voice object to send through: nothing sent, 0 */
    case 783:     /* XamVoiceClose(voice): the voice 780 never made: nothing to close */
        *r3 = 0;
        return 1;
    case 530:     /* XamUserCheckPrivilege(user, privilege, BOOL *result): Kameo, first stop 826cedac at start-up (user 0, privilege 0xfc, communications).
                   * The kit's one profile is local, signed in without Live (528): it holds no Live privilege, so FALSE; the other users are signed out:
                   * ERROR_NO_SUCH_USER, as 522 answers them */
        if ((u32)a->r[0]) { *r3 = 0x525u; return 1; }
        wr32((u32)a->r[2], 0);
        *r3 = 0;
        return 1;
    case 425:     /* XamLoaderTerminateTitle(): the title ends itself (Full Auto's main, 82338758) */
        port_exit("the game returned to the dashboard", 0);
        return 1;
    }
    return 0;
}
