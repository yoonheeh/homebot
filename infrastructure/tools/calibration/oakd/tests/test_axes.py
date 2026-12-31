"""Derived and synthetic fixtures. No device recordings required."""

import unittest
from io import BytesIO

import numpy as np
from scipy.spatial.transform import Rotation

from infrastructure.tools.calibration.oakd.axes import check, elevations

# Synthetic CAM_C has a 90-degree roll relative to CAM_B.
HEADERS = (
    b"450 450 320 200 1 0 0 0 0 0 -1 0 0 1 0 0\n"
    b"450 450 320 200 0 0 1 0 1 0 0 -0.075 0 1 0 0\n"
)


def fixture(axis, angle):
    out = BytesIO(HEADERS)
    out.seek(0, 2)
    for i in range(801):
        gyro = np.array([0.001, 0.002, -0.003])
        if i >= 600:
            gyro[axis] += np.radians(angle)
        print_line = " ".join(map(str, gyro))
        out.write(f"I {i / 200} {print_line} 0 0 9.81\n".encode())
    out.write(b"E\n")
    initial = Rotation.from_euler("z", 37, degrees=True)
    final = initial * Rotation.from_euler("xyz"[axis], angle, degrees=True)
    poses = np.zeros((3, 9))
    poses[:, 0] = [1, 3, 4]
    poses[:2, 4:8] = initial.as_quat()
    poses[2, 4:8] = -final.as_quat()
    out.seek(0)
    return out, poses


class AxesTest(unittest.TestCase):
    def test_horizontal_and_double_rotation(self):
        camera = Rotation.from_euler("x", 90, degrees=True)
        up = [0, 0, 1]
        np.testing.assert_allclose(
            elevations(camera, up, Rotation.identity()), 0, atol=1e-10
        )
        self.assertAlmostEqual(
            elevations(camera, camera.apply(up), Rotation.identity())[0], -90
        )

    def test_derived_startup_fails_level(self):
        # Rounded unit directions derived independently from acceleration and
        # the first orientation. The camera was reported to face horizontally.
        camera = Rotation.from_euler("x", 90, degrees=True)
        up = [-0.06531, 0.98420, 0.16456]
        pose = Rotation.from_quat([0.47428, -0.43895, -0.55435, 0.52448])
        np.testing.assert_allclose(
            elevations(camera, up, pose), [79.80, 79.79], atol=0.01
        )

    def test_reject_either_wrong_sign(self):
        for gyro, pose in [(35, -35), (-35, 35)]:
            source, _ = fixture(2, gyro)
            _, poses = fixture(2, pose)
            self.assertFalse(check(source, poses, 0, 2.5, 0, 1, [3, 4, 0, -35, 0]))

    def test_reject_wrong_elevation_and_missing_coverage(self):
        self.assertFalse(check(*fixture(2, 35), 0, 2.5, 10, 1, None))
        with self.assertRaisesRegex(ValueError, "cover"):
            check(*fixture(2, 35), 0, 2.5, 0, 1, [3, 5, 0, -35, 0])

    def test_signed_yaw_and_pitch(self):
        for axis, angle, b, c in [
            (2, 35, [0, -35, 0], [35, 0, 0]),
            (0, -22, [-22, 0, 0], [0, -22, 0]),
        ]:
            for cam, expected in enumerate((b, c)):
                with self.subTest(cam=cam, axis=axis):
                    self.assertTrue(
                        check(
                            *fixture(axis, angle), cam, 2.5, 0, 0.01, [3, 4, *expected]
                        )
                    )
                    self.assertFalse(
                        check(
                            *fixture(axis, angle),
                            cam,
                            2.5,
                            0,
                            0.01,
                            [3, 4, *np.negative(expected)],
                        )
                    )


if __name__ == "__main__":
    unittest.main()
