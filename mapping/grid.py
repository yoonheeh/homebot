"""Replay rectified optical-axis depth and OpenVINS poses into a local grid."""

import argparse
import csv
from pathlib import Path

import numpy as np


def read_poses(path):
    poses = {}
    with open(path, newline="") as stream:
        for row in csv.DictReader(stream):
            t = float(row["device_s"])
            if t in poses or not np.isfinite(t):
                raise ValueError("Expected unique, finite pose timestamps")
            poses[t] = None
            if row["initialized"] != "1":
                continue
            p = np.array([float(row[k]) for k in ("x_m", "y_m", "z_m")])
            q = np.array([float(row[k]) for k in ("qx", "qy", "qz", "qw")])
            norm = np.linalg.norm(q)
            if not np.isfinite(p).all() or not np.isclose(norm, 1, atol=1e-5):
                raise ValueError(f"Invalid pose at {t}")
            # Transpose the global-to-IMU JPL rotation to send IMU points to global.
            x, y, z, w = q / norm
            cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
            poses[t] = p, np.eye(3) + 2 * (w * cross + cross @ cross)
    return poses


def ray(start, end):
    """Bresenham cells up to but excluding the hit."""
    x, y = start
    u, v = end
    dx, dy = abs(u - x), abs(v - y)
    error = dx - dy
    while (x, y) != end:
        yield x, y
        twice = 2 * error
        if twice > -dy:
            error -= dy
            x += 1 if x < u else -1
        if twice < dx:
            error += dx
            y += 1 if y < v else -1


def replay(data, poses, resolution, floor):
    times = data["device_s"]
    depth = data["depth_m"]
    fx, fy, cx, cy = data["intrinsics"]
    transform = data["imu_to_camera"]
    if (
        times.ndim != 1
        or depth.ndim != 3
        or len(times) != len(depth)
        or not np.isfinite(times).all()
        or depth.dtype.kind != "f"
    ):
        raise ValueError("Expected timestamps and matching floating point depth images")
    if (
        not np.isfinite([resolution, floor, fx, fy, cx, cy]).all()
        or min(resolution, fx, fy) <= 0
    ):
        raise ValueError("Invalid grid or intrinsics")
    r = transform[:, :3]
    if (
        transform.shape != (3, 4)
        or not np.isfinite(transform).all()
        or not np.allclose(r.T @ r, np.eye(3), atol=1e-4)
        or np.linalg.det(r) <= 0
    ):
        raise ValueError("Expected rigid IMU-to-camera transform")

    def cell_indices(xy):
        # Rotation can put an exact boundary a few ulps below its integer.
        return np.floor(np.round(xy / resolution, 12)).astype(int)

    hits = set()
    free = set()
    matched = 0
    for t, image in zip(times, depth):
        pose = poses.get(t)
        if pose is None:
            continue
        matched += 1
        position, rotation = pose
        camera_to_world = rotation @ r.T
        origin = position - camera_to_world @ transform[:, 3]
        low, high = floor + 0.05, floor + 1.0
        if not low <= origin[2] <= high:
            continue
        v, u = np.nonzero(np.isfinite(image) & (image > 0) & (image <= 5))
        z = image[v, u]
        points = np.column_stack(((u - cx) * z / fx, (v - cy) * z / fy, z))
        world = points @ camera_to_world.T + origin
        band = world[(world[:, 2] >= low) & (world[:, 2] <= high)]
        start = tuple(cell_indices(origin[:2]).tolist())
        cells = cell_indices(band[:, :2])
        for cell in np.unique(cells, axis=0).tolist():
            end = tuple(cell)
            free.update(ray(start, end))
            hits.add(end)
    return hits, free - hits, matched


def render(hits, free):
    if not hits:
        raise ValueError(
            "No usable hits. Check timestamps, depth, calibration and floor."
        )
    xs, ys = zip(*(hits | free))
    columns = range(min(xs) - 1, max(xs) + 2)
    rows = []
    for y in range(max(ys) + 1, min(ys) - 2, -1):
        rows.append(
            "".join(
                "#" if (x, y) in hits else "." if (x, y) in free else "?"
                for x in columns
            )
        )
    return (min(xs) - 1, max(ys) + 1), "\n".join(rows) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("depth")
    parser.add_argument("poses")
    parser.add_argument("output", type=Path)
    parser.add_argument("--floor-m", required=True, type=float)
    parser.add_argument("--resolution", type=float, default=0.1)
    args = parser.parse_args()
    with np.load(args.depth) as data:
        hits, free, matched = replay(
            data, read_poses(args.poses), args.resolution, args.floor_m
        )
        print(f"Matched {matched}/{len(data['device_s'])} frames")
    corner, grid = render(hits, free)
    args.output.write_text(grid)
    print(f"Top left cell {corner}, {args.resolution} m/cell")


if __name__ == "__main__":
    main()
