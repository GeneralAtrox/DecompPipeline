// The float arguments a mode-switching function reads before it switches (for TcSig). Not a script itself.
//
// A function with `fschg`, `frchg` or `fpchg` has unsafe float masks (TcFlow sees one bank and one transfer size), so
// TcSum drops every float register it reads and TcSig.callMask took the float part from its prototype alone. That
// often has none (a pair-typed one is refused outright, TcSig.singlesProto): Dynamite Cop 8c0ade22 stores its caller's
// fr4 (`fmov.s fr4,@(r0,r15)`) long before its first `fschg`, and callers saw `(r4, r5)`. Its own harness lost
// nothing (the whole FPU is its state, TcSig.fpuProto), but its callers did: fr4 was not compared at the call and not
// passed on, so 8c0a6430, which only hands its entry fr4 to it, had no float parameter and no C could be written.
//
// Before the first switch the masks are safe: the code runs in the entry mode (PR=0, SZ=0, the oracle's and every
// caller's). So this walks the blocks reachable from the entry without passing a mode switch or a call, with a
// must-define mask per block, and returns the float registers some such path reads before writing. A save
// (TcSaves.isSave) is no read. A path ends at the switch, at a call (after its delay slot: a callee may switch, and
// what it takes is the pass-through rule's business) and where it leaves the extent.
import ghidra.program.model.address.*;
import ghidra.program.model.block.*;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.*;
import java.util.*;

final class TcPreMode {
    static boolean on = true;  // off: no such reads, as it was (the prototype census compares both)

    private TcPreMode() {
    }

    static boolean switches(Instruction in) {
        return in.getMnemonicString().toLowerCase().replace("_", "").matches("fschg|frchg|fpchg");
    }

    static int floats(TcFlow fl, Function f) {
        if (!on) return 0;
        AddressSetView body = TcTail.extent(fl.prog, f);
        TcSaves sv = new TcSaves(fl.listing, body);
        BasicBlockModel model = new BasicBlockModel(fl.prog);
        Map<Address, Integer> at = new HashMap<>();  // block start -> floats written on every path so far
        Deque<Address> work = new ArrayDeque<>();
        at.put(f.getEntryPoint(), 0);
        work.add(f.getEntryPoint());
        int reads = 0;
        try {
            while (!work.isEmpty()) {
                Address start = work.poll();
                CodeBlock b = model.getCodeBlockAt(start, fl.monitor);
                if (b == null) continue;
                int d = at.get(start);
                boolean ends = false, endsAfterSlot = false;
                for (Instruction in : fl.listing.getInstructions(b, true)) {
                    if (!body.contains(in.getAddress()) || switches(in)) {
                        ends = true;
                        break;
                    }
                    if (in.getDelaySlotDepth() > 0) {  // its operands are the slot's, visited next (TcFlow)
                        endsAfterSlot = in.getFlowType().isCall();
                        continue;
                    }
                    if (!sv.isSave(in)) {
                        for (Object o : in.getInputObjects()) if (o instanceof Register) reads |= fl.frMask((Register) o) & ~d;
                    }
                    int[] vec = TcFlowOps.vectorOperands(in);
                    reads |= vec[0] & 0xffff & ~d;
                    for (Object o : in.getResultObjects()) if (o instanceof Register) d |= fl.frMask((Register) o);
                    d |= vec[1] & 0xffff;
                    if (endsAfterSlot || in.getFlowType().isCall()) {
                        ends = true;
                        break;
                    }
                }
                if (ends) continue;
                CodeBlockReferenceIterator it = b.getDestinations(fl.monitor);
                while (it.hasNext()) {
                    Address to = it.next().getDestinationAddress();
                    if (!body.contains(to)) continue;
                    Integer old = at.get(to);
                    int now = old == null ? d : old & d;
                    if (old != null && old == now) continue;
                    at.put(to, now);
                    work.add(to);
                }
            }
        } catch (ghidra.util.exception.CancelledException e) {
            return 0;
        }
        return reads;
    }
}
