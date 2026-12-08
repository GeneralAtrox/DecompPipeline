"""A workspace's inputs for the translator: the loaded image and the function catalog tools/catalog_inputs.py wrote
(image.bin, image.json, catalog_inputs.json). The image is data: it is read and decoded, never run."""
import bisect
import json
import pathlib


class Workspace:
    def __init__(self, root):
        root = pathlib.Path(root)
        self.root = root
        self.info = json.loads((root / "image.json").read_text(encoding="utf-8"))
        self.buf = (root / "image.bin").read_bytes()
        self.base = self.info["base"]
        assert len(self.buf) == self.info["image_size"], "image.bin is not the size image.json records"
        cat = json.loads((root / "catalog_inputs.json").read_text(encoding="utf-8"))
        self.functions = {int(f["addr"], 16): f for f in cat["functions"]}
        self.starts = sorted(self.functions)
        self.sections = self.info["sections"]
        t = self.info["thunk"]
        self.thunk = (t["addr"], t["addr"] + 4 * len(t["ordinals"]))

    def section(self, va):
        for s in self.sections:
            if s["va"] <= va < s["va"] + s["vsize"]:
                return s
        return None

    def limit(self, addr):
        """The first address a body starting at addr may not reach: the next function start, or its section's end."""
        s = self.section(addr)
        if s is None:
            return addr
        end = s["va"] + min(s["vsize"], s["rawsize"])
        i = bisect.bisect_right(self.starts, addr)
        return min(end, self.starts[i]) if i < len(self.starts) else end

    def kernel_ordinal(self, va):
        """The ordinal the kernel import slot at va names."""
        return self.info["thunk"]["ordinals"][(va - self.thunk[0]) // 4]

    def is_kernel_slot(self, va):
        return self.thunk[0] <= va < self.thunk[1]
