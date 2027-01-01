import io
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from compare import POSE, measure, rows, run
from replay import calibration, records


def pose(x=0, y=0, angle=0, ready=1):
    half = math.radians(angle) / 2
    return np.array([x, y, 0, 0, 0, math.sin(half), math.cos(half), ready], float)


class Comparison(unittest.TestCase):
    def test_stream(self):
        header = b"450 450 320 200 1 0 0 0 0 1 0 0 0 0 1 0\n"
        calibration(io.BytesIO(header * 2))
        with self.assertRaises(ValueError):
            calibration(io.BytesIO(header.replace(b"450", b"nan")))
        imu = b"I 1 0 0 0 0 0 9.81\nI 2 0 0 0 0 0 9.81\n"
        pair = b"F 1.5\n" + bytes(512000)
        data = imu + pair + b"E\n"
        self.assertEqual(list(records(io.BytesIO(data)))[-1][2].shape, (2, 400, 640))
        for bad in [
            imu + imu,
            imu + pair[:-1],
            data[:-2],
            data + b"!",
            imu + pair + pair,
            pair,
            imu + b"F 2\n",
        ]:
            with self.assertRaises(ValueError):
                list(records(io.BytesIO(bad)))

    def test_motion(self):
        raw = {
            1: pose(3, 2, 90),
            2: pose(3, 2.02, 90),
            3: pose(3, 3, 0),
            4: pose(3.03, 2, 90),
        }
        stops = {1: np.zeros(6), 3: np.array([1, 0, 0, -89, 0.01, 1]), 4: np.zeros(6)}
        result, _ = measure([1, 2, 3, 4], raw, 0.5, [1, 2], stops, np.array([1, 0, 0]))
        self.assertAlmostEqual(result["stationary_max_m"], 0.02)
        self.assertEqual(len(result["jumps_s_m"]), 2)
        _, turn, end = result["survey"]
        self.assertAlmostEqual(turn["translation_error_m"], 0)
        self.assertAlmostEqual(turn["turn_deg"], -90)
        self.assertAlmostEqual(turn["turn_error_deg"], -1)
        self.assertAlmostEqual(end["return_error_m"], 0.03)

    def test_coverage(self):
        raw = {2: pose(ready=0), 3: pose(), 5: pose(4)}
        result, _ = measure([1, 2, 3, 4, 5], raw, 0.5, [1, 3])
        self.assertEqual(result["before_first_row"], 1)
        self.assertEqual(result["missing_after_first_row"], 1)
        self.assertEqual(result["gap_ranges_s"], [[1, 2], [4, 4]])
        self.assertEqual(result["jumps_s_m"], [])
        self.assertIsNone(result["stationary_max_m"])
        self.assertNotIn("survey", result)
        with self.assertRaises(ValueError):
            measure([2, 3], raw, 0.5)

    def test_csv_and_child(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input"
            path.write_text(POSE + "\n" + "1,0,0,0,0,0,0,1,1\n" * 2)
            with self.assertRaises(ValueError):
                rows(path, POSE)
            result = run(
                [sys.executable, "-c", "raise SystemExit(7)"],
                path,
                path.with_suffix(".log"),
                5,
            )
            self.assertEqual(result["exit_code"], 7)
            self.assertGreater(result["peak_bytes"], 0)
            self.assertGreater(result["cpu_s"], 0)

    def test_provisional_origin(self):
        raw = {1: pose(ready=0), 2: pose(angle=90)}
        stops = {1: np.zeros(6), 2: np.zeros(6)}
        result, _ = measure([1, 2], raw, 0.5, None, stops, np.array([1, 0, 0]))
        self.assertIn("unavailable", result["survey"])
        self.assertAlmostEqual(
            result["provisional_survey_including_uninitialized"][1]["turn_deg"], 90
        )
