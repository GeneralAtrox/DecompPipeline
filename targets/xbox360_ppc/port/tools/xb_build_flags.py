"""gen_xbox.py's compile settings for the kit's own files (here for its 400-line cap)."""
import os

# Kit files built /O2 (with /fp:strict like the rest): the vertex conversion's loop, 45 ms of a Too Human gameplay frame at /O1 (2026-11-14). The
# rest of the kit stays at the judge's /O1 (docs/RUNTIME_TARGET.md)
O2_FILES = {"xb_vconv.c", "xb_d3d.c", "xb_gpu.c"}   # the draw path (kit code, not translated C) too: 2026-11-15


def prof_flags():
    """A profile build (XB_PROF_NOINLINE=1): xb_d3d.c's helpers not inlined"""
    return ["/DXB_PROF_NOINLINE"] if os.environ.get("XB_PROF_NOINLINE") == "1" else []
