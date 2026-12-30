import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

import analyze


class Replay(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent

    def replay(self, *paths):
        return subprocess.run(
            [sys.executable, self.root / "analyze.py", *paths, "--axis", "1", "0", "0"],
            cwd=self.root,
            text=True,
            capture_output=True,
        )

    def test_route(self):
        run = self.replay("poses.csv", "motion.csv", "stops.csv")
        self.assertEqual(run.returncode, 0, run.stderr)
        _, still, out, turn, back = json.loads(run.stdout)
        self.assertEqual(still["estimate"]["error_m"], 0)
        self.assertEqual(still["initialized_rows"], 0)
        self.assertEqual(out["missing_poses"], 1)
        self.assertEqual(out["max_pose_gap_s"], 1)
        self.assertEqual(out["usable_flow_frames"], 1)
        self.assertAlmostEqual(out["estimate"]["error_range_m"][0], 0.015)
        self.assertAlmostEqual(turn["estimate"]["error_deg"], 0)
        self.assertEqual(turn["peak_gyro_rad_s"]["peak"], 2)
        self.assertEqual(turn["distance_px"]["median"], 20)
        self.assertAlmostEqual(back["estimate"]["error_m"], 0.03)

    def test_missing_stop(self):
        report = analyze.analyze(
            {1: [0, 0, 0, 0, 0, 0, 1, 0]},
            dict.fromkeys([1, 2], [0.0, 0, 0, 0, 0]),
            dict.fromkeys([1, 2], [0] * 6),
            [1, 0, 0],
        )
        self.assertIsNone(report[-1]["estimate"])
        self.assertIsNone(report[-1]["distance_px"])

    def test_clock_mismatch(self):
        with self.assertRaisesRegex(ValueError, "device_s"):
            analyze.analyze({10.1: []}, {10: [], 11: []}, {10: [], 11: []}, [1, 0, 0])

    def test_initial_heading_and_wrap(self):
        def pose(deg, y):
            r = math.radians(deg / 2)
            return [0, y, 0, 0, 0, math.sin(r), math.cos(r), 1]

        report = analyze.analyze(
            {1: pose(90, 0), 2: pose(-179, 1)},
            dict.fromkeys([1, 2], [0.0, 0, 0, 0, 0]),
            {1: [0] * 6, 2: [1, 0, 0, 90, 0, 0]},
            [1, 0, 0],
        )
        self.assertAlmostEqual(report[-1]["estimate"]["error_deg"], 1)
        self.assertAlmostEqual(report[-1]["estimate"]["error_m"], 0)
