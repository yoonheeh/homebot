"""Synthetic tests for the experimental OAK-D rotation fit."""

import unittest
from io import BytesIO

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from infrastructure.tools.calibration.oakd import rotation as oak


def headers():
    return oak.cameras(
        BytesIO(
            b"450 450 320 200 1 0 0 .006 0 1 0 -.002 0 0 1 -.006\n"
            b"450 450 320 200 1 0 0 -.069 0 1 0 -.002 0 0 1 -.006\n"
        ),
        {},
    )


class RotationTest(unittest.TestCase):
    def test_camera_motion_inverts_scene_motion(self):
        # A plane at 3.375 m has a 10 px disparity. Rotating its image
        # counterclockwise means positive camera roll in right/down/forward.
        left = np.random.default_rng(82).integers(0, 256, (400, 640), dtype=np.uint8)
        left = cv2.GaussianBlur(left, (5, 5), 1)
        right = np.zeros_like(left)
        right[:, :-10] = left[:, 10:]
        later = cv2.warpAffine(
            left, cv2.getRotationMatrix2D((320, 200), 2, 1), (640, 400)
        )
        v, count = oak.visual((left, right), later, oak.geometry(headers()))
        self.assertGreater(count, 50)
        np.testing.assert_allclose(v, [0, 0, 2], atol=0.1)
        self.assertIsNone(
            oak.visual((right * 0, right), later, oak.geometry(headers()))
        )

    def test_signed_fit_and_stereo(self):
        raw = np.array([[5.0, 1, 0], [-2, 3, 4], [0, 0, -6], [3, 2, -2]])
        target = Rotation.from_euler("xyz", [80, 20, -10], degrees=True)
        visual = target.apply(raw)
        fitted = oak.fit(visual, raw).as_matrix()
        np.testing.assert_allclose(fitted, target.as_matrix(), atol=1e-12)
        h = headers()
        relative = Rotation.from_euler("y", 0.5, degrees=True).as_matrix()
        h[1][4:].reshape(3, 4)[:, :3] = relative
        result = oak.profile(h, oak.geometry(h)[2], fitted)
        left, right = np.array(result["T_cam_imu"])
        np.testing.assert_allclose(right[:, :3] @ left[:, :3].T, relative, atol=1e-12)
        for m, header in zip((left, right), h):
            np.testing.assert_array_equal(m[:, 3], header[7::4])
        self.assertEqual(result["gyro_bias"], [0] * 3)

    def test_reject_unobservable_rotation(self):
        for v in (np.zeros((6, 3)), np.tile([1.0, 2, 3], (6, 1))):
            with self.assertRaisesRegex(ValueError, "nonparallel"):
                oak.fit(v, v)

    def test_invalid_baseline(self):
        for x in (0.006, 0.081, -7.5):
            h = headers()
            h[1][7] = x
            with self.assertRaisesRegex(ValueError, "baseline"):
                oak.geometry(h)

    def test_gyro_window_and_bias(self):
        t = np.arange(201) / 200
        imu = np.column_stack((t, np.tile([0.01, 0.02, 1.03], (len(t), 1))))
        bias = np.array([0.01, 0.02, 0.03])
        np.testing.assert_allclose(
            oak.integrate(imu, bias, 0.103, 0.603), [0, 0, np.degrees(0.5)]
        )
        with self.assertRaisesRegex(ValueError, "coverage"):
            oak.integrate(imu, bias, -1, 0.5)
        with self.assertRaisesRegex(ValueError, "Gap"):
            oak.integrate(imu[::5], bias, 0.1, 0.6)

    def test_bad_window(self):
        with self.assertRaisesRegex(ValueError, "still-end"):
            oak.estimate(BytesIO(), 1, 3, 2)


if __name__ == "__main__":
    unittest.main()
