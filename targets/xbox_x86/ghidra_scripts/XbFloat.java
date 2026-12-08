// The xmm side of the slice judge's answer key (XbOracle.java): entry values and the exit record of the eight
// 128-bit registers, as 32 lane words, lowest lane first. MXCSR is not modelled by the p-code; the record carries
// the reset value so the three records have one shape, and the judge's own reference (xbref) owns MXCSR.
import ghidra.app.emulator.EmulatorHelper;
import java.math.BigInteger;

public class XbFloat {
    static void enter(EmulatorHelper emu, long[] x) {
        for (int i = 0; i < 8; i++) {
            BigInteger v = BigInteger.ZERO;
            for (int k = 3; k >= 0; k--) v = v.shiftLeft(32).or(BigInteger.valueOf(x == null ? 0 : x[4 * i + k]));
            emu.writeRegister("XMM" + i, v);
        }
    }

    static String exit(EmulatorHelper emu) {
        StringBuilder s = new StringBuilder("X");
        BigInteger m = BigInteger.valueOf(0xffffffffL);
        for (int i = 0; i < 8; i++) {
            BigInteger v = emu.readRegister("XMM" + i);
            for (int k = 0; k < 4; k++) s.append(String.format(" %08x", v.shiftRight(32 * k).and(m).longValue()));
        }
        return s.append(" 00001f80").toString();
    }
}
