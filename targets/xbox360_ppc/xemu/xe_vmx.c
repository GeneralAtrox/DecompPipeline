/* xemu (Xenon): the vector instructions (VMX and VMX128). Not run yet: every one falls back to Ghidra, whose TcVmx
 * runs them (TcVmxConfirmed lists the confirmed ops; their bit-exact port is the next step, x360_xemu.py's report
 * counts the functions waiting on it). The register file (Xe.v) is already the oracle's: zero, or vectors.txt S. */
#include "xe.h"

void xe_exec_vmx(Xe *x, u32 w)
{
    xe_fail("vector instruction (VMX/VMX128)", x->pc, w);
}
