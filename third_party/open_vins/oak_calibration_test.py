"""Offline checks for the OAK-D calibration commands."""

from io import BytesIO
from pathlib import Path
import tempfile
import unittest

import numpy as np

import oak_calibration as cal
from oak_compare import compare

HEADER = b"450 450 320 200 1 0 0 0 0 1 0 0 0 0 1 0\n" * 2
PAIR = b"\n" * cal.PAIR


class CalibrationTest(unittest.TestCase):
    def test_fit(self):
        with tempfile.TemporaryDirectory() as directory:
            files = []
            for axis in np.eye(3):
                for sign in (1, -1):
                    path = Path(directory) / str(len(files))
                    a = sign * 9.81 * axis / [1.02, 0.99, 1.01] + [0.2, -0.1, 0.05]
                    data = np.tile([0, 0.01, -0.02, *a], (500, 1))
                    np.savetxt(path, np.c_[np.arange(500) / 200, data], delimiter=",")
                    files.append(path)
            profile = cal.fit(files, 9.81)
            np.testing.assert_allclose(profile["accel_bias"], [0.2, -0.1, 0.05])
            np.testing.assert_allclose(profile["accel_scale"], [1.02, 0.99, 1.01])
            np.testing.assert_allclose(profile["gyro_bias"], [0, 0.01, -0.02])
            with self.assertRaises(ValueError):
                cal.fit(files[::-1], 9.81)

    def test_allan(self):
        data = np.c_[np.arange(400) / 200, np.tile([1, -1], 200)]
        tau, dev = next(cal.allan(np.repeat(data, [1, 6], axis=1)))
        self.assertAlmostEqual(tau, 0.005)
        np.testing.assert_allclose(dev, np.sqrt(2))

    def test_replay(self):
        data = (
            HEADER
            + b"I 1 2 0 0 3 0 0\nI 1.01 2 0 0 3 0 0\nF 1.009\n"
            + PAIR
            + b"I 1.02 2 0 0 3 0 0\nF 1.019\n"
            + PAIR
            + b"E\n"
        )
        profile = dict(
            accel_bias=[1, 0, 0],
            gyro_bias=[1, 0, 0],
            accel_scale=[2, 1, 1],
            T_cam_imu=[np.eye(3, 4).tolist()] * 2,
        )
        for offset, count in [(0.002, 1), (-0.002, 2)]:
            output = BytesIO()
            profile["imu_minus_camera_s"] = offset
            cal.replay(BytesIO(data), output, profile)
            output.seek(0)
            cal.cameras(output, {})
            rows = list(cal.records(output))
            self.assertEqual(len(rows), 3 + count)
            self.assertAlmostEqual(rows[0][0], 1 - offset)
            np.testing.assert_allclose(rows[0][1], [1, 0, 0, 4, 0, 0])
            self.assertEqual(rows[-1][2], PAIR)
            self.assertGreater(rows[-2][0], rows[-1][0])
        profile["T_cam_imu"][0][0][0] = -1
        with self.assertRaises(ValueError):
            cal.replay(BytesIO(data), BytesIO(), profile)
        with self.assertRaises(ValueError):
            list(cal.records(BytesIO(b"F 1\nshort")))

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
