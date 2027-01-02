"""Separate local producers and consumers. No camera, board or motors."""

from collections import deque
import csv
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import select
import socket
from werkzeug.serving import make_server
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import cv2
import numpy as np
import zenoh

import camera
import server
import test_vision_pipeline as diagnostics

PEER, COLLECTOR = map(os.path.abspath, sys.argv[1:])
RGB = "homebot/camera/rgb"
DEPTH = "homebot/camera/depth"
KEYS = camera.CONFIG["pipeline"]
STREAMS = ("rgb", "depth")


def frame(stream, marker):
    if stream == "rgb":
        return bytes([marker]) * 256000 + bytes([128]) * 128000
    image = np.zeros((480, 640), np.uint16)
    image[:, :marker] = 65535
    return image.tobytes()


def verify_part(part, stream, marker):
    prefix = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
    assert part.startswith(prefix) and part.endswith(b"\r\n")
    image = cv2.imdecode(
        np.frombuffer(part[len(prefix) : -2], np.uint8), cv2.IMREAD_COLOR
    )
    if stream == "rgb":
        assert image.shape == (400, 640, 3)
        assert abs(image.mean() - (marker - 16) * 255 / 219) < 3, image.mean()
    else:
        assert image.shape == (480, 640, 3)
        assert abs((image[240, :, 2] > 64).sum() - marker) < 3


def stop(process):
    start = time.monotonic()
    process.stdin.close()
    assert process.wait(timeout=1) == 0
    elapsed = time.monotonic() - start
    print("child stop", elapsed)
    assert elapsed <= 1


@contextmanager
def child(*args, cwd=None):
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=cwd)
    try:
        yield p
        if p.poll() is None:
            stop(p)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


def line(p):
    assert select.select([p.stdout], [], [], 6)[0], "peer did not reply"
    result = p.stdout.readline()
    assert result, p.poll()
    return result.strip()


@contextmanager
def publisher(crash=False, trace=None):
    args = [trace.path] if trace else []
    with child(PEER, KEYS["rgb_key"], KEYS["depth_key"], *args) as p:
        assert line(p) == b"ready"

        def send(stream, data):
            p.stdin.write(f"{stream[0]} {len(data)}\n".encode() + data)
            p.stdin.flush()
            assert line(p) == b"sent"

        yield send
        if crash:
            p.kill()
            assert p.wait(1) < 0
        else:
            stop(p)
            assert not camera.socket_path().parent.exists()


def until(send, ready):
    deadline = time.monotonic() + 3
    while not ready():
        assert time.monotonic() < deadline, "no live frame"
        send()
        time.sleep(0.04)


def transport():
    with child(PEER) as receiver, publisher() as send:
        with zenoh.open(camera.client_config(camera.socket_path())) as session:
            with session.declare_subscriber("homebot/camera/*") as independent:
                sample = frame("rgb", 48)
                until(
                    lambda: send("rgb", sample),
                    lambda: bool(select.select([receiver.stdout], [], [], 0)[0]),
                )
                assert receiver.stdout.read(int(line(receiver))) == sample
                time.sleep(0.1)
                while independent.try_recv() is not None:
                    pass
                # Separate production readers and an independent wire observer.
                for stream, size, key in (
                    ("rgb", 384000, RGB),
                    ("depth", 614400, DEPTH),
                    ("depth", 307200, DEPTH),
                ):
                    readers = [camera.Frames(key), camera.Frames(key)]
                    try:
                        for reader in readers:
                            try:
                                reader.recv(0.1)
                            except TimeoutError:
                                pass
                        data = bytes(range(256)) * (size // 256)
                        send(stream, data)
                        wire = pool.submit(independent.recv).result(2)
                        assert str(wire.key_expr) == key and bytes(wire.payload) == data
                        held = [reader.recv(1) for reader in readers]
                        if stream == "rgb":
                            assert receiver.stdout.read(int(line(receiver))) == data
                        assert held == [data, data]
                    finally:
                        for reader in readers:
                            reader.close()
                jpeg = cv2.imencode(".jpg", np.ones((32, 32, 3), np.uint8))[1].tobytes()
                for data in (
                    jpeg,
                    bytes(range(256)) * 3600,
                    b"\x00\xff\x00\x80\x01",
                    jpeg,
                ):
                    send("rgb", data)
                    assert receiver.stdout.read(int(line(receiver))) == data
                assert held[0] == bytes(range(256)) * 1200


def viewer(stream):
    with server.app.test_request_context("/" + stream):
        response = server.app.full_dispatch_request().response
        cleanup.callback(response.close)
        return response


def latest(stream):
    with publisher() as send:
        a, b = viewer(stream), viewer(stream)
        futures = [pool.submit(next, v) for v in (a, b)]
        until(
            lambda: send(stream, frame(stream, 32)),
            lambda: all(f.done() for f in futures),
        )
        for f in futures:
            verify_part(f.result(), stream, 32)
        for fast, slow in ((a, b), (b, a)):
            for marker in (64, 96, 128, *range(136, 201, 8)):
                send(stream, frame(stream, marker))
                verify_part(pool.submit(next, fast).result(2), stream, marker)
                if marker == 128:
                    time.sleep(0.05)
                    verify_part(pool.submit(next, slow).result(2), stream, marker)
            time.sleep(0.05)
            verify_part(pool.submit(next, slow).result(2), stream, 200)
        a.close()
        send(stream, frame(stream, 216))
        verify_part(pool.submit(next, b).result(2), stream, 216)
        b.close()


class Consumers:
    """Exercise both routes and both diagnostic loops against one publisher."""

    def __init__(self, trace=None):
        self.trace = trace
        if trace:
            trace.group += 1
            self.group = trace.group
        self.views = {s: viewer(s) for s in STREAMS}
        self.readers = [view.frames for view in self.views.values()]
        self.cancel = threading.Event()
        self.stop_started = None
        self.pending = {}
        self.runs = {}
        if trace:
            trace.active = self

        def diagnostic_reader(*args):
            reader = camera.Frames(*args)
            self.readers.append(reader)
            return reader

        def diagnose(key, stream, config, stop):
            if not trace:
                return diagnostics.run_diagnostics(key, stream, config, stop)
            trace.event(self.group, stream, "started")
            try:
                result = diagnostics.run_diagnostics(key, stream, config, stop)
            except Exception as exc:
                trace.event(self.group, stream, type(exc).__name__[:48])
                raise
            trace.event(self.group, stream, result)
            return result

        self.pending = {s: pool.submit(next, v, None) for s, v in self.views.items()}
        with patch.object(diagnostics, "Frames", diagnostic_reader):
            self.runs = {
                s: pool.submit(
                    diagnose,
                    KEYS[s + "_key"],
                    s,
                    camera.CONFIG[s],
                    self.cancel,
                )
                for s in STREAMS
            }
            # path is set inside the actual receive loop before the first
            # connection attempt, not when the task is submitted.
            until(
                lambda: None,
                lambda: len(self.readers) == 4
                and all(hasattr(r, "path") for r in self.readers),
            )
        assert sorted(r.key for r in self.readers) == sorted([RGB, DEPTH] * 2)

    def waiting(self, connected):
        until(
            lambda: None,
            lambda: all(
                (r.sub is not None) == connected
                and (r.session is not None) == connected
                for r in self.readers
            ),
        )
        assert not any(f.done() for f in [*self.pending.values(), *self.runs.values()])

    def stop_readers(self):
        self.stop_started = time.monotonic()
        if self.trace:
            self.trace.event(self.group, "cancel", "requested")
        self.cancel.set()
        for view in self.views.values():
            view.close()

    def finish_after_failure(self):
        # Never start a fresh timeout if close() already requested cancellation.
        if self.stop_started is None:
            self.stop_readers()
        remaining = max(0, 1 - (time.monotonic() - self.stop_started))
        _, pending = wait([*self.pending.values(), *self.runs.values()], remaining)
        for stream, future in self.pending.items():
            if future.done() and not future.cancelled():
                error = future.exception()
                if error is not None:
                    self.trace.event(
                        self.group, stream + "-view", type(error).__name__[:48]
                    )
        self.trace.event(self.group, "cleanup", f"pending={len(pending)}")

    def close(self, completed=False):
        self.stop_readers()
        for future in self.pending.values():
            future.result(1)
        for future in self.runs.values():
            assert future.result(1) == completed
        elapsed = time.monotonic() - self.stop_started
        if self.trace:
            self.trace.event(self.group, "shutdown", "finished")
        print("consumer stop", elapsed)
        assert elapsed <= 1
        assert all(r.session is None and r.sub is None for r in self.readers)


def timestamp():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


class LifecycleTrace:
    """Metadata only. A successful send does not establish delivery."""

    def __init__(self, path):
        self.path = path
        self.active = None
        self.stage = "startup"
        self.group = 0
        self.events = deque(maxlen=24)
        # Two prime markers per route, then at most 90 paced sends per reader.
        self.reads = deque(maxlen=4 * (2 + 90))
        self.gaps = deque(maxlen=90)

    def event(self, group, source, result):
        self.events.append((timestamp(), group, source, result))

    def report(self, publisher_first, crash, error):
        first = "publisher" if publisher_first else "consumers"
        shutdown = "kill" if crash else "orderly"
        lines = [
            f"Camera lifecycle failed: {type(error).__name__[:48]} stage={self.stage}",
            f"Planned case: first={first} publisher shutdown={shutdown} then restart",
            "CLOCK_MONOTONIC ns. Group 1 = initial, group 2 = replacement.",
            "Unlisted events not observed. Started without verdict = pending.",
            "time group diagnostic-or-action result",
        ]
        lines.extend(" ".join(map(str, row)) for row in self.events.copy())
        lines.append("Missing ticks between returns (stream role generation IDs):")
        lines.extend(self.gaps.copy() or ["none observed"])
        lines.append("Publisher: stream tick scheduled start end ok (-1 = prime)")
        try:
            with open(self.path, encoding="ascii") as log:
                lines.append(log.read(8192).rstrip() or "no completed sends recorded")
        except OSError:
            lines.append("publisher metadata unavailable")
        lines.append("Reader: group stream role generation tick dequeue return")
        lines.extend(" ".join(map(str, row)) for row in self.reads.copy())
        # Leave space for the terminating newline even if a future fixture grows.
        print("\n".join(lines).encode("ascii", "replace")[:32767].decode(), flush=True)


def lifecycle(publisher_first, crash):
    with tempfile.NamedTemporaryFile() as log:
        trace = LifecycleTrace(log.name)
        try:
            run_lifecycle(publisher_first, crash, trace)
        except Exception as exc:
            trace.event(trace.group, "failure", type(exc).__name__[:48])
            if trace.active:
                try:
                    trace.active.finish_after_failure()
                except Exception as cleanup_error:
                    trace.event(
                        trace.group, "cleanup", type(cleanup_error).__name__[:48]
                    )
            trace.report(publisher_first, crash, exc)
            raise
        finally:
            trace.active = None


def run_lifecycle(publisher_first, crash, trace):
    observed = {}
    original = camera.Frames.recv
    open_session = zenoh.open
    local = threading.local()
    frames = {}
    last = {}
    paced = {}

    class Subscription:
        def __init__(self, sub):
            self.sub = sub

        def try_recv(self):
            sample = self.sub.try_recv()
            if sample is not None:
                local.dequeue = timestamp()
            return sample

    class Session:
        def __init__(self, config):
            self.session = open_session(config)

        def __getattr__(self, name):
            return getattr(self.session, name)

        def declare_subscriber(self, *args):
            return Subscription(self.session.declare_subscriber(*args))

    def capture(reader, timeout=None):
        stream = "rgb" if reader.key == RGB else "depth"
        role = "view" if timeout is None else "diagnostic"
        try:
            data = original(reader, timeout)
        except (InterruptedError, TimeoutError) as exc:
            trace.event(trace.group, stream + "-" + role, type(exc).__name__)
            raise
        generation = reader.generation
        tick = data[-1] ^ frames[stream][-1] if frames and data else -1

        def reject(reason):
            trace.reads.append(
                (trace.group, stream, role, generation, tick, local.dequeue, "rejected")
            )
            trace.event(trace.group, stream + "-" + role, reason)
            raise AssertionError(reason)

        if frames:
            step = 2 if stream == "rgb" else 3
            if tick not in range(0, 108, step):
                reject("Invalid paced tick")
            expected = frames[stream]
            tagged = expected[:-2] + bytes(byte ^ tick for byte in expected[-2:])
            if data != tagged:
                reject("Invalid paced frame")
            identity = (reader, generation)
            previous = last.get(identity)
            if previous is not None:
                if tick <= previous:
                    reject("Non-increasing tick")
                skipped = range(previous + step, tick, step)
                if skipped:
                    ids = ",".join(map(str, skipped))
                    trace.gaps.append(f"{stream} {role} {generation} {ids}")
            last[identity] = tick
            # A diagnostic may still be receiving when the main thread checks it.
            paced[reader.key, timeout] = (data, tagged)
        else:
            observed[reader.key, timeout] = data
        trace.reads.append(
            (trace.group, stream, role, generation, tick, local.dequeue, timestamp())
        )
        return data

    def prime(send, group, marker):
        group.waiting(True)
        for stream in STREAMS:
            data = frame(stream, marker)

            def ready():
                return all(
                    observed.get((KEYS[stream + "_key"], t)) == data for t in (None, 2)
                )

            send(stream, data)
            until(lambda: None, ready)
            verify_part(group.pending[stream].result(1), stream, marker)

    with (
        patch.object(camera.Frames, "recv", capture),
        patch.object(zenoh, "open", Session),
    ):
        if not publisher_first:
            group = Consumers(trace)
            group.waiting(False)
            assert not observed
        with publisher(crash, trace) as send:
            if publisher_first:
                group = Consumers(trace)
            trace.stage = "initial prime"
            prime(send, group, 48)
            # Cancel and replace all four consumers with the same live publisher.
            trace.stage = "consumer replacement"
            group.close()
            observed.clear()
            group = Consumers(trace)
            prime(send, group, 80)
            trace.event(group.group, "replacement", "primed")
            trace.stage = "publisher loss"
        group.pending = {s: pool.submit(next, v, None) for s, v in group.views.items()}
        group.waiting(False)
        trace.stage = "publisher restart"
        with publisher(trace=trace) as send:
            group.waiting(True)
            trace.event(group.group, "publisher", "reconnected")
            # Pace each stream independently for a full three-second diagnostic run.
            frames = {s: frame(s, 176) for s in STREAMS}
            trace.stage = "paced delivery after restart"
            send("paced", frames["rgb"] + frames["depth"])
            for stream in STREAMS:
                verify_part(group.pending[stream].result(1), stream, 176)
                for t in (None, 2):
                    key = KEYS[stream + "_key"]
                    actual, expected = paced[key, t]
                    assert actual == expected
            trace.stage = "diagnostic completion and shutdown after restart"
            group.close(completed=True)


def recorder_restart():
    with child(PEER) as reader:
        for marker, crash in ((32, True), (64, False), (96, False)):
            with publisher(crash) as send:
                data = frame("rgb", marker)
                until(
                    lambda: send("rgb", data),
                    lambda: bool(select.select([reader.stdout], [], [], 0)[0]),
                )
                assert reader.stdout.read(int(line(reader))) == data


def disconnect(stream):
    rejected = threading.Event()
    opened = threading.Event()
    closed = threading.Event()
    original = server.Viewer.close
    receive = camera.Frames.recv

    def waiting(reader, timeout):
        opened.set()
        data = receive(reader, timeout)
        rejected.set()
        return data

    def done(view):
        original(view)
        assert view.frames.session is None
        closed.set()

    with (
        publisher() as send,
        make_server("127.0.0.1", 0, server.app) as http,
        patch.object(server.Viewer, "close", done),
        patch.object(camera.Frames, "recv", waiting),
    ):
        request = pool.submit(http.handle_request)
        with socket.create_connection(http.server_address, timeout=2) as client:
            client.sendall(f"GET /{stream} HTTP/1.0\r\n\r\n".encode())
            assert opened.wait(1)
            if stream == "depth":
                until(lambda: send("depth", bytes(307200)), rejected.is_set)
            else:
                time.sleep(0.1)
        start = time.monotonic()
        if stream == "depth":
            while not closed.wait(0.04):
                assert time.monotonic() - start < 1
                send("depth", bytes(307200))
        assert closed.wait(1)
        request.result(1)
        assert time.monotonic() - start <= 1


def stalled_handshake():
    path = camera.socket_path()
    with child(PEER) as receiver:
        reader = camera.Frames(RGB)
        cleanup.callback(reader.close)
        with socket.socket(socket.AF_UNIX) as stalled:
            path.parent.mkdir(mode=0o700)
            stalled.bind(str(path))
            stalled.listen()
            stalled.settimeout(2)
            future = pool.submit(reader.recv, 4)
            with ExitStack() as sockets:
                for _ in range(2):
                    sockets.enter_context(stalled.accept()[0])
                # Both peers must retry without waiting for this listener to close.
                start = time.monotonic()
                for _ in range(2):
                    sockets.enter_context(stalled.accept()[0])
                assert 0.15 < time.monotonic() - start < 1
                with child(PEER) as cancelling:
                    blocked = camera.Frames(RGB)
                    pending = pool.submit(blocked.recv, 3)
                    for _ in range(2):
                        sockets.enter_context(stalled.accept()[0])
                    start = time.monotonic()
                    blocked.close()
                    stop(cancelling)
                    assert isinstance(pending.exception(1), InterruptedError)
                    assert time.monotonic() - start <= 1
        path.unlink()
        path.parent.rmdir()
        with publisher() as send:
            data = frame("rgb", 144)
            until(
                lambda: send("rgb", data),
                lambda: future.done()
                and bool(select.select([receiver.stdout], [], [], 0)[0]),
            )
            assert future.result() == data
            assert receiver.stdout.read(int(line(receiver))) == data
            reader.close()


def cancellation():
    group = Consumers()
    group.waiting(False)
    group.close()
    with publisher() as send:
        group = Consumers()
        group.waiting(True)
        group.close()
        group = Consumers()
        group.waiting(True)
        for stream in STREAMS:
            send(stream, frame(stream, 64))
            verify_part(group.pending[stream].result(2), stream, 64)
        group.pending = {s: pool.submit(next, v, None) for s, v in group.views.items()}
    group.waiting(False)
    group.close()


def consumer_bytes():
    # Observe each actual application at the last boundary before conversion.
    original = camera.Frames.recv
    received = {}

    def capture(reader, timeout=None):
        payload = original(reader, timeout)
        received.setdefault((reader.key, timeout), []).append(payload)
        return payload

    with publisher() as send, patch.object(camera.Frames, "recv", capture):
        group = Consumers()
        try:
            for i in range(2):
                inputs = {
                    RGB: bytes(range(256)) * 1500,
                    DEPTH: bytes(reversed(range(256))) * 2400,
                }
                if i:
                    inputs = {RGB: frame("rgb", 112), DEPTH: bytes(range(256)) * 1200}
                    group.pending = {
                        s: pool.submit(next, v, None) for s, v in group.views.items()
                    }

                group.waiting(True)
                # Only one publication of each input. Poll receipt without resending.
                send("rgb", inputs[RGB])
                send("depth", inputs[DEPTH])

                def complete():
                    return all(
                        received.get((key, t), [None])[-1] == data
                        for key, data in inputs.items()
                        for t in (None, 2)
                    )

                until(lambda: None, complete)
                assert all(len(samples) == i + 1 for samples in received.values())
                if not i:
                    for future in group.pending.values():
                        assert future.result(1).startswith(b"--frame")
            assert group.runs["depth"].result(1) is False
            assert not group.pending["depth"].done()
            for t in (None, 2):
                assert received[RGB, t][0] == bytes(range(256)) * 1500
                assert received[DEPTH, t][0] == bytes(reversed(range(256))) * 2400
        finally:
            group.close()


def invalid_samples():
    with publisher() as send:
        for stream in STREAMS:
            for data in (b"bad length", bytes(len(frame(stream, 64)))):
                future = pool.submit(
                    diagnostics.run_diagnostics,
                    KEYS[stream + "_key"],
                    stream,
                    camera.CONFIG[stream],
                )
                until(lambda: send(stream, data), future.done)
                assert future.result() is False


# Limited-range BT.601 red. Planar decoding sees alternating U and V
# within each plane, even though the luma and byte count are identical.
RED_NV12 = bytes([82]) * (640 * 400) + bytes([90, 240]) * (320 * 200)


def check_red(image, shape):
    assert image.shape == shape
    assert image[:, :, :2].max() < 5 and image[:, :, 2].min() > 250


def recording(folder):
    with publisher() as send, child(COLLECTOR, cwd=folder) as process:
        process.stdin.write(b"kitchen\n")
        process.stdin.flush()
        jpeg = cv2.imencode(".jpg", np.ones((32, 32, 3), np.uint8))[1].tobytes()

        def images():
            return list(folder.glob("episode_*/*.jpg"))

        until(lambda: send("rgb", jpeg), images)
        time.sleep(0.1)
        count = len(images())
        # A synthetic wheel peer talks only to the recorder in this private TMPDIR.
        wheel = folder / f"homebot-{os.geteuid()}-wheel"
        wheel.mkdir(mode=0o700)
        config = zenoh.Config.from_json5(
            '{"mode":"peer","scouting":{"multicast":{"enabled":false},"gossip":{"enabled":false}},"transport":{"shared_memory":{"enabled":false},"link":{"protocols":["unixsock-stream"]}}}'
        )
        config.insert_json5(
            "listen/endpoints", '["unixsock-stream/' + str(wheel / "data.sock") + '"]'
        )
        with zenoh.open(config) as session:
            for _ in range(20):
                session.put(
                    "homebot/control/wheels", b'{"v_left":-3.25,"v_right":5.75}'
                )
                time.sleep(0.025)
            send("rgb", b"\x00\xff\x00\x80\x01")
            time.sleep(0.05)
            send("rgb", RED_NV12)
            until(lambda: None, lambda: len(images()) > count)
            for _ in range(5):
                session.put("homebot/control/wheels", b'{"v_left":7.5,"v_right":-2.25}')
                time.sleep(0.025)
            send("rgb", jpeg)
            until(lambda: None, lambda: len(images()) > count + 1)
            process.stdin.write(b"\n")
            process.stdin.flush()
            stop(process)
        with next(folder.glob("episode_*/metadata.csv")).open() as f:
            rows = list(csv.reader(f))
        assert rows.pop(0) == ["timestamp", "frame_id", "v_left", "v_right", "prompt"]
        assert len(rows) == count + 2
        saved = next(folder.glob(f"episode_*/frame_{count:05}.jpg"))
        check_red(cv2.imread(str(saved)), (224, 224, 3))
        for i, (timestamp, name, left, right, prompt) in enumerate(rows):
            assert (
                float(timestamp) > 0
                and name == f"frame_{i:05}.jpg"
                and prompt == "kitchen"
            )
            assert (float(left), float(right)) == (
                (0, 0) if i < count else [(-3.25, 5.75), (7.5, -2.25)][i - count]
            )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory(dir="/tmp") as tmp,
        ThreadPoolExecutor(12) as pool,
        ExitStack() as cleanup,
    ):
        os.environ["TMPDIR"] = os.path.realpath(tmp)
        check_red(server.rgb_image(RED_NV12), (400, 640, 3))
        transport()
        recorder_restart()
        for stream in STREAMS:
            latest(stream)
        with publisher() as send:
            reader = camera.Frames(RGB)
            cleanup.callback(reader.close)
            waiting = pool.submit(reader.recv, 2)
            until(lambda: send("rgb", frame("rgb", 64)), waiting.done)
            assert waiting.result() == frame("rgb", 64)
            reader.session.close()
            waiting = pool.submit(reader.recv, 2)
            until(lambda: send("rgb", frame("rgb", 80)), waiting.done)
            assert waiting.result() == frame("rgb", 80) and reader.generation == 2
            reader.close()
        for stream in STREAMS:
            disconnect(stream)
        stalled_handshake()
        cancellation()
        invalid_samples()
        recording(Path(os.environ["TMPDIR"]))
        consumer_bytes()
        for publisher_first in (True, False):
            for crash in (False, True):
                lifecycle(publisher_first, crash)
