"""Compare two live pose CSVs against synchronized IMU reference poses."""

import argparse

import numpy as np
from scipy.spatial.transform import Rotation, Slerp


def load(path):
    rows = np.loadtxt(path, delimiter=",", skiprows=1, ndmin=2)
    if (
        len(rows) < 2
        or rows.shape[1] not in (8, 9)
        or not np.isfinite(rows).all()
        or np.any(np.diff(rows[:, 0]) <= 0)
        or not np.allclose(np.linalg.norm(rows[:, 4:8], axis=1), 1, atol=1e-4)
    ):
        raise ValueError(
            f"{path}: expected ordered, finite poses with unit quaternions"
        )
    return rows


def relative(position, rotation):
    origin = rotation[0].inv()
    return origin.apply(position - position[0]), origin * rotation


def compare(reference, factory, measured):
    times, i, j = np.intersect1d(factory[:, 0], measured[:, 0], return_indices=True)
    valid = (times >= reference[0, 0]) & (times <= reference[-1, 0])
    times = times[valid]
    if len(times) < 2:
        raise ValueError("Insufficient common poses")
    rt = reference[:, 0]
    position = np.column_stack(
        [np.interp(times, rt, col) for col in reference[:, 1:4].T]
    )
    rotation = Slerp(rt, Rotation.from_quat(reference[:, 4:8]))(times)
    p, q = relative(position, rotation)
    for data, indices in ((factory, i), (measured, j)):
        poses = data[indices[valid]]
        x, r = relative(poses[:, 1:4], Rotation.from_quat(poses[:, 4:8]))
        yield dict(
            total=len(data),
            common=len(times),
            position_rmse_m=float(np.sqrt(np.mean(np.sum((x - p) ** 2, axis=1)))),
            angle_rmse_deg=float(
                np.degrees(np.sqrt(np.mean((q.inv() * r).magnitude() ** 2)))
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("reference", "factory", "measured"):
        parser.add_argument(name, type=load)
    args = parser.parse_args()
    for label, result in zip(
        ("factory", "measured"), compare(args.reference, args.factory, args.measured)
    ):
        print(label, result)
