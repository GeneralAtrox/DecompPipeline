/* Type 9 visibility queries in XDK 3529. Begin/End run in submission order.
 * The passed sample count is exposed as the difference of the last two result
 * words, which is the visibility value the SDK caller reads. */
static int query_call_3529(u32 target)
{
    return target == 0x82465048u || target == 0x824650d0u ||
           target == 0x824652f0u || target == 0x824654f0u;
}

static int entry_query_3529(u32 target, const TcArgs *a, u64 *r3)
{
    u32 query = (u32)a->r[0], arg = (u32)a->r[1];
    u32 refs;
    u64 samples;
    switch (target) {
    case 0x82465048u:
        query = xb_alloc_block(0x98u, 16u);
        if (query) {
            wr32(query, (u32)a->r[0]);
            wr32(query + 4, 9);
            wr32(query + 0xc, 1);
            wr32(query + 0x10, 1);
            wr32(query + 0x90, 1);
            wr32(query + 0x94, 1);
        }
        *r3 = query;
        return 1;
    case 0x824650d0u:
        refs = rd32(query + 0xc);
        if (refs) wr32(query + 0xc, --refs);
        if (!refs) {
            xb_gpu_query_release(query);
            xb_free_block(query);
        }
        *r3 = refs;
        return 1;
    case 0x824652f0u:
        if (arg == 2u || arg == 1u) xb_gpu_query_issue(query, arg == 2u);
        *r3 = 0;
        return 1;
    case 0x824654f0u:
        if (!guest_readable(arg, 16)) xb_stop("d3d_query", "unreadable visibility result buffer", arg);
        samples = 0;
        *r3 = !xb_gpu_query_result(query, &samples);
        wr32(arg, 0);
        wr32(arg + 4, 0);
        wr32(arg + 8, samples > UINT_MAX ? UINT_MAX : (u32)samples);
        wr32(arg + 0xc, 0);
        return 1;
    default:
        return 0;
    }
}
