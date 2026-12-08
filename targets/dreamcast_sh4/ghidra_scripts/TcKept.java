// An argument register kept across the function's own work (for TcFlow). Not a script itself.
//
// `fmov.s fr4,@-r15 ... fmov.s @r15+,fr4` around calls puts the caller's fr4 back: after the pop the register holds
// its entry value again, and what reads it next (a later instruction, or the callee the next `jsr` hands it to) reads
// the function's own input. TcFlow counted the push as no read (TcSaves: a save of a register the code restores) and
// the pop as a write, so the register was never an input and the prototype had no parameter for it, while the oracle
// ran the code on the vector's fr4 and compared it at the call: Dynamite Cop 8c0a6430 hands its entry fr4 to
// 8c0ade22 that way, and no C could be written for its signature `void (u32 param_r4)`.
//
// The must-define masks get a second set, d[4 + k] beside d[k] (TcFlow.D_*): bit set when the value in the register's
// save slot was written by the function on every path (set where nothing was saved: a pop of something the function
// did not push is no entry value). A save copies the register's bit into it; a restore copies it back, so a restored
// entry value is unwritten again, and a restored computed value stays written.
// Only the ABI's argument registers (r4..r7, fr4..fr11): a callee-saved register's pop is its epilogue, and r0..r3
// are inputs only along direct flow (TcFlow.fresh). The 8-byte pairs of the SZ=1 path never get here (TcFlow.frMask
// gives them no bits; a function switching modes takes the whole FPU as state, TcSig.fpuProto).
final class TcKept {
    static final int ARGS = TcFlow.INTS | 0xff0;  // r4..r7, fr4..fr11
    static boolean on = true;  // off: TcFlow as it was (the prototype census compares both)

    private TcKept() {
    }

    // A block's masks at the function's entry: nothing written, no saved value.
    static int[] entry() {
        return new int[] {0, 0, 0, 0, TcFlow.ALL, TcFlow.ALL, TcFlow.ALL, TcFlow.ALL};
    }

    // `in` saved the registers of m: their slots hold what the registers hold.
    static void save(int[] d, int m) {
        m &= ARGS;
        for (int k = 0; k < 4; k++) d[4 + k] = (d[4 + k] & ~m) | (d[k] & m);
    }

    // `in` restored the registers of m: an argument register is written only if the saved value was.
    static void restore(int[] d, int m) {
        int a = on ? m & ARGS : 0;
        for (int k = 0; k < 4; k++) d[k] = (d[k] & ~a) | (m & ~a) | (d[4 + k] & a);
    }
}
