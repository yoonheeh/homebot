"""Create a four-second synthetic stereo rotation for camera-free smoke tests."""

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import dataset
else:
    import dataset


def create(root):
    k = [[450.0, 0, 320], [0, 450.0, 200], [0, 0, 1.0]]
    t = np.eye(3, 4)
    b = t.copy()
    b[0, 3] = -0.075
    texture = np.random.default_rng(122).integers(0, 256, (600, 900), dtype=np.uint8)
    with dataset.Writer(root) as w:
        w.info.update(
            device="synthetic",
            camera="640x400 GRAY8 20Hz",
            imu="200Hz rad/s m/s^2",
            original=[[k, [0.0] * 5, x.tolist()] for x in [t, b]],
            active_stereo=b.tolist(),
            active_imu_to_camera=[t.tolist(), b.tolist()],
            profile=None,
            emitted=80,
            streams={"gyro": {"count": 801}},
        )
        for i in range(801):
            # Three stationary seconds, then a roll about the optical axis.
            a = 0.2 * max(0, i / 200 - 3)
            w.event(
                "imu",
                1 + i / 200,
                i,
                1 + i / 200,
                i,
                0,
                0,
                0.2 if i > 600 else 0,
                -9.81 * np.sin(a),
                -9.81 * np.cos(a),
                0,
            )
            if i % 10 == 0 and i:
                # The right camera sees the same textured plane shifted by ten pixels.
                img = cv2.warpAffine(
                    texture,
                    cv2.getRotationMatrix2D((450, 300), np.degrees(a), 1),
                    (900, 600),
                )
                s = 1 + i / 200 - 0.002
                w.event(
                    "pair",
                    s,
                    i // 10,
                    s,
                    i // 10,
                    i + 1,
                    s,
                    images=(
                        img[100:500, 130:770].tobytes(),
                        img[100:500, 140:780].tobytes(),
                    ),
                )
                w.event("emit", s)
                time.sleep(0.004)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    create(parser.parse_args().root)
