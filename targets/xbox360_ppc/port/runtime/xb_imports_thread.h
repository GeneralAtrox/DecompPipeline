/* xb_imports_krnl.h's krnl_call, ExCreateThread (one translation unit with xb_imports.c, for its helpers; here for the 400-line cap) */

/* ExCreateThread(HANDLE *out, stack size, u32 *id out, xapi start-up, start, context, flags): first stop 82329534, r3 a stack
 * slot, r4 0, r5 0, r6 821bb250. The start-up is the game's own wrapper: it takes the start and the context in r3 and r4 and
 * calls the start. Flag bit 0 is created suspended (the kernel's X_CREATE_SUSPENDED); the top byte is a processor mask: the
 * host places the thread, the block says that processor */
static int ex_create_thread(const TcArgs *a, u64 *r3)
{
    u32 stack = (u32)a->r[1] < 0x40000u ? 0x40000u : (u32)a->r[1], pcr;
    u32 xapi = (u32)a->r[3], start = (u32)a->r[4], ctx = (u32)a->r[5], flags = (u32)a->r[6];
    XbThread *t = (XbThread *)malloc(sizeof *t);
    DWORD id;
    HANDLE h;
    t->entry = xapi ? xapi : start;
    t->start = start;
    t->r3 = xapi ? start : ctx;
    t->r4 = xapi ? ctx : 0;
    t->sp = xb_alloc(stack) + stack - 0x100u;
    h = CreateThread(NULL, 16u << 20, guest_thread, t, CREATE_SUSPENDED | STACK_SIZE_PARAM_IS_A_RESERVATION, &id);
    if (!h) xb_stop("import_failed", "CreateThread", GetLastError());
    pcr = new_processor_block(id);
    t->pcr = pcr;
    set_processor(pcr, flags >> 24);
    if ((u32)a->r[0]) {
        u32 g = handle_new(h);
        wr32((u32)a->r[0], g);
        if (s_thread_pcr_n < 64) s_thread_pcr[s_thread_pcr_n].handle = g, s_thread_pcr[s_thread_pcr_n++].pcr = pcr;
    }
    if ((u32)a->r[2]) wr32((u32)a->r[2], id);
    port_log("import ExCreateThread start %08x context %08x flags %x stack %x: guest thread %u\n", start, ctx, flags, stack, id);
    if (!(flags & 1u)) ResumeThread(h);
    *r3 = 0;
    return 1;
}
