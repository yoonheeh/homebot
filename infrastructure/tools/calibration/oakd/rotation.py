"""Experimental offline IMU-to-camera rotation fit from an oak_live recording."""

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

if __package__:
    from .calibration import cameras, check_stationary, records
else:
    from calibration import cameras, check_stationary, records


def geometry(headers):
    intrinsics = []
    transforms = []
    for header in headers:
        fx, fy, x, y = header[:4]
        if min(fx, fy) <= 0:
            raise ValueError("Expected positive focal lengths")
        intrinsics.append(np.array([[fx, 0, x], [0, fy, y], [0, 0, 1.0]]))
        transform = header[4:].reshape(3, 4)
        r = transform[:, :3]
        if not np.allclose(r.T @ r, np.eye(3), atol=1e-4) or np.linalg.det(r) < 0:
            raise ValueError("Invalid camera rotation")
        transforms.append(transform)
    left, right = transforms
    rotation = right[:, :3] @ left[:, :3].T
    offset = right[:, 3] - rotation @ left[:, 3]
    # CAM_C is about 75 mm to the right of CAM_B on the OAK-D Lite.
    baseline = -rotation.T @ offset
    if np.linalg.norm(baseline - [0.075, 0, 0]) > 0.01:
        raise ValueError(f"Unexpected CAM_B to CAM_C baseline (m): {baseline}")
    return *intrinsics, rotation, offset


def track(first, second, points):
    options = {"winSize": (31, 31), "maxLevel": 4}
    target, forward, _ = cv2.calcOpticalFlowPyrLK(
        first, second, points, None, **options
    )
    back, reverse, _ = cv2.calcOpticalFlowPyrLK(second, first, target, None, **options)
    good = (forward[:, 0] * reverse[:, 0] > 0) & (
        np.linalg.norm(back - points, axis=1) < 0.8
    )
    return target, good


def visual(first, last, stereo):
    left, right = first
    k, other, rotation, offset = stereo
    corners = cv2.goodFeaturesToTrack(left, 800, 0.005, 7)
    if corners is None or len(corners) < 12:
        return None
    x = corners.reshape(-1, 2)
    y, good = track(left, right, x)
    homogeneous = cv2.triangulatePoints(
        k @ np.eye(3, 4), other @ np.c_[rotation, offset], x.T, y.T
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        xyz = (homogeneous[:3] / homogeneous[3]).T
        q = (xyz @ rotation.T + offset) @ other.T
        error = np.linalg.norm(q[:, :2] / q[:, 2:] - y, axis=1)
    keep = good & (error < 1.25) & (xyz[:, 2] > 0.2) & (xyz[:, 2] < 12) & (q[:, 2] > 0)
    if keep.sum() < 12:
        return None
    pixels, valid = track(left, last, x[keep])
    points = xyz[keep][valid]
    pixels = pixels[valid]
    if len(points) < 12:
        return None
    ok, vector, translation, indices = cv2.solvePnPRansac(
        points, pixels, k, None, iterationsCount=300, reprojectionError=1.5
    )
    if not ok or len(indices) < 12:
        return None
    ids = indices[:, 0]
    vector, _ = cv2.solvePnPRefineLM(
        points[ids], pixels[ids], k, None, vector, translation
    )
    # PnP estimates scene motion in the later camera. Invert for camera motion.
    return Rotation.from_rotvec(vector.ravel()).inv().as_rotvec(degrees=True), len(ids)


def integrate(imu, bias, start, stop):
    t = imu[:, 0]
    if not t[0] <= start < stop <= t[-1]:
        raise ValueError("Missing gyro coverage")
    dt = np.diff(np.clip(t, start, stop))
    if np.any(dt > 0.01):
        raise ValueError("Gap in gyro data")
    # Left endpoint rates, composed in body order.
    delta = (imu[:-1, 1:4] - bias) * dt[:, None]
    result = Rotation.identity()
    for step in Rotation.from_rotvec(delta[dt > 0]):
        result = result * step
    return result.as_rotvec(degrees=True)


def fit(visual_deg, gyro_deg):
    # A single axis leaves rotation about that axis unconstrained. Require
    # at least one degree of aggregate motion in a second direction.
    for vectors in (visual_deg, gyro_deg):
        if len(vectors) < 3 or np.linalg.svd(vectors, compute_uv=False)[1] < 1:
            raise ValueError("Need more motion about two nonparallel axes")
    return Rotation.align_vectors(visual_deg, gyro_deg)[0]


def rms(matrix, visual_deg, gyro_deg):
    residual = gyro_deg @ matrix.T - visual_deg
    return np.sqrt(np.mean(np.sum(residual**2, axis=1)))


def profile(headers, relative, rotation):
    matrices = []
    for h, r in zip(headers, (rotation, relative @ rotation)):
        matrices.append(np.c_[r, h[7::4]].tolist())
    return {
        "T_cam_imu": matrices,
        "gyro_bias": [0] * 3,
        "accel_bias": [0] * 3,
        "accel_scale": [1] * 3,
        "imu_minus_camera_s": 0,
    }


def estimate(source, start, end, still_end):
    if not np.isfinite([start, end, still_end]).all() or not still_end <= start < end:
        raise ValueError("Expected still-end <= start < end in device seconds")
    headers = cameras(source, {})
    stereo = geometry(headers)
    samples = []
    intervals = []
    frame_count = 0
    previous_time, previous = None, None
    for t, sample, pair in records(source):
        if sample is not None:
            if t <= still_end or t >= start - 0.1:
                samples.append([t, *sample])
            if t > end + 0.1:
                break
        elif start < t <= end:
            if frame_count % 4 == 0:
                current = np.frombuffer(pair, np.uint8).reshape(2, 400, 640)
                if previous is not None:
                    motion = visual(previous, current[0], stereo)
                    if motion is not None:
                        intervals.append((previous_time, t, *motion))
                previous_time, previous = t, current
            frame_count += 1
    if not samples or samples[0][0] >= still_end or samples[-1][0] < end:
        raise ValueError("Recording does not cover requested times")
    imu = np.array(samples)
    prefix = imu[imu[:, 0] < still_end]
    check_stationary(prefix, "stationary prefix")
    bias = prefix[:, 1:4].mean(axis=0)
    if len(intervals) < 6:
        raise ValueError("Need at least six tracked four-frame intervals")
    gyro = np.array([integrate(imu, bias, t, u) for t, u, _, _ in intervals])
    observed = np.array([v for _, _, v, _ in intervals])
    inliers = [n for _, _, _, n in intervals]
    rotation = fit(observed, gyro).as_matrix()
    factory = headers[0][4:].reshape(3, 4)[:, :3]
    print(
        f"Experimental fit: {len(intervals)}/{(frame_count - 1) // 4} intervals, {min(inliers)}–{max(inliers)} PnP inliers",
        file=sys.stderr,
    )
    print(
        f"Rotation vector RMS (deg): factory {rms(factory, observed, gyro):.6f}, fitted {rms(rotation, observed, gyro):.6f}",
        file=sys.stderr,
    )
    for i in (0, 1):
        train = slice(i, None, 2)
        test = slice(1 - i, None, 2)
        split = fit(observed[train], gyro[train]).as_matrix()
        print(
            f"Held-out RMS (deg), train parity {i}: {rms(split, observed[test], gyro[test]):.6f}",
            file=sys.stderr,
        )
    return profile(headers, stereo[2], rotation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument(
        "--start", type=float, required=True, help="exclusive device seconds"
    )
    parser.add_argument(
        "--end", type=float, required=True, help="inclusive device seconds"
    )
    parser.add_argument(
        "--still-end",
        type=float,
        required=True,
        help="use earlier samples for gyro bias",
    )
    args = parser.parse_args()
    cv2.setNumThreads(1)
    try:
        with args.recording.open("rb") as source:
            result = estimate(source, args.start, args.end, args.still_end)
    except (OSError, ValueError, cv2.error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
