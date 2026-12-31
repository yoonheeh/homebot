"""Plot the local OpenVINS IMU pose on a desktop."""

import argparse
import csv
import json
import re
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, isfinite, radians, sin
from queue import SimpleQueue
from time import monotonic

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


def pose(t, x, y, z, qx, qy, qz, qw, initialized):
    if (
        not all(map(isfinite, (t, x, y, z, qx, qy, qz, qw)))
        or abs(hypot(qx, qy, qz, qw) - 1) > 1e-5
    ):
        raise ValueError("Expected finite pose and unit quaternion")
    # First row of the JPL global-to-IMU matrix gives IMU +X in global axes.
    dx, dy = 1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy + qw * qz)
    heading = degrees(atan2(dy, dx)) if hypot(dx, dy) > 1e-6 else None
    return Pose(t, x, y, z, heading, initialized)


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


def draw(ax, trail, now, mode):
    ax.clear()
    ax.set(xlabel="Local X (m)", ylabel="Local Y (m)", aspect="equal")
    ax.grid(color="#dae2e8")
    if trail.last is None:
        ax.set_title(f"{mode}   |   Waiting for IMU poses")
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
    ax.set_xlabel(
        f"Local X (m)    |    IMU +X heading {angle}\nDevice {p.t:.3f} s    ·    IMU XYZ ({p.x:.3f}, {p.y:.3f}, {p.z:.3f}) m"
    )


KEY = "homebot/openvins/pose/v1"


class Subscriber:
    def __init__(self, trail):
        self.trail = trail
        self.stream = None
        self.retired = set()
        self.source = "waiting"

    def receive(self, now, payload):
        try:
            m = json.loads(payload)
            stream, seq = m["stream_id"], m["seq"]
            xyz, q = m["position_m"], m["q_global_to_imu_jpl_xyzw"]
            if (
                m["version"] != 1
                or m["frame"] != "openvins_local"
                or m["child_frame"] != "imu"
                or m["source"] not in ("live", "replay")
                or not re.fullmatch("[0-9a-f]{32}", stream)
                or type(seq) != int
                or seq < 0
                or type(m["initialized"]) != bool
                or len(xyz) != 3
                or len(q) != 4
                or any(type(v) not in (float, int) for v in [m["device_s"], *xyz, *q])
            ):
                return
            p = pose(m["device_s"], *xyz, *q, m["initialized"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        if stream in self.retired:
            return
        restart = stream != self.stream
        if not restart and (seq <= self.seq or p.t <= self.trail.current.t):
            return
        if restart and self.stream is not None:
            self.retired.add(self.stream)
        self.trail.add(now, p, restart, not restart and seq != self.seq + 1)
        self.stream, self.seq, self.source = stream, seq, m["source"]


def main():
    import matplotlib.pyplot as plt

    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=argparse.FileType("r"))
    source.add_argument("--zenoh", action="store_true")
    parser.add_argument("--connect", help="Zenoh endpoint, e.g. tcp/localhost:7447")
    args = parser.parse_args()
    trail = Trail()
    fig, ax = plt.subplots(figsize=(8, 7), layout="constrained")
    fig.suptitle("OpenVINS   /   IMU trajectory", fontweight="bold")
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
            session = stack.enter_context(zenoh.open(config))
            inbox = SimpleQueue()
            sub = Subscriber(trail)
            stack.enter_context(
                session.declare_subscriber(
                    KEY, lambda sample: inbox.put((monotonic(), bytes(sample.payload)))
                )
            )
        while plt.fignum_exists(fig.number):
            if args.csv:
                now = monotonic() - start
                while pending and pending[0] <= now:
                    trail.add(*pending)
                    pending = next(rows, None)
                mode = "CSV replay" if pending else "CSV ended"
            else:
                while not inbox.empty():
                    sub.receive(*inbox.get())
                now = monotonic()
                mode = f"Zenoh {sub.source}"
            draw(ax, trail, now, mode)
            plt.pause(0.08)


if __name__ == "__main__":
    main()
