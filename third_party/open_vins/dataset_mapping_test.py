"""Check the distinction between missing startup coverage and later gaps."""

import unittest

from dataset_mapping import grid_gaps


class CoverageTest(unittest.TestCase):
    def test_missing(self):
        self.assertEqual(grid_gaps(10, 15, []), (5, 0))

    def test_startup_only(self):
        self.assertEqual(grid_gaps(10, 15, [14, 14.5, 15]), (4, 0))

    def test_internal_and_trailing_gap(self):
        self.assertEqual(grid_gaps(10, 15, [11, 13, 14]), (1, 2.5))


if __name__ == "__main__":
    unittest.main()
