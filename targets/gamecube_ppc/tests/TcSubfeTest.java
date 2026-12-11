// Run with the Ghidra jars and the target's oracle classes on the classpath.
public class TcSubfeTest {
    static void expect(long expected, long a, long b, long carry) {
        long actual = TcFixups.subfeCarry(a, b, carry);
        if (actual != expected) {
            throw new AssertionError(String.format(
                "subfe from %08x minus %08x with CA=%d: expected CA=%d, got %d",
                b, a, carry, expected, actual));
        }
    }

    public static void main(String[] args) {
        expect(0, 0xffffffffL, 0, 0);
        expect(0, 0xffffffffL, 0xffffffffL, 0);
        expect(1, 0xffffffffL, 0xffffffffL, 1);
        expect(0, 0xffffffffL, 0xfffffffeL, 1);
        expect(1, 0xfffffffeL, 0xffffffffL, 0);
        expect(0, 1, 1, 0);
        expect(1, 1, 1, 1);
        long carry = TcFixups.subfeCarry(0xffffffffL, 0, 0);
        expect(0, 0, 0, carry);  // the next subfe must still borrow
    }
}
