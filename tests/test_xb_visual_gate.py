"""Plant five image regressions against clean Xbox 360 reference frames."""
import json
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "targets" / "xbox360_ppc" / "port" / "tools"))
import xb_visual_gate as gate  # noqa: E402
from dpimg import Image  # noqa: E402


class VisualGateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.reference = Path(temp.name) / "reference"
        self.capture = Path(temp.name) / "capture"
        self.reference.mkdir()
        self.capture.mkdir()
        y, x = np.indices((96, 128))
        colour = (x // 8 + y // 6) % 2 * 67
        sky = np.stack([66 + y // 3, 103 + y // 2, 179 + y // 4], axis=2)
        city = np.stack([43 + colour, 77 + colour, 54 + colour], axis=2)
        self.frame = np.where((y < 40)[..., None], sky, city).astype(np.uint8)

    @staticmethod
    def save(root, name, rgb):
        Image.fromarray(rgb, "RGB").save(root / name)

    def run_gate(self, capture, second_reference=None, second_capture=None):
        self.save(self.reference, "001.png", self.frame)
        self.save(self.capture, "001.png", capture)
        if second_reference is not None:
            self.save(self.reference, "002.png", second_reference)
            self.save(self.capture, "002.png", second_capture)
        out = StringIO()
        with redirect_stdout(out):
            code = gate.main([str(self.reference), str(self.capture)])
        return code, json.loads(out.getvalue())["frames"]

    def check_fault(self, image, check):
        code, results = self.run_gate(image)
        self.assertEqual(code, 1)
        self.assertIn(check, results[0]["failures"])

    def test_clean_sequence_with_minor_rounding(self):
        next_frame = np.roll(self.frame, 5, axis=1)
        code, results = self.run_gate(self.frame + 1, next_frame, next_frame + 1)
        self.assertEqual(code, 0)
        self.assertEqual([r["failures"] for r in results], [[], []])

    def test_clean_flat_colours_across_a_bin_boundary(self):
        self.frame.fill(127)
        code, results = self.run_gate(self.frame + 1)
        self.assertEqual(code, 0)
        self.assertEqual(results[0]["failures"], [])

    def test_black_screen(self):
        self.check_fault(np.zeros_like(self.frame), "non-black luma")

    def test_wrong_colour(self):
        self.check_fault(self.frame[..., [2, 1, 0]], "colour histogram")

    def test_sky_tone_seam(self):
        frame = self.frame.copy()
        frame[13:19] += 9
        code, results = self.run_gate(frame)
        self.assertEqual(code, 1)
        self.assertEqual(results[0]["failures"], ["sky seam"])

    def test_cropped_and_shifted_viewport(self):
        frame = np.zeros_like(self.frame)
        frame[:, 6:] = self.frame[:, :-6]
        self.check_fault(frame, "region difference")

    def test_stale_duplicate(self):
        next_frame = self.frame.copy()
        next_frame[70, 80] = 127
        code, results = self.run_gate(self.frame, next_frame, self.frame)
        self.assertEqual(code, 1)
        self.assertEqual(results[0]["failures"], [])
        self.assertEqual(results[1]["failures"], ["stale duplicate frame"])


if __name__ == "__main__":
    unittest.main()
