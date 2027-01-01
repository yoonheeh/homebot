"""Plot the local OpenVINS IMU pose on a desktop."""

import argparse
import csv
import json
import re
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, isfinite, radians, sin
from threading import Lock
from time import monotonic, sleep

HEADER = "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized".split(",")
TIMEOUT = 0.5


@dataclass(frozen=True)
class Pose:
    t: float
    x: float
    y: float
    z: float
    heading: float | None
    initialized: bool
    quaternion: tuple = (0, 0, 0, 1)
    chassis_forward: tuple | None = None

    @property
    def axes(self):
        if self.chassis_forward is not None:
            return (self.chassis_forward,)
        return _imu_axes(*self.quaternion)


def _imu_axes(x, y, z, w):
    # Rows of the JPL global-to-IMU matrix express each IMU axis in
    # openvins_local. Equivalently these are columns of its inverse.
    return (
        (1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)),
        (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x)),
        (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)),
    )


def pose(t, x, y, z, qx, qy, qz, qw, initialized, mount=None):
    if (
        not all(map(isfinite, (t, x, y, z, qx, qy, qz, qw)))
        or abs(hypot(qx, qy, qz, qw) - 1) > 1e-5
    ):
        raise ValueError("Expected finite pose and unit quaternion")
    q = (qx, qy, qz, qw)
    axes = _imu_axes(*q)
    forward = None
    if mount:

        def rotate(vector):
            return tuple(sum(c * v for c, v in zip(vector, row)) for row in zip(*axes))

        tx, ty, tz = rotate(mount[:3])
        x, y, z = x + tx, y + ty, z + tz
        forward = rotate(mount[3:])
    dx, dy, _ = forward or axes[0]
    heading = degrees(atan2(dy, dx)) if hypot(dx, dy) > 1e-6 else None
    return Pose(t, x, y, z, heading, initialized, q, forward)


def camera_forward(profile):
    """Keep the IMU origin and use CAM_B optical +Z as robot forward."""
    import numpy as np

    matrices = np.asarray(
        profile.get("T_cam_imu") if isinstance(profile, dict) else None, dtype=object
    )
    if matrices.shape != (2, 3, 4) or not all(map(_number, matrices.flat)):
        raise ValueError("Expected two finite 3x4 T_cam_imu matrices (CAM_B, CAM_C)")
    rotations = matrices[:, :, :3].astype(float)
    for r in rotations:
        if (
            np.max(np.abs(r)) > 1.001
            or not np.allclose(r.T @ r, np.eye(3), atol=1e-4)
            or np.linalg.det(r) < 0
        ):
            raise ValueError("Invalid rotation in T_cam_imu")
    forward = rotations[0, 2]
    return [0, 0, 0, *(forward / np.linalg.norm(forward)).tolist()]


def replay(file):
    rows = csv.reader(file)
    if next(rows, None) != HEADER:
        raise ValueError("Expected OpenVINS poses.csv header")
    due = 0.0
    previous = None
    for row in rows:
        if len(row) != 9 or row[-1] not in ("0", "1"):
            raise ValueError(f"Invalid pose at line {rows.line_num}")
        p = pose(*map(float, row[:-1]), row[-1] == "1")
        if previous is not None:
            due += max(0, p.t - previous)
        yield due, p
        previous = p.t
    if previous is None:
        raise ValueError("No poses in CSV")


class Trail:
    def __init__(self):
        self.points = deque(maxlen=3000)
        self.last = None
        self.restarts = 0

    def stale(self, now):
        return self.last is None or now - self.last >= TIMEOUT

    def add(self, now, p, restart=False, gap=False):
        old = self.last
        if old is not None:
            prev = self.current
            if restart or p.t < prev.t or (prev.initialized and not p.initialized):
                self.points.clear()
                self.restarts += 1
            elif p.t == prev.t:
                return
            elif gap or self.stale(now) or p.t - prev.t >= TIMEOUT:
                self.points.append(None)
        self.points.append(p)
        self.last = now
        self.current = p


def draw(ax, trail, now, mode, grid=None, frame="IMU", calibrated=False):
    ax.clear()
    ax.set(xlabel="Local X (m)", ylabel="Local Y (m)", aspect="equal")
    ax.grid(color="#dae2e8", alpha=0.25 if grid else 1)
    if grid:
        from matplotlib.colors import ListedColormap
        from matplotlib.patches import Patch

        colors = ["#abb9cc", "#faf8ef", "#533548"]
        ax.imshow(
            grid.cells,
            origin="lower",
            extent=grid.extent,
            interpolation="nearest",
            cmap=ListedColormap(colors),
            vmin=0,
            vmax=2,
        )
        age = now - grid.received
        state = "STALE" if age >= TIMEOUT else "Fresh"
        mode += f"   |   Grid {state} {age:.2f} s"
        ax.legend(
            handles=[
                Patch(color=c, label=l)
                for c, l in zip(colors, ["Unknown", "Free", "Occupied"])
            ],
            loc="upper center",
            bbox_to_anchor=(0.5, -0.15),
            ncol=3,
        )

    if trail.last is None:
        ax.set_title(f"{mode}   |   Waiting for {frame} poses")
        return
    p = trail.current
    stale = trail.stale(now)
    status = "STALE" if stale else "Fresh"
    visual = (
        "Visual initialization reported"
        if p.initialized
        else "No full visual update yet"
    )
    ax.set_title(
        f"{mode}   |   {status}   {now - trail.last:.2f} s since pose   |   Resets {trail.restarts}\n{visual}  ·  Tracking quality unknown",
        color="#af390d" if stale else "#203249",
        fontsize=11,
    )
    for initialized, color in [(False, "#88939c"), (True, "#107a79")]:
        coords = [
            (v.x, v.y) if v and v.initialized == initialized else (float("nan"),) * 2
            for v in trail.points
        ]
        ax.plot(*zip(*coords), color=color, linewidth=2, marker=".", markersize=2)
    # Keep a minimum metre-wide field so stationary noise stays small.
    xs, ys = zip(*[(v.x, v.y) for v in trail.points if v])
    if grid and grid.bounds:
        xs += grid.bounds[:2]
        ys += grid.bounds[2:]
    radius = max(0.5, 0.65 * (max(xs) - min(xs)), 0.65 * (max(ys) - min(ys)))
    for values, set_bounds in [(xs, ax.set_xlim), (ys, ax.set_ylim)]:
        center = (min(values) + max(values)) / 2
        set_bounds(center - radius, center + radius)
    ink = "#af390d" if stale else "#203249"
    ax.plot(p.x, p.y, "o", color=ink)
    angle = "undefined"
    if p.heading is not None:
        angle = f"{p.heading:.1f}°"
        a = radians(p.heading)
        ax.annotate(
            "",
            xy=(p.x + 0.18 * radius * cos(a), p.y + 0.18 * radius * sin(a)),
            xytext=(p.x, p.y),
            arrowprops=dict(arrowstyle="-|>", color=ink, lw=2, mutation_scale=16),
        )
    direction = "Robot +X (CAM_B +Z)" if calibrated else f"{frame} +X"
    ax.set_xlabel(
        f"Local X (m)    |    {direction} heading {angle}\nDevice {p.t:.3f} s    ·    {frame} XYZ ({p.x:.3f}, {p.y:.3f}, {p.z:.3f}) m"
    )


KEY = "homebot/openvins/pose/v1"


GRID_KEY = "homebot/openvins/grid/v1"
MAX_CELLS = 4096**2
HEADER_LIMIT = 4096


@dataclass(frozen=True)
class Grid:
    stream: str
    seq: int
    t: float
    received: float
    extent: tuple
    cells: object
    bounds: tuple | None
    generation: int | None = None


def _number(v):
    return type(v) in (float, int) and isfinite(v)


def _coordinate(v):
    # Leave room for centering, padding and Matplotlib transforms.
    return _number(v) and abs(v) <= 1e9


def _valid_generation(m):
    return "generation" not in m or (
        type(m["generation"]) is int and 1 <= m["generation"] < 2**63
    )


def _envelope(m):
    return (
        type(m["version"]) is int
        and m["version"] == 1
        and re.fullmatch("[0-9a-f]{32}", m["stream_id"])
        and type(m["seq"]) is int
        and 0 <= m["seq"] < 2**64
        and _valid_generation(m)
        and _number(m["device_s"])
    )


def _grid(now, payload):
    import numpy as np

    split = payload.index(b"\n", 0, HEADER_LIMIT + 1)
    m = json.loads(payload[:split].decode("utf8"))
    w, h, r = m["width"], m["height"], m["resolution_m"]
    if not (
        _envelope(m)
        and type(w) is type(h) is int
        and w > 0
        and h > 0
        and w * h <= MAX_CELLS
        and len(payload) == split + 1 + w * h
        and _number(r)
        and r >= 1e-9
        and isinstance(m["origin_xy_m"], list)
    ):
        raise ValueError
    x, y = m["origin_xy_m"]
    extent = (x, x + w * r, y, y + h * r)
    if not all(map(_coordinate, extent)) or extent[1] <= x or extent[3] <= y:
        raise ValueError
    cells = np.frombuffer(payload, dtype=np.uint8, offset=split + 1).reshape(h, w)
    if cells.max() > 2:
        raise ValueError
    # Keep the full image registered in metres. Zoom past large empty borders.
    bounds = extent
    if max(w, h) * r > 5:
        cols = np.flatnonzero(cells.any(axis=0))
        rows = np.flatnonzero(cells.any(axis=1))
        bounds = None
        if cols.size:
            bounds = (
                x + r * int(cols[0]),
                x + r * (int(cols[-1]) + 1),
                y + r * int(rows[0]),
                y + r * (int(rows[-1]) + 1),
            )
    return Grid(
        m["stream_id"],
        m["seq"],
        m["device_s"],
        now,
        extent,
        cells,
        bounds,
        m.get("generation"),
    )


class Subscriber:
    def __init__(self, trail, mount=None, mapping=False, confirm_run=None):
        self.mapping = mapping
        self.confirm_run = confirm_run
        self.trail = trail
        self.stream = None
        self.generation = None
        self.zero_velocity_update = None
        self.retired = set()
        self.mount = mount
        self.grid = None
        self.exposures = deque(maxlen=512)
        self.pending = deque(maxlen=3)
        self.source = "waiting"

    def accepts_run(self, stream, generation):
        if stream == self.stream:
            return generation == self.generation
        return stream not in self.retired and (
            self.generation is None
            or (generation is not None and generation > self.generation)
        )

    def receive_grid(self, now, payload):
        try:
            g = _grid(now, payload)
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            return
        if not self.accepts_run(g.stream, g.generation):
            return
        self.pending.append(g)
        self._match()

    def _match(self):
        for g in tuple(self.pending):
            if not self.accepts_run(g.stream, g.generation):
                self.pending.remove(g)
            elif g.stream == self.stream and g.t <= self.trail.current.t:
                self.pending.remove(g)
                if g.t in self.exposures and (
                    self.grid is None or (g.seq > self.grid.seq and g.t > self.grid.t)
                ):
                    self.grid = g

    def receive(self, now, payload):
        try:
            m = json.loads(payload)
            stream, seq = m["stream_id"], m["seq"]
            xyz, q = m["position_m"], m["q_global_to_imu_jpl_xyzw"]
            if (
                m["version"] != 1
                or not re.fullmatch("[0-9a-f]{32}", stream)
                or type(seq) is not int
                or seq < 0
                or not _valid_generation(m)
                or (
                    "zero_velocity_update" in m
                    and type(m["zero_velocity_update"]) is not bool
                )
                or (self.mapping and not _envelope(m))
                or m["frame"] != "openvins_local"
                or m["child_frame"] != "imu"
                or m["source"] not in ("live", "replay")
                or not isinstance(xyz, list)
                or not isinstance(q, list)
                or type(m["initialized"]) != bool
                or len(xyz) != 3
                or len(q) != 4
                or any(type(v) not in (float, int) for v in [m["device_s"], *xyz, *q])
            ):
                return
            p = pose(m["device_s"], *xyz, *q, m["initialized"], self.mount)
            if self.mapping and not all(map(_coordinate, (p.x, p.y, p.z))):
                return
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            return
        if not self.accepts_run(stream, m.get("generation")):
            return
        restart = stream != self.stream
        if (
            restart
            and self.confirm_run is not None
            and not self.confirm_run(stream, m.get("generation"))
        ):
            return
        if not restart and (seq <= self.seq or p.t <= self.trail.current.t):
            return
        if restart and self.stream is not None:
            if self.mapping and len(self.retired) >= 1024:
                return
            self.retired.add(self.stream)
        if restart or (self.trail.current.initialized and not p.initialized):
            self.grid = None
            self.exposures.clear()
        self.exposures.append(p.t)
        self.trail.add(now, p, restart, not restart and seq != self.seq + 1)
        self.stream, self.seq, self.source = stream, seq, m["source"]
        self.generation = m.get("generation")
        self.zero_velocity_update = m.get("zero_velocity_update")
        self._match()


def _subscribe(stack, session, sub, mapping, native=None):
    lock = Lock()
    poses = deque(maxlen=512 if mapping or sub.confirm_run is not None else None)
    grids = deque(maxlen=3)

    def listen(key, queue, limit):
        def capture(sample):
            if (not mapping and sub.confirm_run is None) or len(
                sample.payload
            ) <= limit:
                with lock:
                    queue.append((monotonic(), bytes(sample.payload)))

        stack.enter_context(session.declare_subscriber(key, capture))

    listen(KEY, poses, 16384)
    if mapping:
        listen(GRID_KEY, grids, MAX_CELLS + HEADER_LIMIT + 1)

    depths = deque(maxlen=2)
    if native and native.show_depth:
        from native_view import DEPTH_KEY

        listen(DEPTH_KEY, depths, 4 * MAX_CELLS + HEADER_LIMIT + 1)

    def drain():
        with lock:
            batch = list(poses)
            maps = list(grids)
            poses.clear()
            grids.clear()
            images = list(depths)
            depths.clear()
        for item in batch:
            sub.receive(*item)
        for item in maps:
            sub.receive_grid(*item)
        for item in images:
            native.receive_depth(*item)

    return drain


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=argparse.FileType("r"))
    source.add_argument("--zenoh", action="store_true")
    parser.add_argument("--connect", help="Zenoh endpoint, e.g. tcp/localhost:7447")
    parser.add_argument(
        "--confirm-run",
        action="store_true",
        help="confirm each live run with its publisher",
    )
    parser.add_argument(
        "--map",
        action="store_true",
        help="show matching occupancy snapshots with --zenoh",
    )
    geometry = parser.add_mutually_exclusive_group()
    geometry.add_argument(
        "--calibration",
        metavar="PATH",
        help="OAK calibration JSON for CAM_B forward at the IMU origin",
    )
    geometry.add_argument(
        "--mount",
        type=float,
        nargs=6,
        metavar=("X", "Y", "Z", "FX", "FY", "FZ"),
        help="measured chassis origin (m) and unit forward vector in IMU axes",
    )
    parser.add_argument(
        "--rerun", action="store_true", help="open the native Rerun map viewer"
    )
    parser.add_argument(
        "--depth", action="store_true", help="add matched metric depth to Rerun"
    )
    parser.add_argument(
        "--save-rrd",
        metavar="PATH",
        help="record Rerun data without opening the viewer",
    )
    parser.add_argument(
        "--trail", action="store_true", help="include pose history in Rerun"
    )
    args = parser.parse_args()
    if args.confirm_run and not args.zenoh:
        parser.error("--confirm-run requires --zenoh")
    if args.trail and not args.rerun:
        parser.error("--trail requires --rerun")
    if args.rerun and not args.map:
        parser.error("--rerun requires --zenoh --map")
    if (args.depth or args.save_rrd is not None) and not args.rerun:
        parser.error("--depth and --save-rrd require --rerun")
    if args.save_rrd == "":
        parser.error("--save-rrd requires a file path")
    if args.map and not args.zenoh:
        parser.error("--map requires --zenoh")
    if args.mount and (
        not args.map
        or not all(map(_coordinate, args.mount))
        or abs(hypot(*args.mount[3:]) - 1) > 1e-5
    ):
        parser.error(
            "--mount requires --map, finite translation and unit forward vector"
        )
    frame = "Chassis" if args.mount else "IMU"
    calibrated = args.calibration is not None
    if calibrated:
        if not args.map:
            parser.error("--calibration requires --zenoh --map")
        try:
            with open(args.calibration, encoding="utf8") as file:
                args.mount = camera_forward(json.load(file))
        except (OSError, ValueError, OverflowError, RecursionError) as error:
            parser.error(f"Invalid --calibration: {error}")
    trail = Trail()
    if not args.rerun:
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(8, 7), layout="constrained")
        fig.suptitle(f"OpenVINS   /   {frame} trajectory", fontweight="bold")
    with ExitStack() as stack:
        if args.csv:
            rows = replay(stack.enter_context(args.csv))
            pending = next(rows)
            start = monotonic()
        else:
            import zenoh

            config = zenoh.Config()
            if args.connect:
                config.insert_json5("connect/endpoints", json.dumps([args.connect]))
                if args.map:
                    config.insert_json5("mode", '"client"')
                    config.insert_json5("scouting/multicast/enabled", "false")
            session = stack.enter_context(zenoh.open(config))
            confirm = None
            if args.confirm_run:
                import sys
                from pathlib import Path

                sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
                from infrastructure.zenoh.openvins_run import CurrentRun

                confirm = CurrentRun(session)
            sub = Subscriber(trail, args.mount, args.map, confirm)
            native = None
            if args.rerun:
                from native_view import NativeView

                native = NativeView(
                    frame, args.depth, args.save_rrd, args.trail, calibrated
                )
                stack.callback(native.close)
            drain = _subscribe(stack, session, sub, args.map, native)
            if native:
                try:
                    while True:
                        drain()
                        native.update(sub, monotonic())
                        sleep(0.08)
                except KeyboardInterrupt:
                    return
        while plt.fignum_exists(fig.number):
            if args.csv:
                now = monotonic() - start
                while pending and pending[0] <= now:
                    trail.add(*pending)
                    pending = next(rows, None)
                mode = "CSV replay" if pending else "CSV ended"
            else:
                drain()
                now = monotonic()
                mode = f"Zenoh {sub.source}"
            if args.map and sub.grid is None:
                mode += "   |   Waiting for matching grid"
            draw(
                ax, trail, now, mode, sub.grid if args.map else None, frame, calibrated
            )
            plt.pause(0.08)


if __name__ == "__main__":
    main()
