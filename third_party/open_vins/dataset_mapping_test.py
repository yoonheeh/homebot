"""Check the distinction between missing startup coverage and later gaps."""

import io
import unittest

from dataset_mapping import grid_gaps, pose_timing, read_poses


class PoseTest(unittest.TestCase):
    def read(self, *rows):
        header = "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized\n"
        body = "".join(f"{t},0,0,0,0,0,0,1,{flag}\n" for t, flag in rows)
        return read_poses(io.StringIO(header + body), "test")

    def test_startup(self):
        for rows, first, ready in [
            ([], None, None),
            ([(11, 0)], 1, None),
            ([(11, 0), (12, 1), (13, 1)], 1, 2),
            ([(10, 1)], 0, 0),
        ]:
            with self.subTest(rows=rows):
                timing = pose_timing(self.read(*rows), 10)
                self.assertEqual(timing["first_pose_s"], first)
                self.assertEqual(timing["first_visual_ready_s"], ready)
                self.assertEqual(timing["init_s"], ready)

    def test_invalid_times(self):
        for t in (11, 10, "nan", "inf", "-inf"):
            with self.subTest(t=t), self.assertRaises(ValueError):
                self.read((11, 0), (t, 1))


class CoverageTest(unittest.TestCase):
    def test_missing(self):
        self.assertEqual(grid_gaps(10, 15, []), (5, 0))

    def test_startup_only(self):
        self.assertEqual(grid_gaps(10, 15, [14, 14.5, 15]), (4, 0))

    def test_internal_and_trailing_gap(self):
        self.assertEqual(grid_gaps(10, 15, [11, 13, 14]), (1, 2.5))


if __name__ == "__main__":
    unittest.main()
