"""shader_bytecode.py: the build-time compile of the converted shader texts (Bytecode) and the COFF object that links the bytecode into the port
(coff_obj), moved out of shader_convert.py for its 800-line cap; shader_convert imports both back under the same names (gen_xbox.py uses them there).

Nearest existing: targets/xbox360_ppc/port/tools/shader_convert.py - the converter itself; this is its compile and link half, unchanged but for
Bytecode.bad, the (text, profile) pairs the compiler refused, which shaders.json reports per shader.
"""
import pathlib
import struct


class Bytecode:
    """Compiles each converted text once at build time with the system's Direct3D compiler (d3dcompiler_47.dll, the one the runtime calls), with the
    runtime's flags (none), stripped of reflection and debug data (the input signature stays, for input layouts), so the port never compiles during
    play. A compiled text is kept in `cache` as <sha256 of compiler, profile and text>.dxbc and reused while the text and the compiler are the same.
    `place` gives each text's (offset, length) in `blob`, which gen_xbox.py links in as xb_shader_dxbc.

    Nearest existing: tools/hlsl_check.py - it compiles .hlsl files to report errors and keeps nothing."""

    STRIP = 1 | 2 | 4 | 8   # D3DCOMPILER_STRIP_REFLECTION_DATA, _DEBUG_INFO, _TEST_BLOBS, _PRIVATE_DATA

    def __init__(self, cache):
        import ctypes
        import hashlib
        self.ct = ctypes
        self.d3dc = ctypes.WinDLL("d3dcompiler_47.dll")
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetModuleFileNameW(ctypes.c_void_p(self.d3dc._handle), buf, 1024)
        self.ver = hashlib.sha256(pathlib.Path(buf.value).read_bytes()).hexdigest()[:16]
        self.cache = pathlib.Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.code, self.blob, self.at, self.failed, self.compiled, self.bad = {}, bytearray(), {}, [], 0, set()

    def key(self, text, profile):
        import hashlib
        return hashlib.sha256(("%s|%s|" % (self.ver, profile)).encode() + text.encode()).hexdigest()

    def _blob_bytes(self, b):
        vt = self.ct.cast(b, self.ct.POINTER(self.ct.POINTER(self.ct.c_void_p))).contents
        ptr = self.ct.WINFUNCTYPE(self.ct.c_void_p, self.ct.c_void_p)(vt[3])(b)
        size = self.ct.WINFUNCTYPE(self.ct.c_size_t, self.ct.c_void_p)(vt[4])(b)
        data = self.ct.string_at(ptr, size)
        self.ct.WINFUNCTYPE(self.ct.c_ulong, self.ct.c_void_p)(vt[2])(b)   # Release
        return data

    def _compile(self, text, profile):
        ct = self.ct
        src = text.encode()
        code, err = ct.c_void_p(), ct.c_void_p()
        hr = self.d3dc.D3DCompile(src, len(src), b"converted", None, None, b"main", profile.encode(), 0, 0, ct.byref(code), ct.byref(err))
        if err.value:
            self._blob_bytes(err)
        if (hr & 0xFFFFFFFF) or not code.value:
            return None
        full = self._blob_bytes(code)
        out = ct.c_void_p()
        if self.d3dc.D3DStripShader(full, len(full), self.STRIP, ct.byref(out)) & 0xFFFFFFFF or not out.value:
            return full
        return self._blob_bytes(out)

    def run(self, wants, threads=None):
        """Compiles every (text, profile) not in the cache yet, on threads (the compiler is thread-safe and ctypes lets go of the interpreter)."""
        import concurrent.futures
        import os
        todo = []
        for text, profile in dict.fromkeys(wants):
            f = self.cache / (self.key(text, profile) + ".dxbc")
            if f.exists():
                self.code[(text, profile)] = f.read_bytes()
            else:
                todo.append((text, profile, f))
        n = threads or max(1, min(8, (os.cpu_count() or 2) // 2))
        with concurrent.futures.ThreadPoolExecutor(n) as ex:
            for (text, profile, f), data in zip(todo, ex.map(lambda t: self._compile(t[0], t[1]), todo)):
                if data is None:
                    self.failed.append((profile, text.splitlines()[0][:100]))
                    self.bad.add((text, profile))
                    continue
                f.write_bytes(data)
                self.code[(text, profile)] = data
                self.compiled += 1

    def place(self, text, profile):
        data = self.code.get((text, profile))
        if not data:
            return 0, 0
        k = (text, profile)
        if k not in self.at:
            while len(self.blob) % 16:
                self.blob.append(0)
            self.at[k] = (len(self.blob), len(data))
            self.blob += data
        return self.at[k]


def coff_obj(data, symbol):
    """An x64 COFF object holding `data` in a read-only section under the external C symbol `symbol` (the linker takes it as it is: no compiler pass
    over a C array of tens of megabytes)."""
    data = bytes(data) or bytes(16)
    name = symbol.encode() + b"\0"
    strtab = struct.pack("<I", 4 + len(name)) + name
    sym_off = 20 + 40 + len(data)
    head = struct.pack("<HHIIIHH", 0x8664, 1, 0, sym_off, 1, 0, 0)
    sect = struct.pack("<8sIIIIIIHHI", b".rdata", 0, 0, len(data), 60, 0, 0, 0, 0, 0x40000040 | 0x00500000)   # initialised data, read, 16-byte aligned
    sym = struct.pack("<IIIhHBB", 0, 4, 0, 1, 0, 2, 0)   # name in the string table at 4, value 0, section 1, external
    return head + sect + data + sym + strtab
