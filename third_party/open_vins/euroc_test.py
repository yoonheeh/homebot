"""Score MH_01_easy playback against the recorded IMU poses."""

import argparse
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation, Slerp


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timestamps(root, sensor):
    path = root / sensor / "data.csv"
    ns = np.loadtxt(path, delimiter=",", usecols=0, dtype=np.int64)
    count, period = {
        "cam0": (3682, 50_000_000),
        "cam1": (3682, 50_000_000),
        "imu0": (36820, 5_000_000),
        "state_groundtruth_estimate0": (36382, 5_000_000),
    }[sensor]
    require(len(ns) == count, f"Expected {count} samples in {path}, got {len(ns)}")
    require(np.all(np.abs(np.diff(ns) - period) <= 1000), f"Timestamp gap in {path}")
    return ns


def align(estimate, truth):
    """Fit one yaw and translation to all matched positions, keeping scale fixed."""
    a = estimate - estimate.mean(axis=0)
    b = truth - truth.mean(axis=0)
    cross = a[:, 0] @ b[:, 1] - a[:, 1] @ b[:, 0]
    dot = np.sum(a[:, :2] * b[:, :2])
    rotation = Rotation.from_euler("z", np.arctan2(cross, dot))
    return np.einsum("ij,nj->ni", rotation.as_matrix(), a) + truth.mean(
        axis=0
    ), rotation


def errors(root, origin, rows, output):
    sensor = "state_groundtruth_estimate0"
    times = (timestamps(root, sensor) - origin) * 1e-9
    reference = np.loadtxt(
        root / sensor / "data.csv", delimiter=",", usecols=range(1, 8)
    )
    t = rows["imu_s"]
    require(
        np.isfinite(t).all() and np.all(np.diff(t) > 0), "Non-increasing estimate times"
    )
    valid = (t >= times[0]) & (t <= times[-1])
    print(f"Matched {valid.sum()}/{len(t)} fresh poses within reference times")
    require(valid.mean() >= 0.99, "Less than 99% of fresh poses overlap the reference")
    t = t[valid]
    truth = np.column_stack([np.interp(t, times, axis) for axis in reference[:, :3].T])
    # EuRoC stores Hamilton wxyz. OpenVINS JPL global-to-IMU xyzw coefficients
    # represent the inverse (IMU-to-global) under SciPy's Hamilton convention.
    attitude = Slerp(times, Rotation.from_quat(reference[:, [4, 5, 6, 3]]))(t)
    xyz = np.column_stack([rows[key] for key in ("x", "y", "z")])
    quat = np.column_stack([rows[key] for key in ("qx", "qy", "qz", "qw")])
    require(np.isfinite(xyz).all() and np.isfinite(quat).all(), "Nonfinite estimate")
    require(np.allclose(np.linalg.norm(quat, axis=1), 1), "Invalid quaternion")
    aligned, yaw = align(xyz[valid], truth)
    distance = np.linalg.norm(aligned - truth, axis=1)
    angle = np.degrees(
        (attitude.inv() * yaw * Rotation.from_quat(quat[valid])).magnitude()
    )
    np.savetxt(
        output / "aligned.csv",
        np.column_stack((t, truth, aligned, distance, angle)),
        delimiter=",",
        comments="",
        header="imu_s,true_x,true_y,true_z,est_x,est_y,est_z,position_m,orientation_deg",
    )
    return np.sqrt(np.mean(distance**2)), np.sqrt(np.mean(angle**2))


def evaluate(root, output):
    camera = timestamps(root, "cam0")
    imu = timestamps(root, "imu0")
    require(
        np.array_equal(camera, timestamps(root, "cam1")), "Unpaired stereo timestamps"
    )
    poses = np.genfromtxt(
        output / "poses.csv", delimiter=",", names=True, dtype=None, encoding=None
    )
    require(np.array_equal(camera, poses["camera_ns"]), "Missing or reordered frames")
    expected = np.r_[np.searchsorted(imu, camera[1:], side="right"), len(imu)]
    require(np.array_equal(expected, poses["imu_count"]), "Incorrect IMU consumption")
    ready = poses["initialized"] == 1
    require(ready.any(), "Never initialized")
    first = np.flatnonzero(ready)[0]
    require(ready[first:].all(), "Lost initialization")
    fresh = poses["fresh"] == 1
    require(not fresh[:first].any(), "Pose reported before initialization")
    elapsed = (camera[first] - camera[0]) * 1e-9
    coverage = fresh[first:].mean()
    print(
        f"{len(camera)} pairs, {len(imu)} IMU samples, initialized after {elapsed:.3f} s"
    )
    print(f"Fresh poses: {fresh.sum()}/{len(camera) - first} ({coverage:.4%})")
    require(elapsed <= 45.0, "Initialization exceeded 45 seconds")
    require(fresh[first:].all(), "Missing pose after initialization")
    position, orientation = errors(root, camera[0], poses[fresh], output)
    print(f"RMSE: {position:.6f} m, {orientation:.6f} degrees")
    require(position <= 0.11, "Position RMSE exceeded 0.11 m")
    require(orientation <= 1.5, "Orientation RMSE exceeded 1.5 degrees")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mav0", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    evaluate(args.mav0, args.output)
