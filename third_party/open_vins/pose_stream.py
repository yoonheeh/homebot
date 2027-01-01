"""Publish OpenVINS live output or replay its CSV, and monitor pose freshness."""

import argparse
import csv
import fcntl
import json
import math
import os
import queue
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

KEY = "homebot/openvins/pose/v1"
CURRENT_KEY = "homebot/openvins/current/v1"
HEADER = "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized".split(",")


def next_generation():
    """Reserve one durable number per publisher run, shared with depth."""
    state = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not state.is_absolute():
        state = Path.home() / ".local/state"
    root = state / "homebot"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    counter = root / "openvins-generation"
    # The counter's inode changes on replace, so lock a separate file.
    with (root / "openvins-generation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            value = counter.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            generation = 1
        else:
            if not value.isdecimal() or not 1 <= int(value) < 2**63 - 1:
                raise ValueError(f"Invalid or exhausted generation in {counter}")
            generation = int(value) + 1
        with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as tmp:
            tmp.write(f"{generation}\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, counter)
        directory = os.open(root, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return generation


def pose(row, stream_id, seq, source, generation=None):
    extra = {}
    if generation is not None:
        extra["generation"] = generation
    if source == "live" and len(row) == 16:
        if row[-1] not in ("0", "1"):
            raise ValueError("Invalid zero velocity update flag")
        extra["zero_velocity_update"] = row[-1] == "1"
        row = row[:-1]
    if len(row) != (15 if source == "live" else 9) or row[8] not in ("0", "1"):
        raise ValueError("Invalid pose row")
    values = list(map(float, row))
    q = values[4:8]
    if not all(map(math.isfinite, values[:8])) or abs(math.hypot(*q) - 1) > 1e-5:
        raise ValueError("Invalid position, time or quaternion")

    def variance(vector):
        return (
            vector
            if vector and all(math.isfinite(x) and x >= 0 for x in vector)
            else None
        )

    return {
        **extra,
        "version": 1,
        "stream_id": stream_id,
        "seq": seq,
        "source": source,
        "device_s": values[0],
        "frame": "openvins_local",
        "child_frame": "imu",
        "position_m": values[1:4],
        "q_global_to_imu_jpl_xyzw": q,
        "initialized": row[8] == "1",
        "tracking": "unknown",
        "position_variance_m2": variance(values[9:12]),
        "orientation_variance_rad2": variance(values[12:]),
    }


def publish(publisher, file, source, stream_id=None, generation=None):
    rows = csv.reader(file)
    if source == "replay" and next(rows, None) != HEADER:
        raise ValueError("Expected live pose CSV header")
    stream_id = stream_id or uuid.uuid4().hex
    previous = None
    for seq, row in enumerate(rows):
        message = pose(row, stream_id, seq, source, generation)
        stamp = message["device_s"]
        if previous is not None:
            if stamp <= previous:
                raise ValueError("Device time did not advance")
            if source == "replay":
                time.sleep(stamp - previous)
        publisher.put(json.dumps(message, allow_nan=False))
        previous = stamp
    if previous is None:
        raise ValueError("No poses")


def live(publisher, output, stream_id, generation):
    # Inherit oak_live.py's sensor stdin. OpenVINS logs also use stdout.
    reader, writer = os.pipe()
    with os.fdopen(reader) as file:
        try:
            process = subprocess.Popen(
                ["./live", output, "--pose-status-fd", str(writer)], pass_fds=(writer,)
            )
        finally:
            os.close(writer)
        with process:
            try:
                publish(publisher, file, "live", stream_id, generation)
            except BaseException:
                if process.poll() is None:
                    process.terminate()
                raise
        if process.returncode:
            raise SystemExit(process.returncode)


def valid_pose(message):
    def vector(value, size):
        return (
            isinstance(value, list)
            and len(value) == size
            and all(type(x) in (int, float) and math.isfinite(x) for x in value)
        )

    q = message.get("q_global_to_imu_jpl_xyzw")
    return (
        message.get("frame") == "openvins_local"
        and message.get("child_frame") == "imu"
        and message.get("source") in ("live", "replay")
        and isinstance(message.get("initialized"), bool)
        and message.get("tracking") == "unknown"
        and vector(message.get("position_m"), 3)
        and vector(q, 4)
        and abs(math.hypot(*q) - 1) <= 1e-5
    )


class Monitor:
    def __init__(self, now):
        self.last = now
        self.stream = None
        self.generation = None
        self.retired = set()
        self.stale = False

    def accept(self, message, now):
        stream = message["stream_id"]
        seq = message["seq"]
        stamp = message["device_s"]
        generation = message.get("generation")
        if (
            message["version"] != 1
            or not isinstance(stream, str)
            or not stream
            or stream in self.retired
            or (
                "generation" in message
                and (type(generation) is not int or not 1 <= generation < 2**63)
            )
            or type(seq) is not int
            or seq < 0
            or type(stamp) not in (int, float)
            or not math.isfinite(stamp)
            or not valid_pose(message)
        ):
            return None
        event = "fresh"
        if stream == self.stream:
            if generation != self.generation or seq <= self.seq or stamp <= self.stamp:
                return None
        elif self.stream is not None:
            if self.generation is not None and (
                generation is None or generation <= self.generation
            ):
                return None
            self.retired.add(self.stream)
            event = "restart"
        self.stream, self.seq, self.stamp = stream, seq, stamp
        self.generation = generation
        self.last, self.stale = now, False
        return event

    def expired(self, now, timeout):
        if not self.stale and now - self.last >= timeout:
            self.stale = True
            return True
        return False


def subscribe(session, timeout):
    samples = queue.Queue()
    monitor = Monitor(time.monotonic())
    with session.declare_subscriber(
        KEY, lambda sample: samples.put((time.monotonic(), sample.payload.to_bytes()))
    ):
        print("listening", KEY, flush=True)
        while True:
            try:
                received, payload = samples.get(timeout=min(timeout, 0.1))
            except queue.Empty:
                received, payload = time.monotonic(), None
            if monitor.expired(received, timeout):
                print("stale", flush=True)
            if payload is None:
                continue
            try:
                message = json.loads(payload)
                event = monitor.accept(message, received)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if event:
                print(event, json.dumps(message), flush=True)


def config(connect):
    import zenoh

    settings = zenoh.Config()
    if connect:
        settings.insert_json5("mode", json.dumps("client"))
        settings.insert_json5("connect/endpoints", json.dumps([connect]))
        settings.insert_json5("scouting/multicast/enabled", "false")
    return settings


def active_run(session, stream_id, generation):
    """Answer live run checks only while this publisher is active."""
    response = json.dumps({"stream_id": stream_id, "generation": generation})
    return session.declare_queryable(
        CURRENT_KEY, lambda q: q.reply(CURRENT_KEY, response)
    )


def main():
    import zenoh

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    live_args = commands.add_parser("live")
    live_args.add_argument("output")
    live_args.add_argument("--stream-id", type=lambda value: uuid.UUID(value).hex)
    live_args.add_argument("--generation", type=int, help=argparse.SUPPRESS)
    live_args.add_argument("--connect")
    commands.add_parser("replay").add_argument("csv")
    commands.add_parser("subscribe").add_argument("--timeout", type=float, default=1.0)
    args = parser.parse_args()
    with zenoh.open(config(getattr(args, "connect", None))) as session:
        if args.command == "subscribe":
            if not math.isfinite(args.timeout) or args.timeout <= 0:
                parser.error("Use a positive timeout in seconds")
            subscribe(session, args.timeout)
        else:
            with session.declare_publisher(KEY) as publisher:
                if args.command == "live":
                    gen = args.generation
                    if gen is not None and not 1 <= gen < 2**63:
                        parser.error("Invalid publisher generation")
                    stream_id = args.stream_id or uuid.uuid4().hex
                    gen = gen or next_generation()
                    with active_run(session, stream_id, gen):
                        live(publisher, args.output, stream_id, gen)
                else:
                    with open(args.csv, newline="") as file:
                        publish(publisher, file, "replay", generation=next_generation())


if __name__ == "__main__":
    main()
