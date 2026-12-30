"""Record the native viewer fixture without opening a window."""

import json
import sys

import numpy as np

from viewer import Subscriber, Trail
from test_map import grid, message, sample
from native_view import NativeView, _cloud


def check(path, current_only=False):
    s = Subscriber(Trail(), mapping=True)
    view = (
        NativeView("IMU", True, path)
        if current_only
        else NativeView("IMU", True, path, trail=True)
    )
    try:
        view.update(s, 0)
        metadata = sample(
            1,
            width=3,
            height=2,
            intrinsics=[3, 3, 1, 1],
            imu_to_camera=np.eye(3, 4).tolist(),
        )
        data = (
            json.dumps(metadata).encode() + b"\n" + np.arange(6, dtype="<f4").tobytes()
        )
        view.receive_depth(0, data[:-1])
        invalid = metadata | {"intrinsics": [1, 1, 10**99, 1]}
        view.receive_depth(0, json.dumps(invalid).encode() + b"\n" + data[-24:])
        assert not view.pending
        view.receive_depth(0, data)
        s.receive_grid(0, grid(1))
        s.receive(0.1, message(1, initialized=False))
        view.update(s, 0.1)
        assert view.depth is not None and view.depth[2][1, 2] == 5
        points = _cloud(view.depth[2], metadata["intrinsics"])
        assert len(points) == 5
        np.testing.assert_allclose(points[-1], [5 / 3, 0, 5])
        assert "Uninitialized" in view.status
        s.receive(0.2, message(2))
        s.receive(0.3, message(3, q_global_to_imu_jpl_xyzw=[0, 0, 2**-0.5, 2**-0.5]))
        view.update(s, 0.3)
        assert "90.0°" in view.status and "STALE" not in view.status
        view.update(s, 1)
        assert view.status.count("STALE") == 3
        s.receive(1, message(1, "b"))
        view.update(s, 1)
        assert view.depth is None and s.grid is None
        print(view.status)
    finally:
        view.close()


if __name__ == "__main__":
    check(sys.argv[1], "--current-only" in sys.argv[2:])
