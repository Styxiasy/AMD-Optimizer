import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SIM = ROOT / "dx12_upscaler" / "sim"
if str(SIM) not in sys.path:
    sys.path.insert(0, str(SIM))

from upscaler_math import lanczos2, edge_strength, resample_lanczos, rcas_sharpen  # noqa: E402


class LanczosTests(unittest.TestCase):
    def test_center_is_one(self):
        self.assertAlmostEqual(lanczos2(0.0), 1.0, places=6)

    def test_zero_crossing_at_one(self):
        self.assertAlmostEqual(lanczos2(1.0), 0.0, places=6)

    def test_cutoff_at_two(self):
        self.assertEqual(lanczos2(2.0), 0.0)
        self.assertEqual(lanczos2(2.5), 0.0)

    def test_symmetric(self):
        self.assertAlmostEqual(lanczos2(0.5), lanczos2(-0.5), places=6)

    def test_positive_lobe(self):
        self.assertGreater(lanczos2(0.5), 0.0)


class EdgeStrengthTests(unittest.TestCase):
    def test_flat_is_zero(self):
        c = (0.5, 0.5, 0.5)
        nbr = {"c": c, "l": c, "r": c, "u": c, "d": c}
        self.assertAlmostEqual(edge_strength(nbr), 0.0, places=6)

    def test_edge_is_positive(self):
        c = (0.5, 0.5, 0.5)
        nbr = {"c": c, "l": (0.0, 0.0, 0.0), "r": (1.0, 1.0, 1.0),
               "u": c, "d": c}
        self.assertGreater(edge_strength(nbr), 0.0)


class ResampleTests(unittest.TestCase):
    def test_identity_scale(self):
        # 2x2 source, 2x2 dest, should reproduce.
        src = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
               (0.0, 1.0, 0.0), (1.0, 1.0, 1.0)]
        c = resample_lanczos(src, 2, 2, 2, 2, 0, 0)
        self.assertAlmostEqual(c[0], 0.0, places=1)
        self.assertAlmostEqual(c[1], 0.0, places=1)
        self.assertAlmostEqual(c[2], 0.0, places=1)

    def test_output_range(self):
        src = [(0.2, 0.3, 0.4)] * 4
        c = resample_lanczos(src, 2, 2, 4, 4, 1, 1)
        for v in c:
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)


class RCASTests(unittest.TestCase):
    def test_sharpness_zero_returns_color(self):
        color = (0.5, 0.5, 0.5)
        n = s = w = e = (0.5, 0.5, 0.5)
        out = rcas_sharpen(color, n, s, w, e, 0.0)
        for a, b in zip(out, color):
            self.assertAlmostEqual(a, b, places=6)

    def test_output_range(self):
        color = (0.5, 0.5, 0.5)
        n = (0.0, 0.0, 0.0)
        s = (1.0, 1.0, 1.0)
        w = (0.0, 0.0, 0.0)
        e = (1.0, 1.0, 1.0)
        out = rcas_sharpen(color, n, s, w, e, 1.0)
        for v in out:
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)


if __name__ == "__main__":
    unittest.main()
