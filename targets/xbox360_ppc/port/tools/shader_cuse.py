"""shader_cuse.py: which constant registers a converted shader reads, recorded in its row of gen/shaders.c (runtime/xb.h XbShader.cgrp) so a draw
copies only those to the host (XB_CONST_USE, runtime/xb_d3d_cuse.h).

The converter writes every read of the shader's constant file in one form, c[N] (shader_convert.Shader.const), and a read relative to a0 as
xb_crel(...), whose index is known only on the GPU. So the HLSL text itself says what is read: bit g of the mask is set when the text reads one of
c[4g] .. c[4g + 3]. Anything else in the text that indexes c (a form this scan does not know) or any xb_crel gives every group, as before. The
declaration of the constant buffer (float4 c[256]) is not a read.

Nearest existing: targets/xbox360_ppc/port/tools/shader_convert.py - it makes the text and the rows; this reads the text it made (shader_convert.py
is at its size allowance, so the row's layout moved here with the new field).
"""
import re

READ = re.compile(r"\bc\[(\d+)\]")
ANY = re.compile(r"\bc\[")
ALL = (1 << 64) - 1


def groups(text):
    """The mask of groups of four constant registers the HLSL text reads; every group when it cannot say."""
    if "xb_crel(" in text:
        return ALL
    reads = [int(n) for n in READ.findall(text)]
    decl = text.count("float4 c[256]")
    if len(ANY.findall(text)) != len(reads) or sum(1 for n in reads if n >= 256) != decl:
        return ALL   # an index the scan does not know, or a register past the file: say every group
    mask = 0
    for n in reads:
        if n < 256:
            mask |= 1 << (n >> 2)
    return mask


def row(c, sh, text_ref, gs, fetch, places, text):
    """One converted shader's row of xb_shader_table: runtime/xb.h XbShader, with cgrp and cgrp_ok last."""
    co, cl, go, gl = places
    return "    {0x%08xu, %d, %d, %d, %s, %s, {%s}, 0, %du, %du, %du, %du, 0x%016xull, 1}," % (
        c["addr"], c["kind"] == "ps", len(sh.vfetch), sh.n_interp_in, text_ref, gs, fetch, co, cl, go, gl, groups(text))
