"""Record and replay the oak_live stream, or analyze stationary BMI270 data."""

import argparse
import json
import sys
from collections import deque
from pathlib import Path

import numpy as np

PAIR = 2 * 640 * 400


def stationary(path):
    samples = np.loadtxt(path, delimiter=",", ndmin=2)
    check_stationary(samples, path)
    return samples


def check_stationary(samples, path):
    if samples.shape[1] != 7 or len(samples) < 400 or not np.isfinite(samples).all():
        raise ValueError(f"{path}: expected >=400 finite t,gx,gy,gz,ax,ay,az rows")
    dt = np.diff(samples[:, 0])
    if dt.min() <= 0 or dt.max() > 1.5 * np.median(dt):
        raise ValueError(f"{path}: irregular IMU timestamps")
    if (
        np.max(np.linalg.norm(samples[:, 1:4], axis=1)) > 0.1
        or np.max(samples[:, 4:].std(axis=0)) > 0.2
    ):
        raise ValueError(f"{path}: excessive motion")


def fit(faces, gravity):
    means = np.array([stationary(path)[:, 1:].mean(axis=0) for path in faces])
    plus, minus = means[::2, 3:], means[1::2, 3:]
    raw = np.vstack((plus, minus))
    if (
        not np.isfinite(gravity)
        or gravity <= 0
        or not np.allclose(raw / gravity, np.vstack((np.eye(3), -np.eye(3))), atol=0.15)
    ):
        raise ValueError("Expected stationary +X -X +Y -Y +Z -Z in sensor axes")
    return {
        "gyro_bias": means[:, :3].mean(axis=0).tolist(),
        "accel_bias": np.diag((plus + minus) / 2).tolist(),
        "accel_scale": (2 * gravity / np.diag(plus - minus)).tolist(),
    }


def allan(samples):
    """Overlapping Allan deviation using adjacent block means."""
    dt = np.mean(np.diff(samples[:, 0]))
    sums = np.vstack((np.zeros(6), samples[:, 1:].cumsum(axis=0)))
    n = 1
    while 10 * n <= len(samples):
        means = (sums[n:] - sums[:-n]) / n
        yield n * dt, np.sqrt(np.mean((means[n:] - means[:-n]) ** 2, axis=0) / 2)
        n *= 2


def vector(values, size):
    v = np.asarray(values, dtype=float)
    if v.shape != (size,) or not np.isfinite(v).all():
        raise ValueError(f"Expected {size} finite numbers")
    return v


def cameras(source, profile):
    headers = [vector(source.readline().split(), 16) for _ in range(2)]
    if "T_cam_imu" in profile:
        transforms = np.asarray(profile["T_cam_imu"], dtype=float)
        if transforms.shape != (2, 3, 4) or not np.isfinite(transforms).all():
            raise ValueError("Expected two finite 3x4 IMU-to-camera matrices")
        for header, matrix in zip(headers, transforms):
            r = matrix[:, :3]
            if not np.allclose(r.T @ r, np.eye(3), atol=1e-4) or np.linalg.det(r) < 0:
                raise ValueError("Invalid rotation")
            header[4:] = matrix.ravel()
    return headers


def records(source):
    last = {b"I": -np.inf, b"F": -np.inf}
    while True:
        row = source.readline()
        if row == b"E\n" and not source.read(1):
            return
        fields = row.split()
        if not fields or fields[0] not in last:
            raise ValueError("Missing end marker or invalid record")
        kind = fields[0]
        values = vector(fields[1:], 7 if kind == b"I" else 1)
        t = values[0]
        if t <= last[kind]:
            raise ValueError("Nonmonotonic timestamps")
        last[kind] = t
        if kind == b"I":
            yield t, values[1:], None
        else:
            pair = source.read(PAIR)
            if len(pair) != PAIR:
                raise ValueError("Truncated stereo pair")
            yield t, None, pair


def line(output, *values):
    output.write((" ".join(map(str, values)) + "\n").encode())


def replay(source, output, profile):
    bias = np.r_[vector(profile["gyro_bias"], 3), vector(profile["accel_bias"], 3)]
    scale = vector(profile["accel_scale"], 3)
    offset = float(profile.get("imu_minus_camera_s", 0))
    if not np.isfinite(offset) or abs(offset) > 0.1 or min(scale) <= 0:
        raise ValueError("Expected positive scales and offset within 100 ms")
    for header in cameras(source, profile):
        line(output, *header)
    # Keep frame timestamps in device time. Delay frames until a corrected
    # IMU sample follows them, even when it comes from the next frame.
    frames = deque()
    first = latest = None
    written = 0
    for t, sample, pair in records(source):
        if pair is None:
            latest = t - offset
            if first is None:
                first = latest
            sample -= bias
            sample[3:] *= scale
            line(output, "I", latest, *sample)
        else:
            frames.append((t, pair))
        while frames and latest is not None and frames[0][0] < latest:
            stamp, images = frames.popleft()
            if stamp > first:
                line(output, "F", stamp)
                output.write(images)
                written += 1
    if not written:
        raise ValueError("No frames covered by IMU")
    if frames:
        print(
            f"Skipped {len(frames)} trailing frames without IMU coverage",
            file=sys.stderr,
        )
    line(output, "E")


def export_target(source, directory):
    """Export synchronized, undistorted stereo pairs and native IMU for Kalibr."""
    import cv2

    headers = cameras(source, {})
    directory.mkdir()
    cameras_out = [directory / name for name in ("cam0", "cam1")]
    for folder, header in zip(cameras_out, headers):
        folder.mkdir()
        print(folder.name, "fx fy cx cy and factory T_cam_imu", *header)
    with (directory / "imu0.csv").open("x") as imu:
        for t, sample, pair in records(source):
            stamp = round(t * 1e9)
            if sample is not None:
                print(stamp, *sample, sep=",", file=imu)
            else:
                images = np.frombuffer(pair, np.uint8).reshape(2, 400, 640)
                for folder, image in zip(cameras_out, images):
                    if not cv2.imwrite(str(folder / f"{stamp}.png"), image):
                        raise OSError("Could not save stereo image")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    record = commands.add_parser("record")
    record.add_argument("file", type=Path)
    record.add_argument("--dataset", type=Path)
    record.add_argument("seconds", type=float)
    fit_parser = commands.add_parser("fit")
    fit_parser.add_argument("faces", nargs=6)
    fit_parser.add_argument("--gravity", type=float, default=9.81)
    for name in ("allan", "replay", "extract", "target", "validate"):
        cmd = commands.add_parser(name)
        cmd.add_argument("file", type=Path)
        if name == "target":
            cmd.add_argument("directory", type=Path)
        if name in ("replay", "validate"):
            cmd.add_argument("profile", type=Path)
    args = parser.parse_args()
    if args.command == "record":
        if __package__:
            from .capture import capture, dai
        else:
            from capture import capture, dai

        with args.file.open("xb") as out, dai.Pipeline() as pipeline:
            if args.dataset:
                if __package__:
                    from .dataset import Writer
                else:
                    from dataset import Writer
                with Writer(args.dataset, replay=str(args.file.resolve())) as writer:
                    capture(pipeline, out, args.seconds, dataset=writer)
            else:
                capture(pipeline, out, args.seconds)
    elif args.command == "fit":
        print(json.dumps(fit(args.faces, args.gravity), indent=2))
    elif args.command == "allan":
        for tau, dev in allan(stationary(args.file)):
            print(tau, *dev, sep=",")
    elif args.command == "target":
        with args.file.open("rb") as source:
            export_target(source, args.directory)
    elif args.command == "validate":
        profile = json.loads(args.profile.read_text())
        mean = stationary(args.file)[:, 1:].mean(axis=0)
        for name, g, a in [
            ("factory", mean[:3], mean[3:]),
            (
                "corrected",
                mean[:3] - vector(profile["gyro_bias"], 3),
                (mean[3:] - vector(profile["accel_bias"], 3))
                * vector(profile["accel_scale"], 3),
            ),
        ]:
            print(
                name, "gyro rad/s", np.linalg.norm(g), "accel m/s^2", np.linalg.norm(a)
            )
    elif args.command == "extract":
        with args.file.open("rb") as source:
            cameras(source, {})
            for t, sample, _ in records(source):
                if sample is not None:
                    print(t, *sample, sep=",")
    else:
        with args.file.open("rb") as source:
            replay(source, sys.stdout.buffer, json.loads(args.profile.read_text()))


if __name__ == "__main__":
    main()
