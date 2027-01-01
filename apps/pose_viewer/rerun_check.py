"""Record the native viewer fixture without opening a window."""

import json
import sys

import numpy as np

from viewer import Subscriber, Trail, camera_forward
from test_map import grid, message, sample
from native_view import NativeView, _cloud


def check(path, current_only=False, calibrated=False):
    matrix = [[0, 0, 1, 0.11], [1, 0, 0, 0], [0, 1, 0, 0.23]]
    mount = camera_forward({"T_cam_imu": [matrix, matrix]}) if calibrated else None
    s = Subscriber(Trail(), mount, mapping=True)
    view = (
        NativeView("IMU", True, path, calibrated=calibrated)
        if current_only
        else NativeView("IMU", True, path, trail=True, calibrated=calibrated)
    )
    try:
        view.update(s, 0)
        assert "unknown until first pose" in view.status
        metadata = sample(
            1,
            width=3,
            height=2,
            intrinsics=[3, 3, 1, 1],
            imu_to_camera=np.eye(3, 4).tolist(),
        )
        data = (
            json.dumps(metadata).encode()
            + b"\n"
            + np.array([0, 1, 2, 3, 61.7, 5], dtype="<f4").tobytes()
        )
        view.receive_depth(0, data[:-1])
        invalid = metadata | {"intrinsics": [1, 1, 10**99, 1]}
        view.receive_depth(0, json.dumps(invalid).encode() + b"\n" + data[-24:])
        assert not view.pending
        view.receive_depth(0, data)
        s.receive_grid(0, grid(1))
        s.receive(0.1, message(1, initialized=False, zero_velocity_update=True))
        view.update(s, 0.1)
        assert view.depth is not None and view.depth[2][1, 2] == 5
        np.testing.assert_allclose(view.depth[2][1, 1], 61.7)
        points = _cloud(view.depth[2], metadata["intrinsics"])
        assert len(points) == 5
        np.testing.assert_allclose(points[-1], [5 / 3, 0, 5])
        assert "Depth input: 3 × 2 pixels" in view.status
        assert "IMU initialized · first full visual update pending" in view.status
        assert "zero-velocity update: yes" in view.status
        s.receive(
            0.2, message(2, position_m=[0.2, 0, 0.25], zero_velocity_update=False)
        )
        view.update(s, 0.2)
        assert "first full visual update complete" in view.status
        assert "zero-velocity update: no" in view.status
        assert s.trail.current.z == 0.25
        s.receive(
            0.3,
            message(
                3,
                position_m=[0.3, 0, -0.332],
                q_global_to_imu_jpl_xyzw=[0, 0, 2**-0.5, 2**-0.5],
            ),
        )
        view.update(s, 0.3)
        assert s.grid is not None and s.trail.current.z == -0.332
        assert "STALE" not in view.status
        if calibrated:
            assert "IMU origin" in view.status and "CAM_B +Z" in view.status
            assert "180.0°" in view.status
            np.testing.assert_allclose(s.trail.current.axes, [[-1, 0, 0]], atol=1e-10)
        else:
            assert "90.0°" in view.status
        view.update(s, 1)
        assert view.status.count("STALE") == 3
        s.receive(1, message(1, "b", generation=3))
        for generation in (1, 2, None):
            header = metadata | {"stream_id": "b" * 32}
            if generation is not None:
                header["generation"] = generation
            view.receive_depth(1, json.dumps(header).encode() + b"\n" + data[-24:])
        view.update(s, 1)
        assert "zero-velocity update: unknown" in view.status
        assert view.depth is None and s.grid is None
        header["generation"] = 3
        view.receive_depth(1, json.dumps(header).encode() + b"\n" + data[-24:])
        view.update(s, 1)
        assert view.depth is not None
        print(view.status)
    finally:
        view.close()


if __name__ == "__main__":
    check(sys.argv[1], "--current-only" in sys.argv[2:], "--calibrated" in sys.argv[2:])
