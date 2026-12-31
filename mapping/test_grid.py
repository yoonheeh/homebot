import unittest
from pathlib import Path

import numpy as np

from mapping.example import scene
from mapping.grid import read_poses, render, replay


class GridTest(unittest.TestCase):
    def setUp(self):
        self.poses = read_poses(Path(__file__).with_name("poses.csv"))

    def test_wall(self):
        hits, free, count = replay(scene(), self.poses, 0.25, 0)
        self.assertEqual(count, 2)
        self.assertEqual(
            hits, {(x, 8) for x in range(-8, 9, 2)} | {(x, 8) for x in range(-4, 5)}
        )
        self.assertTrue({(0, y) for y in range(8)} <= free)
        self.assertFalse(hits & free)
        self.assertEqual(
            render(hits, free),
            ((-9, 9), Path(__file__).with_name("wall.txt").read_text()),
        )

    def test_turn_and_offset(self):
        data = scene()
        data.update(
            device_s=np.array([6.0]),
            depth_m=np.array([[[1.0]]]),
            intrinsics=[4, 4, 0, 0],
        )
        hits, free, _ = replay(data, self.poses, 0.25, 0)
        self.assertEqual(hits, {(-4, 0)})
        self.assertEqual(free, {(x, 0) for x in range(-3, 1)})

    def test_missing_and_uninitialized(self):
        data = scene()
        data["device_s"] = np.array([3.048, 4.000001])
        self.assertEqual(replay(data, self.poses, 0.25, 0), (set(), set(), 0))

    def test_invalid_and_outside_height_band(self):
        data = scene()
        data.update(
            device_s=np.array([4.0]),
            depth_m=np.array(
                [[[1.0], [0.0], [-1.0], [np.nan], [np.inf], [6.0], [1.0]]]
            ),
            intrinsics=[4, 5, 0, 3],
        )
        self.assertEqual(replay(data, self.poses, 0.25, 0), (set(), set(), 1))

    def test_hits_survive_crossing_rays(self):
        data = scene()
        data["depth_m"][0, 0, 4] = 1.25
        hits, free, _ = replay(data, self.poses, 0.25, 0)
        self.assertIn((0, 5), hits)
        self.assertNotIn((0, 5), free)
