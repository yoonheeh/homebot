"""Check OpenVINS pose comparison on a known translation and turn."""

import unittest

import numpy as np

if __package__:
    from .oak_compare import compare
else:
    from oak_compare import compare


class CompareTest(unittest.TestCase):
    def test_compare(self):
        reference = np.array(
            [[0, 0, 0, 0, 0, 0, 0, 1], [2, 2, 0, 0, 0, 0, 1, 0]], float
        )
        measured = reference.copy()
        measured[1] = [1, 1, 0, 0, 0, 0, 2**-0.5, 2**-0.5]
        measured[:, 1] += 4
        factory = measured.copy()
        factory[1, 1] += 1
        factory[1, 4:] = [0, 0, 0, 1]
        before, after = compare(reference, factory, measured)
        self.assertAlmostEqual(before["position_rmse_m"], 2**-0.5)
        self.assertAlmostEqual(before["angle_rmse_deg"], 90 * 2**-0.5)
        self.assertAlmostEqual(after["angle_rmse_deg"], 0)
        self.assertAlmostEqual(after["position_rmse_m"], 0)


if __name__ == "__main__":
    unittest.main()
