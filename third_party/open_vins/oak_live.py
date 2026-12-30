"""Stream OAK-D Lite measurements to the OpenVINS live executable."""

import argparse
import subprocess
import sys
import time
import uuid
from collections import deque
from contextlib import nullcontext
from pathlib import Path

import cv2
import depthai as dai
import numpy as np


class Stream:
    def __init__(self):
        self.count = self.lost = 0
        self.last = self.first = self.max_gap = 0

    def observe(self, timestamp, sequence):
        t = timestamp.total_seconds()
        if self.count:
            if t <= self.last or sequence <= self.sequence:
                raise ValueError("Nonmonotonic sensor data")
            self.lost += sequence - self.sequence - 1
            self.max_gap = max(self.max_gap, t - self.last)
        else:
            self.first = t
        self.count += 1
        self.sequence = sequence
        self.last = t
        return t

    def __str__(self):
        hz = (self.count - 1) / (self.last - self.first) if self.count > 1 else 0
        return f"{self.count} samples {hz:.3f} Hz missing={self.lost} max_gap_ms={1000 * self.max_gap:.3f}"


def line(pipe, *fields):
    pipe.write((" ".join(map(str, fields)) + "\n").encode())


def camera(pipeline, cal, socket, pipe, calibration):
    size = (640, 400)
    k = np.array(cal.getCameraIntrinsics(socket, *size))
    d = np.array(cal.getDistortionCoefficients(socket))
    transform = np.array(cal.getImuToCameraExtrinsics(socket, False))[:3]
    transform[:, 3] *= 0.01  # DepthAI returns centimeters.
    if not (
        np.isfinite(k).all()
        and np.isfinite(d).all()
        and k[0, 0] > 0
        and k[1, 1] > 0
        and np.isfinite(transform).all()
        and np.linalg.norm(transform[:, 3]) > 0
    ):
        raise ValueError("Missing camera or IMU calibration")
    r = transform[:, :3]
    if not (np.allclose(r.T @ r, np.eye(3), atol=1e-4) and np.linalg.det(r) > 0):
        raise ValueError("Invalid IMU to camera rotation")
    print(socket, k, d, transform, flush=True)
    line(pipe, k[0, 0], k[1, 1], k[0, 2], k[1, 2], *transform.flat)
    calibration.append((k, d, transform))
    maps = cv2.initUndistortRectifyMap(k, d, None, k, size, cv2.CV_16SC2)
    cam = pipeline.create(dai.node.Camera).build(socket)
    out = cam.requestOutput(size, dai.ImgFrame.Type.GRAY8, dai.ImgResizeMode.CROP, 15.0)
    return out.createOutputQueue(maxSize=8, blocking=False), maps


def displacement(previous, image):
    """Median left-camera motion in pixels between adjacent exposures."""
    if previous is not None:
        points = cv2.goodFeaturesToTrack(previous, 100, 0.01, 12)
        if points is not None:
            moved, status, _ = cv2.calcOpticalFlowPyrLK(previous, image, points, None)
            delta = (moved - points)[status.ravel() == 1].reshape(-1, 2)
            if len(delta) >= 10:
                return (
                    len(delta),
                    *np.median(delta, axis=0),
                    np.median(np.linalg.norm(delta, axis=1)),
                )
    return 0, float("nan"), float("nan"), float("nan")


def capture(pipeline, pipe, seconds, motion=None, stop_file=None, depth=None):
    dev = pipeline.getDefaultDevice()
    print(dev.getDeviceName(), dev.getConnectedIMU(), dev.getUsbSpeed(), flush=True)
    if dev.getDeviceName() != "OAK-D-LITE" or dev.getConnectedIMU() != "BMI270":
        raise ValueError("Expected OAK-D-LITE with BMI270")
    cal = dev.readCalibration()
    sockets = [dai.CameraBoardSocket.CAM_B, dai.CameraBoardSocket.CAM_C]
    calibration = []
    cameras = [camera(pipeline, cal, s, pipe, calibration) for s in sockets]
    if depth:
        stereo = np.array(cal.getCameraExtrinsics(*sockets, False), dtype=float)[:3]
        stereo[:, 3] *= 0.01
        depth.configure(calibration, stereo)
    imu = pipeline.create(dai.node.IMU)
    imu.enableIMUSensor(
        [dai.IMUSensor.ACCELEROMETER_RAW, dai.IMUSensor.GYROSCOPE_RAW], 200
    )
    imu.setBatchReportThreshold(4)
    imu.setMaxBatchReports(10)
    queue = imu.out.createOutputQueue(maxSize=64, blocking=False)
    pipeline.start()
    left, right, accel, gyro = streams = [Stream() for _ in range(4)]
    pending = deque()
    frames = [None, None]
    pairs = rejected = 0
    max_skew = 0
    initial_sum = np.zeros(6)
    peak_rotation = 0.0
    previous = None
    if motion:
        print("device_s,tracks,dx_px,dy_px,distance_px,peak_gyro_rad_s", file=motion)
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if stop_file and stop_file.exists():
            break
        for batch in queue.tryGetAll():
            for packet in batch.packets:
                a, g = packet.acceleroMeter, packet.gyroscope
                t = accel.observe(a.getTimestampDevice(), a.sequence)
                if gyro.observe(g.getTimestampDevice(), g.sequence) != t:
                    raise ValueError("BMI270 samples have different timestamps")
                reading = np.array([a.x, a.y, a.z, g.x, g.y, g.z])
                if not np.isfinite(reading).all():
                    raise ValueError("Nonfinite IMU reading")
                peak_rotation = max(peak_rotation, np.linalg.norm(reading[3:]))
                if accel.count <= 200:
                    initial_sum += reading
                    if accel.count == 200:
                        mean = initial_sum / 200
                        print(
                            "First 200 samples: mean accel m/s²",
                            mean[:3],
                            "norm",
                            np.linalg.norm(mean[:3]),
                            "mean gyro rad/s",
                            mean[3:],
                            flush=True,
                        )
                pending.append((t, g.x, g.y, g.z, a.x, a.y, a.z))
        if len(pending) > 1000:
            raise RuntimeError("No usable stereo pairs for five seconds")
        for i, (q, _) in enumerate(cameras):
            if frames[i] is None:
                frames[i] = q.tryGet()
                if frames[i] is not None:
                    streams[i].observe(
                        frames[i].getTimestampDevice(dai.CameraExposureOffset.MIDDLE),
                        frames[i].getSequenceNum(),
                    )
        if any(f is None for f in frames) or not pending or pending[-1][0] <= left.last:
            time.sleep(0.001)
            continue
        skew = abs(left.last - right.last)
        if skew > 0.001:
            frames[int(right.last < left.last)] = None
            rejected += 1
            continue
        if left.last <= accel.first:
            frames = [None, None]
            rejected += 2
            continue
        max_skew = max(max_skew, skew)
        interval_peak = 0.0
        while pending:
            sample = pending.popleft()
            if motion:
                interval_peak = max(interval_peak, np.linalg.norm(sample[1:4]))
            line(pipe, "I", *sample)
            if sample[0] > left.last:
                break
        line(pipe, "F", left.last)
        raw = []
        for i, (frame, (_, maps)) in enumerate(zip(frames, cameras)):
            raw.append(frame.getCvFrame())
            image = cv2.remap(raw[-1], *maps, cv2.INTER_LINEAR)
            if image.shape != (400, 640) or image.dtype != np.uint8:
                raise ValueError("Expected 640x400 grayscale")
            if not pairs:
                print("first image mean, stddev", image.mean(), image.std(), flush=True)
            if motion and i == 0:
                print(
                    left.last,
                    *displacement(previous, image),
                    interval_peak,
                    file=motion,
                    sep=",",
                    flush=True,
                )
                previous = image
            pipe.write(image.tobytes())
        if depth:
            depth.offer(left.last, raw)
        frames = [None, None]
        pairs += 1
    line(pipe, "E")
    for name, stream in zip(("left", "right", "accel", "gyro"), streams):
        print(name, stream)
    print(f"pairs={pairs} rejected_images={rejected} max_skew_ms={max_skew * 1000:.3f}")
    print("Peak gyro magnitude rad/s", peak_rotation)
    if not pairs:
        raise RuntimeError("No stereo data")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--output", default="poses.csv")
    parser.add_argument(
        "--motion", type=Path, help="Write per-frame optical flow and gyro peaks"
    )
    parser.add_argument("--stop-file", type=Path, help="Finish when this file appears")
    parser.add_argument("--zenoh", action="store_true", help="Publish live poses")
    parser.add_argument("--metric-depth", action="store_true")
    parser.add_argument("--connect")
    args = parser.parse_args()
    if (args.metric_depth or args.connect) and not args.zenoh:
        parser.error("--metric-depth and --connect require --zenoh")
    if args.stop_file and args.stop_file.exists():
        parser.error("Stop file already exists")
    if args.motion and args.motion.resolve() == Path(args.output).resolve():
        parser.error("Use separate files for poses and motion")
    command = ["./live", args.output]
    if args.zenoh:
        command = [
            sys.executable,
            str(Path(__file__).with_name("pose_stream.py")),
            "live",
            args.output,
        ]
        if args.connect:
            command.extend(["--connect", args.connect])
        if args.metric_depth:
            import metric_depth

            stream_id = uuid.uuid4().hex
            command.extend(["--stream-id", stream_id])
    with (
        args.motion.open("x") if args.motion else nullcontext() as motion,
        subprocess.Popen(command, stdin=subprocess.PIPE) as process,
        dai.Pipeline() as pipeline,
    ):
        inputs = (pipeline, process.stdin, args.seconds, motion, args.stop_file)
        if args.metric_depth:
            metric_depth.capture_with_depth(capture, stream_id, args.connect, *inputs)
        else:
            capture(*inputs)
    raise SystemExit(process.returncode)
