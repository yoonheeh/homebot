"""Publish rectified optical Z in metres, or replay a synthetic wall."""

import argparse
import json
import math
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import pose_stream

KEY = "homebot/openvins/depth/v1"


def encode(stream_id, seq, device_s, intrinsics, transform, z, generation=None):
    height, width = z.shape
    header = dict(
        version=1,
        stream_id=stream_id,
        seq=seq,
        device_s=device_s,
        width=width,
        height=height,
        intrinsics=intrinsics,
        imu_to_camera=transform.tolist(),
    )
    if generation is not None:
        header["generation"] = generation
    return (
        json.dumps(header, separators=(",", ":"), allow_nan=False).encode()
        + b"\n"
        + z.astype("<f4", copy=False).tobytes()
    )


class Stereo:
    def __init__(self, cameras, left_to_right):
        import cv2

        (k1, d1, imu_left), (k2, d2, _) = cameras
        size = (640, 400)
        r, t = left_to_right[:, :3], left_to_right[:, 3]
        if not (
            np.isfinite(t).all()
            and t[0] < 0
            and np.linalg.det(r) > 0
            and np.allclose(r.T @ r, np.eye(3), atol=1e-4)
        ):
            raise ValueError("Expected calibrated left-to-right stereo transform")
        a, b, p, q, *_ = cv2.stereoRectify(
            k1,
            d1,
            k2,
            d2,
            size,
            r,
            t.reshape(3, 1),
            flags=cv2.CALIB_ZERO_DISPARITY,
            alpha=0,
        )
        self.scale = -q[0, 3]
        if not (np.isfinite([p, q]).all() and self.scale > 0 and p[0, 0] > 0):
            raise ValueError("Expected horizontal rectified stereo")
        self.intrinsics = [p[0, 0], p[1, 1], p[0, 2], p[1, 2]]
        self.transform = a @ imu_left
        self.maps = [
            cv2.initUndistortRectifyMap(k, d, rotation, projection, size, cv2.CV_32FC1)
            for k, d, rotation, projection in [(k1, d1, a, p), (k2, d2, b, q)]
        ]
        self.rows, self.cols = np.indices((size[1], size[0]), dtype=np.float32)
        self.matcher = cv2.StereoSGBM_create(
            numDisparities=96,
            blockSize=5,
            P1=200,
            P2=800,
            uniquenessRatio=15,
            speckleWindowSize=80,
            speckleRange=1,
            mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY,
            disp12MaxDiff=1,
        )

    def compute(self, left, right):
        import cv2

        images = [
            cv2.remap(image, *maps, cv2.INTER_LINEAR)
            for image, maps in zip((left, right), self.maps)
        ]
        disparity = self.matcher.compute(*images).astype(np.float32) / 16
        # Compare local texture after warping the right view into the left.
        # A smoothed disparity alone can span an occlusion or blank wall.
        aligned = cv2.remap(
            images[1],
            self.cols - disparity,
            self.rows,
            cv2.INTER_LINEAR,
        )
        a, b = images[0].astype(np.float32), aligned.astype(np.float32)

        def mean(image):
            return cv2.blur(image, (7, 7))

        ma, mb = mean(a), mean(b)
        va, vb = mean(a * a) - ma * ma, mean(b * b) - mb * mb
        covariance = mean(a * b) - ma * mb
        # Require at least three gray levels of local standard deviation
        # and normalized correlation above 0.65 despite exposure differences.
        confident = (
            (disparity >= 2)
            & (va >= 9)
            & (vb >= 9)
            & (covariance > 0.65 * np.sqrt(np.maximum(va * vb, 0)))
        )
        # Reject narrow outliers without filling holes or smoothing the depth.
        median = cv2.medianBlur(np.where(confident, disparity, 0), 5)
        valid = confident & (np.abs(disparity - median) <= 1)
        return np.divide(
            self.scale,
            disparity,
            out=np.full_like(disparity, np.nan),
            where=valid,
        )


class Worker:
    """Drop new frames while the previous one is being processed or sent."""

    def __init__(self, publisher, stream_id, executor, generation=None):
        self.publisher = publisher
        self.generation = generation
        self.stream_id = stream_id
        self.executor = executor
        self.pending = None
        self.dataset = None
        self.seq = 0
        self.last = -math.inf

    def configure(self, cameras, left_to_right):
        self.stereo = Stereo(cameras, left_to_right)

    def offer(self, stamp, images):
        if self.pending is not None:
            if not self.pending.done():
                if self.dataset:
                    self.dataset.event("depth", stamp, "busy")
                return
            self.pending.result()
        if stamp - self.last < 0.3:
            if self.dataset:
                self.dataset.event("depth", stamp, "throttled")
            return
        self.pending = self.executor.submit(self.send, self.seq, stamp, images)
        self.seq += 1
        self.last = stamp

    def send(self, seq, stamp, images):
        z = self.stereo.compute(*images)
        self.publisher.put(
            encode(
                self.stream_id,
                seq,
                stamp,
                self.stereo.intrinsics,
                self.stereo.transform,
                z,
                self.generation,
            )
        )
        if self.dataset:
            self.dataset.event("depth", stamp, "published", seq)


def capture_with_depth(capture, stream_id, connect, *args, generation):
    import zenoh

    with (
        zenoh.open(pose_stream.config(connect)) as session,
        session.declare_publisher(KEY) as publisher,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        worker = Worker(publisher, stream_id, executor, generation)
        capture(*args, depth=worker)
        if worker.pending is not None:
            worker.pending.result()


def fixture(stream_id, seq, device_s, generation=None):
    x = min(seq, 50) * 0.02
    pose = pose_stream.pose(
        [device_s, x, 0, 0.5, 0, 0, 0, 1, "1"], stream_id, seq, "replay", generation
    )
    z = np.full((48, 64), 2 - x, dtype="<f4")
    z[0, 0] = np.nan
    transform = np.array([[0, -1, 0, 0], [0, 0, -1, 0], [1, 0, 0, 0]])
    return pose, encode(
        stream_id, seq, device_s, [60.0, 60.0, 31.5, 23.5], transform, z, generation
    )


if __name__ == "__main__":
    import zenoh

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="store_true", required=True)
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--connect", required=True)
    args = parser.parse_args()
    if not args.connect.startswith("tcp/127.0.0.1:") or not args.connect[14:].isdigit():
        parser.error("Use an isolated tcp/127.0.0.1:PORT listener")
    if args.count < 1 or not 0 < args.interval < math.inf:
        parser.error("Use positive count and finite positive interval")
    run = uuid.uuid4().hex
    generation = pose_stream.next_generation()
    with (
        zenoh.open(pose_stream.config(args.connect)) as session,
        session.declare_publisher(pose_stream.KEY) as poses,
        session.declare_publisher(KEY) as depths,
    ):
        time.sleep(1)
        for seq in range(args.count):
            pose, data = fixture(run, seq, 1.0 + seq * args.interval, generation)
            poses.put(json.dumps(pose, allow_nan=False))
            depths.put(data)
            time.sleep(args.interval)
