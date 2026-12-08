// Listed hardware ops (project.json "hw_ops", core/hw_ops.py): a function whose only parts C cannot express are single
// hardware operations the project lists with evidence. Not a script itself. TcPrepare reads script arg 11 and checks
// the body (check: every hardware op TcCatalog counts is a listed one, else the function stays unsupported); the
// oracle models each listed op, and the function is judged on everything else:
//   read R  a load from the hardware register R (a pool constant used as an address) returns the target's fixed
//           value for it (target.json "hw_reads": Spawn 8c04f4c0 reads the system bus revision 0xa05f689c, 0xB on a
//           retail Dreamcast). TcFold serves it; the C reads it with tc_hw_read32(R); vectors.txt header line
//           "Y R value". A store to R, unless also listed as a write, stays a write outside RAM (refused).
//   write R a store to the hardware register R is logged as a W line and compared, as the P4 cache-array stores are
//           (TcExit.p4, tc_p4.c): Spawn 8c058620 acknowledges interrupts at 0xa05f6900. The C stores with
//           tc_hw_write32(R, v) / tc_hw_write16(R, v); compare.named_words judges the register's words.
//   gbr     ldc/stc (and .l) of GBR: GBR is state, 0 at entry, compared at exit (expected.txt "GB value"); the C
//           writes it with sh4_ldc_gbr(v) and reads it with sh4_stc_gbr(); vectors.txt header line "Z".
//   bl      an ldc setting SR.BL (exceptions blocked: Spawn 8c0583b0 sets up the interrupt tables with them blocked).
//           Nothing raises an exception in the test run or the C, so TcSr allows it; SR.RB stays refused.
//   cache   ocbi / ocbp / ocbwb @Rn: no-ops in the test run (callbacks) and in C (sh4_ocbi, sh4_ocbp, sh4_ocbwb).
//           Memory is modelled coherent: what the cache would write back is already in RAM. ocbi on hardware drops a
//           dirty line instead; the evidence must say the line holds nothing the code wrote through the cache.
//   vram    a load from the video memory window 0xa5000000..0xa57fffff returns a fixed function of the address
//           (TcBase.vramWord), served here instead of a read fault; the C reads it as any load (runners: header line v)
//   area5   a load from area 5 (TcBase.area5: external devices, nothing answers on a retail Dreamcast) returns 0
//           (Flycast sh4_mem.cpp ReadMem_extdev_T), served here instead of a read fault; the C reads it as any
//           load (the runners: header line y). Power Stone 2 8c0454a0 reads there through its own r15.
// Automatic (arg 11 "auto:" and the target's hw_reads items, core/hw_ops.arg, for a function the catalog counts
// hardware ops in and the project lists none): derive makes the listing from the body itself, game-agnostically, when
// every op is one of these, else none (as before):
//   reads   a load from a register the target names a value for (target.json "hw_reads"), as "read R" above
//   store   the on-chip and system-bus register blocks the port keeps as plain storage (guest_mem.c: P4 CCN, UBC,
//           BSC, DMAC, CPG, RTC, INTC, TMU, SCI, SCIF, 64 KB each; physical 0x005f0000..0x005fffff, the system bus,
//           G1/G2 and PowerVR registers): a store is logged as a W line and compared; a load returns the bytes the run
//           stored there, else a fixed function of the address (TcBase.vramWord). The C loads and stores them as
//           memory (rd32/wr32: the port's storage); the runner does the same (header line h, tc_p4.c)
//   gbr, vbr  GBR and VBR moves: state. VBR is 0x8c00f400 at entry (where IP.BIN's bootstrap leaves it, as the port's
//           sh4_rt.c), compared at exit (VB) as GBR (GB); the C uses sh4_stc_vbr / sh4_ldc_vbr; header line B
//   cache   ocbp and ocbwb (not ocbi: dropping a dirty line is not a no-op), as "cache" above
// Static per prepare, as TcBase.sqWindow: TcPrepare sets `on` for every prepare (null: nothing listed, as before).
import ghidra.app.emulator.EmulatorHelper;
import ghidra.pcode.emulate.BreakCallBack;
import ghidra.pcode.pcoderaw.PcodeOpRaw;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import java.util.*;

final class TcHw {
    static TcHw on;  // the function being prepared, or null
    final TreeMap<Long, Long> reads = new TreeMap<>();  // listed register -> the target's value
    final TreeSet<Long> writes = new TreeSet<>();  // listed registers stored to
    boolean atExit;  // TcExit is logging the writes
    boolean gbr, bl, cache, area5, vram;
    boolean auto, store, vbr;  // derive's: an automatic listing, register blocks as storage, VBR state
    final TreeMap<Long, Long> cand = new TreeMap<>();  // auto: the target's registers with a value (hw_reads)
    final Map<Long, Byte> stored = new HashMap<>();  // store: the bytes this run stored in the register blocks
    static final long VBR = 0x8c00f400L;  // VBR at entry (vbr)
    static final long[] BLOCKS = {0xff000000L, 0xff200000L, 0xff800000L, 0xffa00000L, 0xffc00000L, 0xffc80000L,
        0xffd00000L, 0xffd80000L, 0xffe00000L, 0xffe80000L};

    // Script arg 11: "-", or "hw" then "_"-separated items: "r" + register + "." + value (8 hex digits each),
    // "w" + register, "gbr", "bl", "cache" (core/hw_ops.arg; no ",;= ": analyzeHeadless.bat splits arguments at them).
    static TcHw parse(String a) {
        if (a != null && a.startsWith("auto")) {
            TcHw h = parse("hw" + a.substring(4));
            h.cand.putAll(h.reads);
            h.reads.clear();
            h.auto = true;
            return h;
        }
        if (a == null || !a.startsWith("hw")) return null;
        TcHw h = new TcHw();
        for (String it : a.substring(2).replaceFirst("^:", "").split("_")) {
            if (it.equals("gbr")) h.gbr = true;
            else if (it.equals("bl")) h.bl = true;
            else if (it.equals("cache")) h.cache = true;
            else if (it.equals("z5")) h.area5 = true;
            else if (it.equals("zv")) h.vram = true;
            else if (it.startsWith("r") && it.contains(".")) {
                String[] p = it.substring(1).split("\\.");
                h.reads.put(Long.parseLong(p[0], 16), Long.parseLong(p[1], 16));
            } else if (it.startsWith("w")) h.writes.add(Long.parseLong(it.substring(1), 16));
            else if (!it.isEmpty()) throw new IllegalArgumentException("hw_ops arg: unknown item " + it);
        }
        return h;
    }

    static boolean gbrOp(Instruction in) {
        return ctrlOp(in, "gbr");
    }

    // A register block kept as storage (store): an on-chip module's 64 KB in P4, or the system bus block in P0..P3.
    static boolean block(long a) {
        if (a >= 0xe0000000L) {
            for (long b : BLOCKS) if (a >= b && a < b + 0x10000L) return a < 0xff000038L || a >= 0xff000040L;  // not QACR
            return false;
        }
        return (a & 0x1fffffffL) >= 0x005f0000L && (a & 0x1fffffffL) < 0x00600000L;
    }

    // TcPrepare, for an automatic listing: the listing the body's own hardware ops make (class comment), or null when
    // one of them is not of those kinds (the function is prepared as before: its runs fault there).
    static TcHw derive(TcHw h, TcBase o, AddressSetView body) {
        if (h == null || !h.auto) return h;
        for (Instruction in : o.listing.getInstructions(body, true)) {
            String m = in.getMnemonicString().toLowerCase().replaceFirst("^_", "");
            String text = in.toString().toLowerCase();
            if (gbrOp(in)) h.gbr = true;
            else if (ctrlOp(in, "vbr")) h.vbr = true;
            else if (m.equals("ocbp") || m.equals("ocbwb")) h.cache = true;
            else if (TcCatalog.SYS.contains(m) && !TcCatalog.isSrOp(m, text)) return null;
            Long pv = m.equals("mov.l") ? o.poolValue(in) : null;
            if (pv == null) continue;
            long v = pv >= 0x0c000000L && pv < 0x0d000000L ? pv | 0x80000000L : pv;
            String[] ops = text.split(",");
            String dst = ops[ops.length - 1].trim();
            if (!TcCatalog.isHw(v) || TcCatalog.isSq(v) || !dst.startsWith("r")
                || !TcCatalog.usedAsAddress(o.listing, in, dst, body)) continue;
            if (h.cand.containsKey(v)) h.reads.put(v, h.cand.get(v));
            else if (block(v)) h.store = true;
            else return null;
        }
        return h.gbr || h.vbr || h.cache || h.store || !h.reads.isEmpty() ? h : null;
    }

    // TcFold.setChunk: a store into the register blocks (store) is kept for the run's later loads.
    void stored(long off, int size, byte[] val) {
        if (!store) return;
        for (int i = 0; i < size; i++) if (block(off + i)) stored.put(off + i, val[i]);
    }

    static boolean ctrlOp(Instruction in, String reg) {
        String m = in.getMnemonicString().toLowerCase().replace("_", "");
        if (!m.matches("(ldc|stc)(\\.l)?")) return false;
        String t = in.toString().toLowerCase().replace("_", "");
        String[] ops = t.substring(t.indexOf(' ') + 1).split(",");
        return (m.startsWith("ldc") ? ops[ops.length - 1] : ops[0]).trim().equals(reg);
    }

    // meta.json "sh4_special" (core/agent.py: the helper for each): "ldc gbr", "stc gbr", "ocbi", ... for a listed op.
    String special(Instruction in) {
        String m = in.getMnemonicString().toLowerCase().replace("_", "");
        if (gbr && gbrOp(in)) return m.substring(0, 3) + " gbr";
        if (vbr && ctrlOp(in, "vbr")) return m.substring(0, 3) + " vbr";
        return cache && m.matches("ocbi|ocbp|ocbwb") ? m : null;
    }

    // null, or the first hardware op in the body the listing does not name: a TcCatalog.SYS instruction other than
    // the SR moves (TcSr) and the listed GBR moves and cache ops, or a hardware pool constant (outside the store
    // queues) used as an address that is not a listed register. The same ops TcCatalog counts as sys_ops and hw_refs.
    String check(TcBase o, AddressSetView body) {
        for (Instruction in : o.listing.getInstructions(body, true)) {
            String m = in.getMnemonicString().toLowerCase().replaceFirst("^_", "");
            String text = in.toString().toLowerCase();
            if (TcCatalog.SYS.contains(m) && !TcCatalog.isSrOp(m, text) && special(in) == null) {
                return "hardware op " + text + " at " + TcBase.hex(in.getAddress().getOffset()) + " is not listed";
            }
            Long pv = m.equals("mov.l") ? o.poolValue(in) : null;
            if (pv == null) continue;
            long v = pv >= 0x0c000000L && pv < 0x0d000000L ? pv | 0x80000000L : pv;
            String[] ops = text.split(",");
            String dst = ops[ops.length - 1].trim();
            if (vram && v >= 0xa5000000L && v < 0xa5800000L) continue;  // the window's base: "read vram" lists it
            if (TcCatalog.isHw(v) && !TcCatalog.isSq(v) && dst.startsWith("r") && !reads.containsKey(v) && !(store && block(v))
                && !writes.contains(v) && TcCatalog.usedAsAddress(o.listing, in, dst, body)) {
                return "hardware register " + TcBase.hex(v) + " at " + TcBase.hex(in.getAddress().getOffset())
                    + " is not listed";
            }
        }
        return null;
    }

    // TcFold: the bytes of a load inside one listed register (little endian), else null.
    byte[] read(long off, int size) {
        if (atExit && written(off, off + size)) return null;  // TcExit logs what was stored, not the read value
        if (area5 && TcBase.area5(off, size)) return new byte[size];  // area 5: 0 ("read area5")
        if (vram && TcBase.vram(off, size)) return TcBase.vramBytes(off, size);  // video memory ("read vram")
        Map.Entry<Long, Long> e = reads.floorEntry(off);
        if ((e == null || off + size > e.getKey() + 4) && store && block(off) && block(off + size - 1)) {
            byte[] b = TcBase.vramBytes(off, size);  // the block's fixed content, under what the run stored
            for (int i = 0; i < size; i++) b[i] = stored.getOrDefault(off + i, b[i]);
            return b;
        }
        if (e == null || off + size > e.getKey() + 4) return null;
        byte[] b = new byte[size];
        for (int i = 0; i < size; i++) b[i] = (byte) (e.getValue() >> (8 * (off - e.getKey() + i)));
        return b;
    }

    // TcExit.p4, TcLoads.storeOutside: a written range [lo, hi) inside one listed register (its 4 bytes).
    static boolean written(long lo, long hi) {
        Long r = on == null ? null : on.writes.floor(lo);
        return r != null && hi <= r + 4 || on != null && on.store && block(lo) && block(hi - 1);
    }

    // TcOracle: listed cache ops do nothing (the SLEIGH's pcodeops; without a callback the emulator stops there).
    static void callbacks(EmulatorHelper emu) {
        if (on == null || !on.cache) return;
        for (String name : new String[] {"CacheBlockInvalidate", "CacheBlockPurge", "CacheBlockWriteBack"}) {
            emu.registerCallOtherCallback(name, new BreakCallBack() {
                @Override
                public boolean pcodeCallback(PcodeOpRaw op) {
                    return true;
                }
            });
        }
    }

    // meta.json "hw_ops" (core/agent.py tells the C how to write each listed op; core/compare judges the writes).
    // "writes" and "cache" only when listed: a listing of reads, gbr and bl alone keeps the meta it had before them.
    String meta() {
        StringBuilder s = new StringBuilder(), w = new StringBuilder();
        for (Map.Entry<Long, Long> e : reads.entrySet()) {
            if (s.length() > 0) s.append(", ");
            s.append('"').append(TcBase.hex(e.getKey())).append("\": \"").append(TcBase.hex(e.getValue())).append('"');
        }
        for (long r : writes) w.append(w.length() > 0 ? ", " : "").append('"').append(TcBase.hex(r)).append('"');
        return "{\"reads\": {" + s + "}" + (writes.isEmpty() ? "" : ", \"writes\": [" + w + "]") + ", \"gbr\": " + gbr
            + (auto ? ", \"auto\": true" : "") + (store ? ", \"store\": true" : "") + (vbr ? ", \"vbr\": true" : "")
            + ", \"bl\": " + bl + (cache ? ", \"cache\": true" : "") + (area5 ? ", \"area5\": true" : "") + (vram ? ", \"vram\": true" : "") + "}";
    }

    // TcOracle, at each run's entry: VBR's value (vbr), and nothing stored yet.
    static void enter(EmulatorHelper emu) {
        if (on == null) return;
        on.stored.clear();
        if (on.vbr) emu.writeRegister("VBR", java.math.BigInteger.valueOf(VBR));
    }

    // vectors.txt header lines (before the first vector): Y per listed register, Z for GBR state, h for the register
    // blocks as storage, B for VBR state.
    static String header() {
        if (on == null) return "";
        StringBuilder s = new StringBuilder();
        for (Map.Entry<Long, Long> e : on.reads.entrySet()) {
            s.append("Y ").append(TcBase.hex(e.getKey())).append(' ').append(TcBase.hex(e.getValue())).append('\n');
        }
        s.append(on.store ? "h\n" : "").append(on.vbr ? "B\n" : "");
        return s.append(on.gbr ? "Z\n" : "").append(on.area5 ? "y\n" : "").append(on.vram ? "v\n" : "").toString();
    }

    // expected.txt lines IM (TcSr.exit), GB (Result.gbr, -1 without the listing), FS, FC (TcFpscr.exit) and FN
    // (TcTrack.exit), each or "".
    static String exit(TcOracle.Result r) {
        return TcSr.exit(r.imask) + (r.gbr < 0 ? "" : "GB " + TcBase.hex(r.gbr) + "\n")
            + (r.vbr < 0 ? "" : "VB " + TcBase.hex(r.vbr) + "\n") + TcFpscr.exit(r.fs) + TcTrack.exit(r.tr);
    }
}
