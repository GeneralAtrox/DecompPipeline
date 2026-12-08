// Operand-text helpers of TcFlow's dataflow (what an SH-4 instruction reads or writes that its Ghidra operand lists do
// not say). Not a script itself; moved out of TcFlow.java to keep it under 400 lines.
import ghidra.program.model.listing.Instruction;

public class TcFlowOps {
    // fipr/ftrv reach their vectors through computed register addresses in the patched SLEIGH, and fsca writes a
    // pair of singles (drN): their float registers come from the operand text. Returns {read mask, write mask}.
    static final java.util.regex.Pattern VEC_RE = java.util.regex.Pattern.compile("^(fipr|ftrv|fsca)\\s+(\\w+),(\\w+)$");

    static int[] vectorOperands(Instruction in) {
        java.util.regex.Matcher m = VEC_RE.matcher(in.toString().toLowerCase().replaceFirst("^_", ""));
        if (!m.matches()) return new int[] {0, 0};
        int n = Integer.parseInt(m.group(3).replaceAll("\\D", ""));
        if (m.group(1).equals("fsca")) return new int[] {0, 3 << n};
        if (m.group(1).equals("ftrv")) return new int[] {0xf << n, 0xf << n};
        return new int[] {(0xf << n) | (0xf << Integer.parseInt(m.group(2).replaceAll("\\D", ""))), 1 << (n + 3)};
    }

    static final java.util.regex.Pattern BRANCH_REG_RE = java.util.regex.Pattern.compile("^(?:jsr|jmp)\\s+@r(\\d+)$|^(?:braf|bsrf)\\s+r(\\d+)$");

    // The register a delayed branch itself reads: its target register (a mask; 0 for r15).
    static int branchReads(Instruction in) {
        java.util.regex.Matcher m = BRANCH_REG_RE.matcher(in.toString().toLowerCase().replaceFirst("^_", ""));
        if (!m.matches()) return 0;
        return TcFlow.maskOf("r" + (m.group(1) != null ? m.group(1) : m.group(2)));
    }

    static final java.util.regex.Pattern ZERO_RE = java.util.regex.Pattern.compile("^(?:xor|sub|subc)\\s+(r\\d+),\\1$");

    // An idiom whose result does not depend on its register's value (`xor r0,r0` and `sub r3,r3` give 0, `subc r3,r3`
    // gives -T): Ghidra lists the register as an input, but the code does not read it. Returns its mask, else 0.
    static int zeroes(Instruction in) {
        java.util.regex.Matcher m = ZERO_RE.matcher(in.toString().toLowerCase().replaceFirst("^_", ""));
        return m.matches() ? TcFlow.maskOf(m.group(1)) : 0;
    }
}
