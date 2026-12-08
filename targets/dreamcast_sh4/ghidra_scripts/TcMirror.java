// Code addresses through the address-space mirrors (for TcOracle). Not a script itself.
//
// With the MMU off the SH-4 uses 29 address bits: main RAM at 0x8c... (P1) is the same bytes at 0xac... (P2, the
// uncached view), at 0x0c..., 0x2c..., 0x4c..., 0x6c... (P0) and at 0xcc... (P3); only P4 (0xe0000000 up) is apart.
// TcBase.fold folds P0's 0x0c... for every access; the other views stay unfolded for data, because a random input
// word looks like them and must keep faulting. A program counter is different: code that jumps or calls through a
// mirror runs the code at the P1 address (Dynamite Cop 8c0ab42a ORs 0xa0000000 into the address of its next
// instruction and jumps there, to run its cache reset uncached). The run then went on at 0xac0ab444, in no body, and
// the function was refused as "executes code outside its body".
//
// code: the address the run goes on at. The P0 fold as before; any other mirror of an address in RAM folds to its P1
// form only when an instruction of the program is there (the code ranges, the C runner's map: tc_rt.c tcrt_code)
// and the address is the body's own: its P1 form is code of the body, or it or its P1 form is a constant of the body
// (TcOracle.bodyConsts: a pool word it loads, an address it names, as 8c0ab42a names the 8c0ab444 it jumps to).
// An address with no code keeps the form the run had, so TcOracle's refusals and TcCalls' invalid vectors see the same
// address as before: a jump through a mirror into data is not hidden. So does a mirror address that only the inputs
// gave (a function pointer read from input memory that happens to be 0xac... of some code: Dynamite Cop 8c0b7daa's
// `jsr @r2`): it is the call target from the inputs it was before the mirrors (TcCalls), an invalid vector that is
// repaired, not a call of the code behind it. Folded, one such try of the reach pass became a valid run, the pass
// made one run fewer, and the vector after it carried another run number (line N), in a function no mirror concerns.
import ghidra.program.model.listing.*;

final class TcMirror {
    private TcMirror() {
    }

    static long code(TcOracle o, long pc) {
        long f = TcBase.fold(pc);
        if (f != pc || pc >= 0xe0000000L) return f;
        long p = (pc & 0x1fffffffL) | 0x80000000L;
        if (p == pc || p < TcBase.RAM_LO || p >= TcBase.RAM_HI) return pc;
        boolean code = o.facts.haveCode ? o.facts.isCode(p) : o.listing.getInstructionContaining(o.toAddr(p)) != null;
        if (!code) return pc;
        return o.body.contains(o.toAddr(p)) || o.bodyConsts().contains(p) || o.bodyConsts().contains(pc) ? p : pc;
    }

    // A run leaving the body for an address that is no code of the program (no instruction byte in the code ranges, the
    // C runner's R8 map, and no instruction Ghidra knows there), by a computed jump, a return, or the return to PR after
    // a mocked call, to an address that is no constant of the body (a literal-pool word it loads, an address it names):
    // the target came from the inputs (a handler table indexed past its end by an input opcode, a function pointer read
    // from input memory, a saved PR an input-sized loop overwrote). The program crashes the same way on that input, so
    // the vector is invalid, not the function. A target in code, or a constant one, still refuses it (entersCallee).
    static boolean inputJump(TcOracle o, long prev, long pc) {
        if (!o.facts.haveCode || o.facts.isCode(pc) || o.listing.getInstructionContaining(o.toAddr(pc)) != null) return false;
        Instruction last = prev < 0 ? null : o.listing.getInstructionAt(o.toAddr(prev));
        if (last != null && !last.getFlowType().isComputed() && !last.getFlowType().isTerminal()) return false;
        return !o.bodyConsts().contains(pc);
    }
}
