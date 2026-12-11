// Data seeded as code: functions whose code cannot run. A function whose straight-line code from its entry (before
// any branch, call or return) runs into bytes that are no instruction is data that happened to decode for a word or
// two: a literal-pool constant (Toy Commander 8c058c40 holds 0x8c06d028, read by the mov.l at 8c058bfa) or a record
// whose 0x7fff decodes as `add #-1,r15`, the frame allocation TcSeed takes for a prologue (Spawn overlay 8c567ca8,
// pointed to by a table at 8c560e40). An entry something calls or jumps to is kept whatever follows it.
// The oracle refuses such a function (TcOracle.entersCallee: it executes the non-instruction); before that guard its
// run left the "body" as if calling the next bytes, and a two-line C function matched it.
// Pool words can also decode cleanly up to an rts: Spawn 8c056594 holds 0x0c361fd8 0x8c05fec0 ..., the literal pool
// of 8c056540 (its `mova` points 0x14 bytes before it and @(disp,r14) loads read it), and kept as a function it made
// every oracle run of 8c056540 fault on reading machine code (R8). So an entry nothing branches to whose first two
// words are RAM pointers is data too when it lies in another function's literal pool: within 0x40 bytes after a
// `mova` target past that function's body, or read by a PC-relative mov.l/mov.w (poolWord). A branch to such an
// entry from its own body is garbage too (Power Stone 2 8c17d898: its words decode into code reaching the pool at
// 8c17d7bc, whose `bf 8c17d898` jumps back), so only a branch from outside the body keeps a pool word.
//
// Words the SH-4 has no instruction for, which Ghidra decodes: its SuperH4 fsca pattern (OP_0=0xF & DRN_0 &
// OP_4=0xFD) leaves bit 8 free, so 0xF7FD and 0xFFFD read as `fsca`; the manual's fsca is 1111nnn011111101 and the
// console raises an illegal-instruction exception there (the translator's decoder reads them as illegal, so the
// decode check fails). Dynamite Cop 8c010028: 108 words of 0xFFFD fill after the boot stub, reached only by the
// dead `bra` at 8c010018 (TcDead's), were one "function" with the boot trampoline at 8c010100 that Ghidra flowed into.
// Every such word inside a function is cleared (fix); a function whose entry is one is removed (with its thunks:
// Dynamite Cop's dead `bra 8c010028; nop` at 8c010018 goes too, a jump into the fill), the others get
// their body recomputed, and real code Ghidra reached only by falling through the words becomes its own function.
// The language is not patched: that changes the Ghidra identity every Dreamcast oracle stamp holds (core/oracle_stamp.py).
//
// The same holds for code whose own flow needs a non-instruction (needsNonCode): a branch or call with no decodable
// delay slot, a bsr/bra/bt/bf whose target is no instruction, or a fall into non-instructions past a conditional
// branch (past a call it proves nothing: the callee may not return). PenPen's float tables at 8c086f00-8c089000
// decoded as scattered "functions" (8c087ef4 `bsr 8c087354`, a zero word; 8c082c98 `bsrf r0` and no slot), none
// testable. A function whose entry holds no instruction at all goes too, and one with a slotless branch even when
// something branches to its entry (only other such data does). "fix" repeats until nothing is found:
// clearing one removes its branches, and what only they reached is judged again (8c088e0c `bra 8c0885b2`).
//
// Three more forms of the same, PenPen's last out-of-body faults (2026-12-05), each kept alive by a reference that
// is itself part of the garbage or a guess:
//  - the straight line is followed through a `bra` (jumpsOn): 8c0879d8, four words of the same float table, ends in
//    `bra 8c086f38`, whose line calls 8c087d72, no instruction. What runs from the entry needs the non-instruction
//    wherever the jump leads, and its `bra` was the one flow reference that kept 8c086f38 (b717 c351 = -55.96f twice);
//  - a delayed branch anywhere in the body whose slot holds no instruction and decodes as none (slotlessIn), in a
//    function nothing outside it branches to: 8c088e0c, reached by one data word, loops back by `bra 8c0885b2` to a
//    `bsr` at 8c0885b6 with no slot. Its whole body is cleared. A slot that would decode (Ghidra refused it for a
//    conflict that a later fixup clears) proves nothing and is left;
//  - an entry code reads as data (a READ reference) that holds a RAM pointer, reached by no direct branch or call:
//    8c23d4a0 = 0x8c01212a, the first word of a table of constructors 8c0164c4 walks (`mov.l @r14,r1; jsr @r1`).
//    Ghidra's constant propagation put the call reference on the table's address, not on the word read from it, and
//    made the function. The reference is a guess about a register, so it does not keep the word; it is deleted.
//
// Script args: 0 "report" or "fix", 1 output file: one line per such function: entry, instructions, the first
// non-instruction address (or "pool: <why>"), the references to the entry, and the 16 words from the entry.
// "fix" removes those functions and clears their instructions, so the bytes are undefined again (TcSeed.create no
// longer seeds such code). Runs on the master before every TcCatalog (core/ghidra.py), like TcSwitch.
//@category DecompPipeline
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import java.io.*;
import java.util.*;

public class TcPrune extends GhidraScript {
    static final int MAX_STRAIGHT = 64;

    /** The first address the straight-line code from `entry` falls into that is no instruction, or null. `last`
     *  receives the last instruction of that code. */
    static Address runsIntoNonCode(Listing listing, Address entry, Instruction[] last) {
        Instruction in = listing.getInstructionAt(entry);
        for (int n = 0; in != null && n < MAX_STRAIGHT; n++) {
            last[0] = in;
            FlowType ft = in.getFlowType();
            if (ft.isJump() || ft.isCall() || ft.isTerminal() || in.getDelaySlotDepth() > 0) return null;
            Address next = in.getFallThrough();
            if (next == null) return null;
            in = listing.getInstructionAt(next);
            if (in == null) return next;
        }
        return null;
    }

    boolean slotless;  // needsNonCode's answer is a missing delay slot: no reference to the entry can make that run

    /** The first address the code from `entry` needs that is no instruction (see the header), or null. */
    Address needsNonCode(Listing listing, Address entry, Instruction[] last) {
        boolean[] noSlot = new boolean[1];
        Address bad = needsNonCode(currentProgram, entry, last, noSlot);
        slotless = noSlot[0];
        return bad;
    }

    /** Decodes the bytes at `entry` following their flows. False when nothing decodes, or the code cannot run and
     *  pass() would remove a function made of it: then everything this decode reached is cleared again. TcOrphans
     *  made a function of each such table entry and this script removed it, in every census run (PenPen: ten words
     *  of its float and index tables at 8c07f83c..8c096bec that a run of pointer words names), and what the decode
     *  had reached past the entry's own line stayed as code in no function whose branches kept other data alive
     *  (8c0885b2 `bsr 8c0879d8`, reached from 8c088e0c). An entry something branches to is kept, as in pass(). */
    static boolean decodes(Program program, Address entry, ghidra.util.task.TaskMonitor monitor) {
        Listing listing = program.getListing();
        ghidra.app.cmd.disassemble.DisassembleCommand cmd = new ghidra.app.cmd.disassemble.DisassembleCommand(entry, null, true);
        cmd.applyTo(program, monitor);
        if (listing.getInstructionAt(entry) == null) return false;
        Instruction[] last = new Instruction[1];
        boolean[] noSlot = new boolean[1];
        if (needsNonCode(program, entry, last, noSlot) == null) return true;
        boolean flow = false;
        for (Reference r : program.getReferenceManager().getReferencesTo(entry)) flow |= r.getReferenceType().isFlow();
        if (flow && !noSlot[0]) return true;
        AddressSet made = new AddressSet(entry, last[0].getMaxAddress());
        if (cmd.getDisassembledAddressSet() != null) made.add(cmd.getDisassembledAddressSet());
        for (AddressRange r : made) listing.clearCodeUnits(r.getMinAddress(), r.getMaxAddress(), false);
        return false;
    }

    /** The target of `in` when it is a `bra` (Ghidra may type it a call: a flow override on a tail jump), else null. */
    static Address jumpsOn(Program program, Instruction in) {
        try {
            if ((program.getMemory().getShort(in.getAddress()) & 0xf000) != 0xa000) return null;
        } catch (Exception e) {
            return null;
        }
        Address[] to = in.getFlows();
        return to.length == 1 ? to[0] : null;
    }

    /** The slot address of a delayed branch in f's body that holds no instruction and decodes as none, or null. */
    Address slotlessIn(Function f) {
        Listing listing = currentProgram.getListing();
        for (Instruction in : listing.getInstructions(f.getBody(), true)) {
            Address sa = in.getMaxAddress().next();
            if (in.getDelaySlotDepth() == 0 || sa == null || listing.getInstructionContaining(sa) != null) continue;
            try {
                if (new ghidra.app.util.PseudoDisassembler(currentProgram).disassemble(sa) == null) return sa;
            } catch (Exception e) {
                return sa;
            }
        }
        return null;
    }

    /** True when code reads the entry as data, it holds a RAM pointer, and only computed references (a `jsr @rN` /
     *  `jmp @rN` whose register Ghidra guessed) make it code: a table word (see the header). */
    boolean tableWord(Address e) throws Exception {
        boolean read = false;
        for (Reference r : getReferencesTo(e)) {
            RefType t = r.getReferenceType();
            read |= t.isRead();
            if (t.isFlow() && !t.isComputed()) return false;
        }
        return read && e.getOffset() % 4 == 0 && ramPointer(e);
    }

    static Address needsNonCode(Program currentProgram, Address entry, Instruction[] last, boolean[] noSlot) {
        Listing listing = currentProgram.getListing();
        Instruction in = listing.getInstructionAt(entry);
        boolean slotless = false;
        if (in == null) return entry;
        boolean called = false, jumped = false;  // jumped: past a `bra`, no longer the entry's own line
        for (int n = 0; in != null && n < MAX_STRAIGHT; n++) {
            if (!jumped) last[0] = in;
            if (in.getDelaySlotDepth() > 0) {
                Address sa = in.getMaxAddress().next();
                Instruction slot = listing.getInstructionAt(sa);
                slotless = slot == null;
                noSlot[0] = slotless;
                if (slotless) return sa;
                if (!jumped) last[0] = slot;
            }
            for (Address t : in.getFlows())
                if (currentProgram.getMemory().contains(t) && listing.getInstructionAt(t) == null) return t;
            called |= in.getFlowType().isCall() && in.getFallThrough() != null;
            Address next = in.getFallThrough();
            if (next == null) {
                next = jumpsOn(currentProgram, in);
                if (next == null) return null;
                jumped = true;
            }
            in = listing.getInstructionAt(next);
            if (in == null) return called ? null : next;
        }
        return null;
    }

    int word(Address a) throws Exception {
        return currentProgram.getMemory().getShort(a) & 0xffff;
    }

    int wordOrNeg(Address a) {
        try {
            return currentProgram.getMemory().getShort(a) & 0xffff;
        } catch (Exception e) {
            return -1;
        }
    }

    /** A word that folds into main RAM (P0..P2 mirrors): a pointer, as pool words are. */
    boolean ramPointer(Address a) {
        try {
            if (!currentProgram.getMemory().contains(a.add(3))) return false;
            long v = currentProgram.getMemory().getInt(a) & 0x1fffffffL;
            return v >= 0x0c010000L && v < 0x0d000000L;
        } catch (Exception e) {
            return false;
        }
    }

    /** {mova target: the mova} for every mova whose target lies past its own function's body (a literal pool). */
    Map<Long, Address> movaPools() throws Exception {
        Map<Long, Address> out = new HashMap<>();
        FunctionManager fm = currentProgram.getFunctionManager();
        for (Instruction in : currentProgram.getListing().getInstructions(true)) {
            int op = wordOrNeg(in.getAddress());
            if (op < 0 || op >> 8 != 0xc7) continue;
            long t = ((in.getAddress().getOffset() & ~3L) + 4) + (op & 0xff) * 4L;
            Function own = fm.getFunctionContaining(in.getAddress());
            if (own != null && !own.getBody().contains(in.getAddress().getNewAddress(t))) out.put(t, in.getAddress());
        }
        return out;
    }

    /** Why `f` is a literal-pool word seeded as code, or null (see the header). */
    String poolWord(Function f, Map<Long, Address> pools) throws Exception {
        Address e = f.getEntryPoint();
        if (e.getOffset() % 4 != 0 || !ramPointer(e) || !ramPointer(e.add(4))) return null;
        for (Reference r : getReferencesTo(e)) {
            Address from = r.getFromAddress();
            // a reference from outside memory (Ghidra's Entry Point reference, offset 1 of its own space) has no word
            // to read, and add(1) overflows there (Saturn Bomberman with H2HLIBUS at 06002f00)
            if (!from.isMemoryAddress() || !currentProgram.getMemory().contains(from)) continue;
            if (!currentProgram.getMemory().contains(from.add(1))) continue;
            int op = wordOrNeg(from);
            if (op < 0) continue;
            long t = op >> 12 == 0xd ? ((from.getOffset() & ~3L) + 4) + (op & 0xff) * 4L
                : op >> 12 == 0x9 ? from.getOffset() + 4 + (op & 0xff) * 2L : -1;
            if (t == e.getOffset()) return "read by the PC-relative load at " + from;
        }
        FunctionManager fm = currentProgram.getFunctionManager();
        for (long t = e.getOffset() - 0x3c; t <= e.getOffset(); t += 4) {
            Address mova = pools.get(t);
            if (mova == null) continue;
            Function owner = fm.getFunctionContaining(mova);
            boolean between = false;  // another function starting inside the pool before e: e is past the pool
            for (long x = t + 2; x < e.getOffset(); x += 2) between |= fm.getFunctionAt(e.getNewAddress(x)) != null;
            if (owner != null && !owner.equals(f) && !between)
                return "in the literal pool at " + e.getNewAddress(t) + " of the mova at " + mova;
        }
        return null;
    }

    /** A word Ghidra decodes as fsca with bit 8 set: no SH-4 instruction (see the header). */
    boolean looseWord(Instruction in) {
        if (in.getLength() != 2 || !in.getMnemonicString().replace("_", "").equals("fsca")) return false;
        int w = wordOrNeg(in.getAddress());
        return w >= 0 && (w & 0x0100) != 0;
    }

    String words16(Address e) {
        StringBuilder words = new StringBuilder();
        for (int i = 0; i < 16; i++) {
            int w = wordOrNeg(e.add(2L * i));
            words.append(w >= 0 ? String.format("%04x ", w) : "---- ");
        }
        return words.toString().trim();
    }

    String refsTo(Address e) {
        StringBuilder refs = new StringBuilder();
        for (Reference r : getReferencesTo(e))
            refs.append(r.getReferenceType().getName()).append('@').append(r.getFromAddress()).append(' ');
        return refs.length() == 0 ? "none" : refs.toString().trim();
    }

    /** Clears the loose words inside functions (fix) and lists each function holding them; returns the count. */
    int looseWords(PrintWriter pw, boolean fix) throws Exception {
        Listing listing = currentProgram.getListing();
        FunctionManager fm = currentProgram.getFunctionManager();
        TreeSet<Address> loose = new TreeSet<>();
        Map<Function, List<Address>> hit = new LinkedHashMap<>();
        for (Instruction in : listing.getInstructions(true)) {
            Function f = fm.getFunctionContaining(in.getAddress());
            if (f == null || !looseWord(in)) continue;
            loose.add(in.getAddress());
            hit.computeIfAbsent(f, k -> new ArrayList<>()).add(in.getAddress());
        }
        if (loose.isEmpty()) return 0;
        AddressSet before = new AddressSet();
        for (Map.Entry<Function, List<Address>> h : hit.entrySet()) {
            Function f = h.getKey();
            Address first = h.getValue().get(0);
            pw.println(f.getEntryPoint() + "	" + h.getValue().size() + " word(s) Ghidra reads as fsca	" + first
                + ": " + String.format("%04x", word(first)) + " is no SH-4 instruction	" + refsTo(f.getEntryPoint())
                + "	" + words16(f.getEntryPoint()));
            before.add(f.getBody());
        }
        if (!fix) return loose.size();
        for (Function f : hit.keySet()) {
            if (!loose.contains(f.getEntryPoint())) continue;
            Address[] thunks = f.getFunctionThunkAddresses(true);  // Ghidra removes a function's thunks with it
            fm.removeFunction(f.getEntryPoint());
            for (Address t : thunks == null ? new Address[0] : thunks)
                pw.println(t + "	" + listing.getInstructionAt(t) + "	thunk of " + f.getEntryPoint() + ", "
                    + (fm.getFunctionAt(t) == null ? "removed with it" : "kept") + ": its jump lands on no instruction	"
                    + refsTo(t) + "	" + words16(t));
        }
        for (Address a : loose) clearListing(a, a.add(1));
        for (Function f : hit.keySet())
            if (!loose.contains(f.getEntryPoint())) CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor);
        for (Address a : loose) {  // code reached only by falling through the words: a function of its own
            Address n = a.add(2);
            if (loose.contains(n) || listing.getInstructionAt(n) == null || fm.getFunctionContaining(n) != null) continue;
            Function nf = createFunction(n, null);
            Instruction last = listing.getInstructionAt(n);
            StringBuilder ins = new StringBuilder();
            for (Instruction in = last; in != null && nf != null && nf.getBody().contains(in.getAddress()); in = in.getNext())
                ins.append(in).append("; ");
            pw.println(n + "	" + ins + "	split: decoded only by falling through the words before it"
                + (nf == null ? " (no function could be made)" : "") + "	" + refsTo(n) + "	" + words16(n));
        }
        int left = 0;
        for (Instruction in : listing.getInstructions(before, true))
            if (fm.getFunctionContaining(in.getAddress()) == null) left++;
        if (left > 0) {
            pw.println("-	" + left + " instruction(s) of those functions are in no function now	unresolved	none	-");
            println("TcPrune: WARNING " + left + " instruction(s) left in no function after clearing the fsca words");
        }
        return loose.size();
    }

    /** One pass: lists the functions that cannot run and, with fix, removes them. Returns {found, pool words}. */
    int[] pass(PrintWriter pw, boolean fix) throws Exception {
        Listing listing = currentProgram.getListing();
        FunctionManager fm = currentProgram.getFunctionManager();
        List<Function> fakes = new ArrayList<>();
        Map<Function, AddressSetView> pooled = new HashMap<>();  // pool words: their whole body is cleared
        Map<Function, AddressSetView> whole = new HashMap<>();  // a slotless branch in the body: likewise
        List<Address> tables = new ArrayList<>();  // table words: the guessed references to them go
        Map<Long, Address> pools = movaPools();  // after the clearing: a mova of a split function belongs to its new owner
        for (Function f : fm.getFunctions(true)) {
            Address e = f.getEntryPoint();
            boolean flow = false, flowIn = false;  // flowIn: a branch or call from outside f's body
            for (Reference r : getReferencesTo(e)) {
                flow |= r.getReferenceType().isFlow();
                flowIn |= r.getReferenceType().isFlow() && !f.getBody().contains(r.getFromAddress());
            }
            Instruction[] last = new Instruction[1];
            Address bad = needsNonCode(listing, e, last);
            boolean table = bad != null && tableWord(e);
            if (flow && !slotless && !table && listing.getInstructionAt(e) != null) bad = null;  // kept: something branches to it
            Address open = bad != null || flowIn ? null : slotlessIn(f);
            String pool = flowIn || bad != null || open != null ? null : poolWord(f, pools);
            if (bad == null && pool == null && open == null) continue;
            if (open != null) {
                whole.put(f, new AddressSet(f.getBody()));
                bad = open;
                last[0] = null;
            }
            if (table) tables.add(e);
            StringBuilder ins = new StringBuilder();
            Address end = bad != null && last[0] != null ? last[0].getMaxAddress().next() : f.getBody().getMaxAddress().add(1);
            for (Instruction in = listing.getInstructionAt(e); in != null && in.getAddress().compareTo(end) < 0;
                 in = in.getNext()) ins.append(in).append("; ");
            pw.println(e + "	" + ins + "	" + (bad != null ? bad.toString() : "pool: " + pool) + "	" + refsTo(e)
                + "	" + words16(e));
            fakes.add(f);
            if (bad == null) pooled.put(f, new AddressSet(f.getBody()));
        }
        if (fix) {
            for (Function f : fakes) {
                Address e = f.getEntryPoint();
                Instruction atE = listing.getInstructionAt(e);
                boolean delaySlot = atE != null && atE.isInDelaySlot();
                AddressSetView body = pooled.containsKey(f) ? pooled.get(f) : whole.get(f);
                Instruction[] last = new Instruction[1];
                if (body == null) needsNonCode(listing, e, last);
                fm.removeFunction(e);
                if (tables.contains(e))
                    for (Reference r : getReferencesTo(e))
                        if (r.getReferenceType().isFlow()) currentProgram.getReferenceManager().delete(r);
                if (delaySlot) continue;  // delay slot belongs to the preceding branch/rts: removing the bogus function keeps both decoded
                if (body != null) clearListing(body);
                else if (last[0] != null) clearListing(e, last[0].getMaxAddress());
            }
        }
        return new int[] {fakes.size(), pooled.size()};
    }

    @Override
    public void run() throws Exception {
        boolean fix = getScriptArgs()[0].equals("fix");
        int loose, found = 0, pooled = 0;
        try (PrintWriter pw = new PrintWriter(new OutputStreamWriter(new FileOutputStream(getScriptArgs()[1]), "UTF-8"))) {
            loose = looseWords(pw, fix);
            for (int round = 0; round < 16; round++) {
                int[] n = pass(pw, fix);
                found += n[0];
                pooled += n[1];
                if (!fix || n[0] == 0) break;
            }
        }
        println("TcPrune: " + (found - pooled) + " function(s) whose code runs into non-instructions, "
            + pooled + " literal-pool word(s) seeded as code" + (fix ? ", removed" : ", found")
            + (loose > 0 ? "; " + loose + " word(s) Ghidra reads as fsca that are no SH-4 instruction"
                + (fix ? ", cleared" : ", found") : ""));
    }
}
