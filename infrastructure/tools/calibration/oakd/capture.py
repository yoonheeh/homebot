"""Write OAK-D Lite stereo images and raw BMI270 measurements to a binary stream."""

import json
import time
from collections import deque

import cv2
import depthai as dai
import numpy as np


def device_version(read):
    try:
        return str(read())
    except RuntimeError:
        return None


class Profile:
    """Live equivalent of calibration.replay, also usable in standalone capture."""

    def __init__(self, path):
        self.data = data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise TypeError("Expected a calibration object")

        def numbers(key, shape):
            values = np.asarray(data.get(key))
            if (
                values.shape != shape
                or values.dtype.kind not in "iuf"
                or not np.isfinite(values).all()
            ):
                raise ValueError(f"Expected finite {key} with shape {shape}")
            return values.astype(float)

        self.bias = np.r_[numbers("gyro_bias", (3,)), numbers("accel_bias", (3,))]
        self.scale = numbers("accel_scale", (3,))
        self.offset = (
            numbers("imu_minus_camera_s", ()).item()
            if "imu_minus_camera_s" in data
            else 0.0
        )
        if min(self.scale) <= 0 or abs(self.offset) > 0.1:
            raise ValueError("Expected positive scales and offset within 100 ms")
        self.transforms = None
        if "T_cam_imu" in data:
            self.transforms = numbers("T_cam_imu", (2, 3, 4))
            for r in self.transforms[:, :, :3]:
                if (
                    not np.allclose(r.T @ r, np.eye(3), atol=1e-4)
                    or np.linalg.det(r) <= 0
                ):
                    raise ValueError("Invalid T_cam_imu rotation")
            left, right = self.transforms
            rotation = right[:, :3] @ left[:, :3].T
            translation = right[:, 3] - rotation @ left[:, 3]
            if not np.isfinite(translation).all() or translation[0] >= 0:
                raise ValueError("Expected left-to-right stereo baseline")
            self.stereo = np.column_stack((rotation, translation))
        print(
            "Calibration",
            path,
            "gyro/accel biases",
            self.bias,
            "accel scale",
            self.scale,
            "IMU minus camera (s)",
            self.offset,
            "extrinsics",
            "profile" if self.transforms is not None else "device",
            flush=True,
        )

    def correct(self, sample):
        values = np.asarray(sample[1:]) - self.bias
        values[3:] *= self.scale
        if not np.isfinite(values).all():
            raise ValueError("Nonfinite corrected IMU sample")
        return (sample[0] - self.offset, *values)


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


def camera(pipeline, cal, socket, pipe, calibration, transform):
    size = (640, 400)
    k = np.array(cal.getCameraIntrinsics(socket, *size))
    d = np.array(cal.getDistortionCoefficients(socket))
    device_transform = transform is None
    if device_transform:
        transform = np.array(cal.getImuToCameraExtrinsics(socket, False), dtype=float)[
            :3
        ]
        transform[:, 3] *= 0.01  # DepthAI returns centimeters.
    if not (
        np.isfinite(k).all()
        and np.isfinite(d).all()
        and k[0, 0] > 0
        and k[1, 1] > 0
        and np.isfinite(transform).all()
        and (not device_transform or np.linalg.norm(transform[:, 3]) > 0)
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


def capture(
    pipeline,
    pipe,
    seconds,
    motion=None,
    stop_file=None,
    depth=None,
    profile=None,
    dataset=None,
):
    """Optionally call depth.configure once and depth.offer for each accepted pair."""
    dev = pipeline.getDefaultDevice()
    print(dev.getDeviceName(), dev.getConnectedIMU(), dev.getUsbSpeed(), flush=True)
    if dev.getDeviceName() != "OAK-D-LITE" or dev.getConnectedIMU() != "BMI270":
        raise ValueError("Expected OAK-D-LITE with BMI270")
    cal = dev.readCalibration()
    sockets = [dai.CameraBoardSocket.CAM_B, dai.CameraBoardSocket.CAM_C]
    calibration = []
    transforms = profile.transforms if profile else None
    cameras = [
        camera(
            pipeline,
            cal,
            socket,
            pipe,
            calibration,
            None if transforms is None else transforms[i],
        )
        for i, socket in enumerate(sockets)
    ]
    if depth is not None or dataset:
        if transforms is None:
            stereo = np.array(cal.getCameraExtrinsics(*sockets, False), dtype=float)[:3]
            stereo[:, 3] *= 0.01  # DepthAI returns centimeters.
        else:
            stereo = profile.stereo
        if depth is not None:
            depth.configure(calibration, stereo)
            if dataset:
                depth.dataset = dataset
        if dataset:
            original = []
            for socket, (k, d, _) in zip(sockets, calibration):
                t = np.array(cal.getImuToCameraExtrinsics(socket, False), float)[:3]
                t[:, 3] *= 0.01
                original.append([k.tolist(), d.tolist(), t.tolist()])
            baseline = np.array(cal.getCameraExtrinsics(*sockets, False), float)[:3]
            baseline[:, 3] *= 0.01
            try:
                eeprom = dev.readFactoryCalibrationRaw().hex()
            except RuntimeError:
                eeprom = None
            dataset.info.update(
                clock="pair left device and host synchronized middle exposure seconds",
                original=original,
                original_stereo=baseline.tolist(),
                factory_eeprom_hex=eeprom,
                device_os=device_version(dev.getOSVersion),
                imu_firmware=device_version(dev.getIMUFirmwareVersion),
                active_stereo=stereo.tolist(),
                active_imu_to_camera=[t.tolist() for _, _, t in calibration],
                profile=profile.data if profile else None,
                camera="CAM_B CAM_C GRAY8 640x400 CROP 15Hz middle exposure",
                imu="BMI270 RAW 200Hz gyro rad/s then accel m/s^2",
                units="device seconds, pixels, meters",
                device=dev.getDeviceName(),
                device_id=str(dev.getDeviceId()),
                bootloader=device_version(dev.getBootloaderVersion),
                depthai=str(getattr(dai, "__version__", "unknown")),
                opencv=cv2.__version__,
                numpy=np.__version__,
                seconds=seconds,
            )
            dataset.manifest()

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

    def emit(stamp, pair, interval_peak):
        nonlocal previous, pairs
        line(pipe, "F", stamp)
        raw = []
        for i, (frame, (_, maps)) in enumerate(zip(pair, cameras)):
            raw.append(frame.getCvFrame())
            image = cv2.remap(raw[-1], *maps, cv2.INTER_LINEAR)
            if image.shape != (400, 640) or image.dtype != np.uint8:
                raise ValueError("Expected 640x400 grayscale")
            if not pairs:
                print("first image mean, stddev", image.mean(), image.std(), flush=True)
            if motion and i == 0:
                print(
                    stamp,
                    *displacement(previous, image),
                    interval_peak,
                    file=motion,
                    sep=",",
                    flush=True,
                )
                previous = image
            pipe.write(image.tobytes())
        if depth is not None:
            depth.offer(stamp, raw)
        if dataset:
            dataset.event("emit", stamp)
        pairs += 1

    waiting = deque()
    first = None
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
                if dataset:
                    dataset.event(
                        "imu",
                        t,
                        a.sequence,
                        gyro.last,
                        g.sequence,
                        g.x,
                        g.y,
                        g.z,
                        a.x,
                        a.y,
                        a.z,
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
            raw_sample = pending.popleft()
            sample = profile.correct(raw_sample) if profile else raw_sample
            if first is None:
                first = sample[0]
            if motion:
                interval_peak = max(interval_peak, np.linalg.norm(sample[1:4]))
            line(pipe, "I", *sample)
            # Replay sees only IMU samples written by raw capture. Release
            # delayed pairs immediately after the first strictly later sample.
            while waiting and waiting[0][0] < sample[0]:
                emit(*waiting.popleft())
            if raw_sample[0] > left.last:
                break
        if dataset:
            host = (
                frames[0].getTimestamp(dai.CameraExposureOffset.MIDDLE).total_seconds()
            )
            dataset.event(
                "pair",
                left.last,
                left.sequence,
                right.last,
                right.sequence,
                gyro.count - len(pending),
                host,
                images=tuple(f.getCvFrame().tobytes() for f in frames),
            )
        if left.last > first:
            if left.last < sample[0]:
                emit(left.last, frames, interval_peak)
            else:
                if len(waiting) >= 8:
                    raise RuntimeError("Too many frames awaiting corrected IMU")
                waiting.append((left.last, frames, interval_peak))
        frames = [None, None]
    if waiting:
        print("Skipped trailing frames without IMU coverage", len(waiting))
    line(pipe, "E")
    for name, stream in zip(("left", "right", "accel", "gyro"), streams):
        print(name, stream)
    print(f"pairs={pairs} rejected_images={rejected} max_skew_ms={max_skew * 1000:.3f}")
    print("Peak gyro magnitude rad/s", peak_rotation)
    if dataset:
        dataset.info.update(
            emitted=pairs,
            rejected_images=rejected,
            max_skew_s=max_skew,
            streams={
                name: vars(stream)
                for name, stream in zip(("left", "right", "accel", "gyro"), streams)
            },
        )
    if not pairs:
        raise RuntimeError("No stereo data")
