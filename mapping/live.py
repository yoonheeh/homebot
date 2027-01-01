"""Publish a fixed 20 m square local grid centered near the first camera.

Run python -m mapping.live --floor-m 0 with numpy and eclipse-zenoh 1.10.2.
Depth is little-endian float32 optical Z in meters. Each grid starts with
one JSON line, then uint8 rows from low to high Y (unknown 0, free 1, hit 2).
Dense images need three samples at least 10 cm above the floor spanning
8 cm vertically in a cell, twice in a row. Thin or low objects can be missed.
Single-row scans report endpoints immediately. Two clear views remove a hit.
For one publisher, send the same persistent generation (1..2^63-1) on
pose and depth. Once a usable pair commits, older runs cannot replace it.
Use --confirm-run to check the publisher before the first grid and each
switch. Without confirmation a delayed pair may win at startup. Legacy
pairs without generation require confirmation to be disabled.
Mapper restart clears cells and keeps the depth sequence in grid headers.
Only pair samples received within one second. Restart the mapper after
256 publisher restarts. Initialization alone does not establish tracking.
"""

import argparse
import json
import logging
import math
import queue
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np
import zenoh

from mapping.grid import ray, replay

logger = logging.getLogger(__name__)
POSE = "homebot/openvins/pose/v1"
DEPTH = "homebot/openvins/depth/v1"
GRID = "homebot/openvins/grid/v1"
HEADER = 8192
LIMIT = {POSE: HEADER, DEPTH: HEADER + 1 + 640 * 400 * 4}


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def vector(values, n):
    if not isinstance(values, list) or len(values) != n or not all(map(number, values)):
        raise ValueError("invalid vector")
    return np.array(values, float)


def pose(h):
    if (
        h["frame"] != "openvins_local"
        or h["child_frame"] != "imu"
        or h["initialized"] is not True
    ):
        raise ValueError("wrong frames or uninitialized pose")
    p = vector(h["position_m"], 3)
    q = vector(h["q_global_to_imu_jpl_xyzw"], 4)
    norm = math.hypot(*q)
    if abs(norm - 1) > 1e-5 or max(abs(p)) > 1e6:
        raise ValueError("invalid pose")
    x, y, z, w = q / norm
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return p, np.eye(3) + 2 * (w * cross + cross @ cross)


def depth(h, body):
    width, height = h["width"], h["height"]
    if (
        type(width) != int
        or type(height) != int
        or not 0 < width <= 640
        or not 0 < height <= 400
        or len(body) != width * height * 4
        or h.get("units", "m") != "m"
        or h.get("encoding", "z") != "z"
    ):
        raise ValueError("invalid metric depth dimensions, units or body")
    k = vector(h["intrinsics"], 4)
    rows = h["imu_to_camera"]
    if not isinstance(rows, list) or len(rows) != 3:
        raise ValueError("missing transform")
    transform = np.array([vector(row, 4) for row in rows])
    r = transform[:, :3]
    if (
        not np.allclose(r.T @ r, np.eye(3), atol=1e-4)
        or np.linalg.det(r) <= 0
        or max(abs(transform[:, 3])) > 10
        or min(k[:2]) <= 0
        or max(abs(k)) > 1e6
    ):
        raise ValueError("invalid calibration")
    # Bound ray lengths even with extreme intrinsics.
    if any(
        max(abs(c), abs(n - 1 - c)) / f > 4
        for n, c, f in zip((width, height), k[2:], k[:2])
    ):
        raise ValueError("unsupported field of view")
    image = np.frombuffer(body, "<f4").reshape(height, width)
    step = math.ceil(math.sqrt(image.size / 2048))
    while math.ceil(width / step) * math.ceil(height / step) > 2048:
        step += 1
    sampled = image[::step, ::step]
    if not np.any((sampled > 0) & (sampled <= 5)):
        raise ValueError("no usable depth samples")
    return {
        "seq": h["seq"],
        "device_s": np.array([h["device_s"]]),
        "depth_m": sampled[None],
        "intrinsics": k / step,
        "imu_to_camera": transform,
    }


def parse(key, raw):
    if len(raw) > LIMIT[key]:
        raise ValueError("oversize sample")
    header, sep, body = raw.partition(b"\n") if key == DEPTH else (raw, None, None)
    if len(header) > HEADER or (key == DEPTH and not sep):
        raise ValueError("invalid header")
    h = json.loads(header.decode())
    if (
        not isinstance(h, dict)
        or type(h["version"]) != int
        or h["version"] != 1
        or not re.fullmatch("[0-9a-f]{32}", h["stream_id"])
    ):
        raise ValueError("invalid version or stream")
    seq, t = h["seq"], h["device_s"]
    if type(seq) != int or not 0 <= seq < 2**64 or not number(t) or not 0 <= t <= 2**53:
        raise ValueError("invalid sequence or timestamp")
    generation = h.get("generation")
    if "generation" in h and (
        type(generation) is not int or not 1 <= generation < 2**63
    ):
        raise ValueError("invalid publisher generation")
    value = pose(h) if key == POSE else depth(h, body)
    return h["stream_id"], seq, t, value, generation


def dense_observations(image, intrinsics, center, rotation, resolution, floor):
    """Count each cell once per exposure, regardless of the number of rays."""
    v, u = np.nonzero((image > 0) & (image <= 5))
    z = image[v, u]
    fx, fy, cx, cy = intrinsics
    camera = np.column_stack(((u - cx) * z / fx, (v - cy) * z / fy, z))
    world = camera @ rotation.T + center
    heights = world[:, 2] - floor
    # Floor returns can clear space but cannot create an obstacle. Ignore
    # returns well below the floor instead of tracing rays to spurious depths.
    valid = (heights >= -0.10) & (heights <= 1)
    heights = heights[valid]
    xy = np.floor(np.round(world[valid, :2] / resolution, 12)).astype(int)
    cells, indices = np.unique(xy, axis=0, return_inverse=True)
    indices = indices.ravel()
    low = np.full(len(cells), np.inf)
    high = np.full(len(cells), -np.inf)
    above = heights >= 0.10
    np.minimum.at(low, indices[above], heights[above])
    np.maximum.at(high, indices[above], heights[above])
    supported = (high - low >= 0.08) & (
        np.bincount(indices[above], minlength=len(cells)) >= 3
    )
    ground = np.bincount(indices[~above], minlength=len(cells)) > 0
    start = tuple(np.floor(np.round(center[:2] / resolution, 12)).astype(int).tolist())
    hits = set(map(tuple, cells[supported].tolist()))
    free = set(map(tuple, cells[ground].tolist()))
    for end in hits | free:
        free.update(ray(start, end))
    return hits, free - hits


@dataclass
class Candidate:
    stream: str
    generation: int | None
    started: float
    last: dict = field(default_factory=dict)


class Mapper:
    def __init__(self, floor, resolution=0.1, confirm_run=None):
        if not number(floor) or resolution not in (0.1, 0.25):
            raise ValueError("expected finite floor and supported resolution")
        self.confirm_run = confirm_run
        self.floor = floor
        self.resolution = resolution
        side = round(20 / resolution)
        self.cells = np.zeros((side, side), np.uint8)
        self.previous = np.zeros_like(self.cells)
        self.previous_seq = None
        self.previous_time = None
        self.next_height_warning = -math.inf
        self.height_warning_active = False
        self.stream = None
        self.generation = None
        self.retired = set()
        self.pending = {}
        self.last = {}
        self.candidate = None

    def receive(self, key, raw, now):
        try:
            stream, seq, t, value, generation = parse(key, raw)
        except (
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
            RecursionError,
        ) as error:
            logger.warning("discarding invalid %s: %s", key, error)
            return None
        if self.confirm_run is not None and generation is None:
            return None
        if stream in self.retired:
            return None
        current = stream == self.stream
        if current:
            if generation != self.generation:
                return None
        elif self.generation is not None and (
            generation is None or generation <= self.generation
        ):
            return None

        # Do not let one half of a future run advance the accepted generation.
        # Keep current ordered traffic usable while the candidate is incomplete.
        candidate = self.candidate
        if candidate and now - candidate.started > 1:
            self.drop_pending(candidate.stream)
            self.candidate = candidate = None
        if current:
            if candidate and self.generation is None:
                return None
            last = self.last
        else:
            if candidate and stream != candidate.stream:
                if generation is None or (
                    candidate.generation is not None
                    and generation <= candidate.generation
                ):
                    return None
                self.drop_pending(candidate.stream)
                candidate = None
            if not candidate:
                if len(self.retired) >= 256:
                    logger.error("restart mapper: session limit reached")
                    return None
                if self.generation is None:
                    self.pending.clear()
                self.candidate = candidate = Candidate(stream, generation, now)
            if generation != candidate.generation:
                return None
            last = candidate.last
        if key in last:
            previous, stamp = last[key]
            if seq <= previous or t <= stamp:
                logger.warning("stale %s", key)
                return None
            if seq != previous + 1:
                logger.warning("%s gap of %d", key, seq - previous - 1)
        last[key] = (seq, t)
        for run, stamp in list(self.pending):
            if run != stream:
                continue
            topic, arrival, _ = self.pending[run, stamp]
            if now - arrival > 1 or (topic != key and stamp < t):
                logger.debug("expired or unmatched %s at %s", topic, stamp)
                del self.pending[run, stamp]
        match = self.pending.pop((stream, t), None)
        if match is None:
            if len(self.pending) >= 16:
                logger.warning("dropping oldest unmatched sample")
                del self.pending[next(iter(self.pending))]
            self.pending[stream, t] = (key, now, value)
            return None
        imu, data = (value, match[2]) if key == POSE else (match[2], value)
        return self.integrate(t, imu, data, now, None if current else candidate)

    def drop_pending(self, stream):
        for key in list(self.pending):
            if key[0] == stream:
                del self.pending[key]

    def integrate(self, t, imu, data, now, candidate):
        transform = data["imu_to_camera"]
        rotation = imu[1] @ transform[:, :3].T
        center = imu[0] - rotation @ transform[:, 3]
        image = data["depth_m"][0]
        scan = image.shape[0] == 1
        low, high = self.floor + 0.05, self.floor + 1
        # A rejected candidate cannot pause the active run or erase its
        # observations. Before startup, report why no grid is available.
        foreign = candidate is not None and self.stream is not None
        if not low <= center[2] <= high:
            if not foreign and now >= self.next_height_warning:
                logger.warning(
                    "Grid updates paused: camera Z %.3f m outside [%.3f, %.3f] m "
                    "(floor %.3f m). Check pose and floor height.",
                    center[2],
                    low,
                    high,
                    self.floor,
                )
                self.next_height_warning = now + 5
                self.height_warning_active = True
            hits, free = set(), set()
        elif scan:
            # A one-row range scan cannot supply vertical support.
            hits, free, _ = replay(data, {t: imu}, self.resolution, self.floor)
        else:
            hits, free = dense_observations(
                image, data["intrinsics"], center, rotation, self.resolution, self.floor
            )
        if not hits and not free:
            if not foreign:
                self.previous.fill(0)
            if candidate and not any(
                run == candidate.stream for run, _ in self.pending
            ):
                self.candidate = None
            return None
        # This runs on the mapper worker, outside Zenoh subscriber callbacks.
        # A refused run must not affect the active map or its pending pair.
        if candidate and self.confirm_run is not None:
            try:
                confirmed = self.confirm_run(candidate.stream, candidate.generation)
            except OSError:
                confirmed = False
            if confirmed is not True:
                self.drop_pending(candidate.stream)
                self.candidate = None
                return None
        if self.height_warning_active:
            logger.warning(
                "Grid updates resumed: camera Z %.3f m within [%.3f, %.3f] m (floor %.3f m).",
                center[2],
                low,
                high,
                self.floor,
            )
            self.height_warning_active = False
        side = len(self.cells)
        if candidate:
            if self.stream:
                self.retired.add(self.stream)
                self.drop_pending(self.stream)
            self.stream = candidate.stream
            self.generation = candidate.generation
            self.last = candidate.last
            self.candidate = None
            self.cells.fill(0)
            self.previous.fill(0)
            self.origin = np.floor(center[:2] / self.resolution).astype(int) - side // 2

        # One clear view marks unknown space free. Require two consecutive
        # observations to remove an obstacle or confirm a dense depth hit.
        observed = np.zeros_like(self.cells)
        for label, points in ((1, free), (2, hits)):
            if points:
                xy = np.array(list(points)) - self.origin
                x, y = xy[((xy >= 0) & (xy < side)).all(axis=1)].T
                observed[y, x] = label
        # A rejected, dropped or expired depth frame breaks both streaks.
        # Pose sequence numbers advance independently at a higher rate.
        if self.previous_seq is not None and (
            data["seq"] != self.previous_seq + 1 or now - self.previous_time > 1
        ):
            self.previous.fill(0)
        self.previous_seq = data["seq"]
        self.previous_time = now
        repeated = observed == self.previous
        self.cells[(observed == 1) & ((self.cells == 0) | repeated)] = 1
        self.cells[(observed == 2) & (scan | repeated)] = 2
        self.previous = observed
        h = {
            "version": 1,
            "stream_id": self.stream,
            "seq": data["seq"],
            "device_s": t,
            "width": side,
            "height": side,
            "resolution_m": self.resolution,
            "origin_xy_m": (self.origin * self.resolution).tolist(),
        }
        if self.generation is not None:
            h["generation"] = self.generation
        return (
            json.dumps(h, separators=(",", ":")).encode() + b"\n" + self.cells.tobytes()
        )


def config(endpoint):
    c = zenoh.Config()
    if endpoint:
        c.insert_json5("mode", '"client"')
        c.insert_json5("scouting/multicast/enabled", "false")
        c.insert_json5("connect/endpoints", json.dumps([endpoint]))
    return c


@contextmanager
def subscribe(session, mapper):
    inbox = queue.Queue(16)

    def accept(sample):
        key = str(sample.key_expr)
        if len(sample.payload) > LIMIT[key]:
            logger.warning("oversize %s", key)
            return
        try:
            inbox.put_nowait((key, bytes(sample.payload), time.monotonic()))
        except queue.Full:
            logger.warning("mapper queue full")

    def run():
        while (item := inbox.get()) is not None:
            if time.monotonic() - item[2] <= 1:
                snapshot = mapper.receive(*item)
                if snapshot:
                    session.put(GRID, snapshot)

    worker = threading.Thread(target=run)
    worker.start()
    try:
        with (
            session.declare_subscriber(POSE, accept),
            session.declare_subscriber(DEPTH, accept),
        ):
            yield
    finally:
        inbox.put(None)
        worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--floor-m", required=True, type=float)
    parser.add_argument("--resolution", type=float, choices=(0.1, 0.25), default=0.1)
    parser.add_argument("--connect")
    parser.add_argument(
        "--confirm-run",
        action="store_true",
        help="require the current publisher to confirm each new stream and generation",
    )
    args = parser.parse_args()
    if not math.isfinite(args.floor_m):
        parser.error("floor must be finite")
    with zenoh.open(config(args.connect)) as session:
        confirm_run = None
        if args.confirm_run:
            from infrastructure.zenoh.openvins_run import CurrentRun

            confirm_run = CurrentRun(session)
        with subscribe(session, Mapper(args.floor_m, args.resolution, confirm_run)):
            print("listening", flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
