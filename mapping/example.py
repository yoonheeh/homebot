"""Two views of a wall at y=2.125 m, with a 125 mm forward camera offset."""

import sys

import numpy as np


def scene():
    return {
        "device_s": np.array([4.0, 5.0]),
        "depth_m": np.array([[[2.0] * 9], [[1.0] * 9]]),
        "intrinsics": np.array([4.0, 4.0, 4.0, 0.0]),
        "imu_to_camera": np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, -0.125]]),
    }


if __name__ == "__main__":
    np.savez(sys.argv[1], **scene())
