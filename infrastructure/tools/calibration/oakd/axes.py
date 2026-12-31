"""Check a stationary start and optional measured turn in one camera frame."""

import argparse
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

if __package__:
    from .calibration import cameras, check_stationary, records
else:
    from calibration import cameras, check_stationary, records


def load(path):
    poses = np.loadtxt(path, delimiter=",", skiprows=1, ndmin=2)
    if (
        len(poses) < 2
        or poses.shape[1] not in (8, 9)
        or not np.isfinite(poses).all()
        or np.any(np.diff(poses[:, 0]) <= 0)
        or not np.allclose(np.linalg.norm(poses[:, 4:8], axis=1), 1, atol=1e-4)
    ):
        raise ValueError(
            f"{path}: expected ordered, finite poses with unit quaternions"
        )
    return poses


def elevation(camera, up):
    direction = camera.apply(up)
    if not np.isfinite(direction).all() or np.linalg.norm(direction) == 0:
        raise ValueError("Missing up direction")
    return np.degrees(np.arctan2(direction[2], np.linalg.norm(direction[:2])))


def elevations(camera, accel, pose):
    # OpenVINS JPL global-to-IMU coefficients encode the inverse rotation
    # when read as a Hamilton quaternion by SciPy.
    up = pose.inv().apply([0, 0, 1])
    return elevation(camera, accel), elevation(camera, up)


def turns(camera, poses, imu, bias):
    # Integrate body rates in chronological order over the pose interval.
    start, stop = poses[[0, -1], 0]
    t = imu[:, 0]
    if not t[0] <= start < stop <= t[-1] or np.any(np.diff(t) > 0.01):
        raise ValueError("Missing IMU coverage")
    edges = np.clip(t, start, stop)
    dt = np.diff(edges)
    mid = edges[:-1] + dt / 2
    rates = np.column_stack([np.interp(mid, t, col) for col in imu[:, 1:4].T])
    gyro = Rotation.identity()
    for step in Rotation.from_rotvec((rates - bias) * dt[:, None]):
        gyro = gyro * step
    first, last = Rotation.from_quat(poses[[0, -1], 4:8])
    return [camera * r * camera.inv() for r in (gyro, first.inv() * last)]


def check(source, poses, camera_id, still_end, expected, tolerance, turn):
    header = cameras(source, {})[camera_id]
    matrix = header[4:].reshape(3, 4)[:, :3]
    if (
        not np.allclose(matrix.T @ matrix, np.eye(3), atol=1e-4)
        or np.linalg.det(matrix) < 0
    ):
        raise ValueError("Invalid camera rotation")
    camera = Rotation.from_matrix(matrix)
    if not (0 < tolerance < 90 and -90 <= expected <= 90 and poses[0, 0] <= still_end):
        raise ValueError("Check tolerance, elevation and stationary interval")
    samples = []
    end = turn[1] if turn else still_end
    for t, sample, _ in records(source):
        if sample is not None:
            samples.append([t, *sample])
            if t >= end:
                break
    if not samples or samples[-1][0] < end or samples[0][0] > poses[0, 0]:
        raise ValueError("Recording does not cover requested interval")
    imu = np.array(samples)
    still = imu[imu[:, 0] <= still_end]
    check_stationary(still, "initial interval")
    mean = still[:, 1:].mean(axis=0)
    angles = elevations(camera, mean[3:], Rotation.from_quat(poses[0, 4:8]))
    print("Elevation (degrees), accelerometer and first pose:", *angles)
    errors = [abs(a - expected) for a in angles]
    if turn:
        start, stop, *xyz = turn
        if not (
            still_end <= start < stop
            and tolerance < np.linalg.norm(xyz) < 180 - tolerance
        ):
            raise ValueError(
                "Choose a distinct, signed turn after the stationary interval"
            )
        segment = poses[(poses[:, 0] >= start) & (poses[:, 0] <= stop)]
        if len(segment) < 2 or segment[0, 0] != start or segment[-1, 0] != stop:
            raise ValueError("Use exact device_s values from the pose CSV")
        reference = Rotation.from_rotvec(xyz, degrees=True)
        for name, r in zip(("gyro", "poses"), turns(camera, segment, imu, mean[:3])):
            error = np.degrees((reference.inv() * r).magnitude())
            print(
                name,
                "rotation vector (degrees)",
                r.as_rotvec(degrees=True),
                "error",
                error,
            )
            errors.append(error)
    return max(errors) <= tolerance


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("poses", type=load)
    parser.add_argument("--camera", choices=["B", "C"], required=True)
    parser.add_argument("--still-end", type=float, required=True)
    parser.add_argument("--elevation", type=float, required=True)
    parser.add_argument("--tolerance", type=float, required=True)
    parser.add_argument(
        "--turn", type=float, nargs=5, metavar=("START", "STOP", "RX", "RY", "RZ")
    )
    args = parser.parse_args()
    with args.recording.open("rb") as source:
        if not check(
            source,
            args.poses,
            "BC".index(args.camera),
            args.still_end,
            args.elevation,
            args.tolerance,
            args.turn,
        ):
            raise SystemExit("Outside measured tolerance")
