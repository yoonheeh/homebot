"""Run one local publisher and independent camera readers."""

import ctypes
import errno
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def now():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


IMAGES = {"rgb": (384000, 15), "depth": (614400, 10)}


def wait_for(predicate, message, timeout=5):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            raise RuntimeError(message)
        time.sleep(0.01)


def darwin_size(marker):
    # Zenoh 1.10.2 uses the marker basename as the POSIX object name on macOS.
    lib = ctypes.CDLL(None, use_errno=True)
    fd = lib.shm_open(marker.name.encode(), os.O_RDONLY, 0)
    if fd < 0:
        if ctypes.get_errno() == errno.ENOENT:
            return None
        raise OSError(ctypes.get_errno(), marker.name)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid():
            raise RuntimeError("unexpected shared memory owner")
        return info.st_size
    finally:
        os.close(fd)


class Trial:
    def __init__(self, binary, transport, image, port=0):
        self.port = port
        self.binary = binary
        self.transport = transport
        self.size, self.hz = IMAGES[image]
        self.children = {}
        self.events = []
        self.logs = {}

    def __enter__(self):
        self.segments = {}
        self.darwin = sys.platform == "darwin" and self.transport == "zenoh"
        self.live_objects = {}
        self.preexisting = set(Path("/dev/shm").glob("*.zenoh"))
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.directory = Path(self.tmp.name)
        self.endpoint = "ipc://" + str(self.directory / "camera")
        if self.transport == "zenoh" and self.port:
            self.endpoint = f"tcp/127.0.0.1:{self.port}"
        elif self.transport == "zenoh":
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                self.endpoint = f"tcp/127.0.0.1:{s.getsockname()[1]}"
        return self

    def launch(self, name):
        cmd = [str(self.binary), self.transport, self.endpoint, name, str(self.size)]
        self.events.append(dict(name=name, event="launch", time=now(), cmd=cmd))
        with (self.directory / name).open("wb") as out:
            self.children[name] = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=out,
                env=dict(os.environ, TMPDIR=str(self.directory))
                if self.darwin
                else None,
            )
        os.set_blocking(self.children[name].stdin.fileno(), False)
        wait_for(lambda: self.rows(name, "ready"), name + " startup", 10)

    def rows(self, name, event):
        if name in self.logs:
            rows = self.logs[name]
        else:
            content = (self.directory / name).read_bytes().split(b"\n")[:-1]
            rows = [json.loads(line) for line in content]
        return [row for row in rows if row["event"] == event]

    def command(self, name, text):
        stream = self.children[name].stdin
        stream.write((text + "\n").encode())
        stream.flush()

    def join(self, name):
        self.launch(name)

        def connected():
            if self.rows(name, "probe"):
                return True
            self.command("pub", "probe")
            return False

        wait_for(connected, name + " match")

    def start(self, names):
        self.launch("pub")
        for name in names:
            self.join(name)

    def publish(self, i, corrupt=False):
        self.command("pub", f"{'corrupt' if corrupt else 'send'} {i}")

    def remember_segments(self, p):
        if self.darwin:
            for marker in self.directory.glob("*.zenoh"):
                if not marker.stem.isdecimal() or marker.is_symlink():
                    raise RuntimeError("unexpected private SHM marker")
                stat = marker.stat()
                size = darwin_size(marker)
                if size is not None:
                    self.live_objects[marker] = (stat.st_ino, size)
            return
        maps = Path(f"/proc/{p.pid}/maps")
        if self.transport != "zenoh" or not maps.exists():
            return
        for line in maps.read_text().splitlines():
            fields = line.split()
            path = Path(fields[-1])
            if (
                path.parent == Path("/dev/shm")
                and path.suffix == ".zenoh"
                and path not in self.preexisting
            ):
                self.segments[path] = int(fields[4])

    def leave(self, name):
        p = self.children[name]
        self.remember_segments(p)
        self.events.append(dict(name=name, event="disconnect", time=now()))
        p.stdin.close()
        try:
            status = p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=2)
            raise RuntimeError("teardown") from None
        finally:
            self.events.append(
                dict(name=name, event="reaped", time=now(), status=p.returncode)
            )
            self.logs[name] = [
                json.loads(line)
                for line in (self.directory / name).read_bytes().split(b"\n")[:-1]
            ]
        if status:
            raise RuntimeError(f"{name} exited {status}")

    def reclaim_darwin(self):
        # Never run the library's system-wide orphan scan. Only touch objects
        # observed in this trial's private TMPDIR after reaping all children.
        lib = ctypes.CDLL(None, use_errno=True)
        for marker, (inode, size) in self.live_objects.items():
            current = darwin_size(marker)
            if current is not None:
                if current != size or marker.lstat().st_ino != inode:
                    raise RuntimeError("shared memory identity changed")
                if lib.shm_unlink(marker.name.encode()) != 0:
                    raise OSError(ctypes.get_errno(), marker.name)
            if darwin_size(marker) is not None:
                raise RuntimeError("shared memory still accessible")

    def __exit__(self, *args):
        errors = []
        try:
            for name in reversed(self.children):
                if name not in self.logs:
                    try:
                        self.leave(name)
                    except Exception as exc:
                        errors.append(exc)
        finally:
            for p in self.children.values():
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2)
            if self.darwin:
                self.reclaim_darwin()
            self.tmp.cleanup()
            # Only reclaim new segments mapped by these private peers, after waitpid.
            for path, inode in self.segments.items():
                if path.exists():
                    stat = path.lstat()
                    if stat.st_ino != inode or stat.st_uid != os.getuid():
                        raise RuntimeError(f"segment ownership changed: {path}")
                    path.unlink()
                    self.events.append(
                        dict(event="reclaimed", path=str(path), inode=inode, time=now())
                    )
        if errors:
            raise errors[0]


CASES = ("one", "two", "slow", "viewer", "both")
SECOND = 1_000_000_000


def schedule():
    for repeat in range(3):
        for image in IMAGES:
            for case in CASES:
                modes = ("zeromq", "zenoh")
                for mode in modes if repeat % 2 == 0 else modes[::-1]:
                    yield repeat, image, case, mode


def until(deadline):
    time.sleep(max(0, (deadline - now()) / SECOND))


def viewers(t, start, seconds):
    for second in range(5, seconds - 2, 5):
        until(start + second * SECOND)
        name = f"viewer{second}"
        t.launch(name)
        until(start + (second + 2) * SECOND)
        t.leave(name)


def network(t, phase):
    # Restrict saved evidence to this endpoint. No privilege or firewall changes.
    import shutil

    if shutil.which("ss"):
        command = ["ss", "-H", "-an", "-x" if t.transport == "zeromq" else "-t"]
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=4, check=True
        )
        match = t.endpoint.split("/")[-1] if t.transport == "zenoh" else t.endpoint[6:]
        return dict(
            phase=phase,
            time=now(),
            command=command,
            lines=[line for line in result.stdout.splitlines() if match in line],
        )
    return dict(phase=phase, time=now(), unavailable="ss")


def measure(t, case, seconds, record):
    from concurrent.futures import ThreadPoolExecutor

    names = ["a"] if case == "one" else ["a", "b"]
    if case in ("slow", "both"):
        names.append("slow")
    snapshots = record["network"] = [network(t, "before")]
    t.start(names)
    snapshots.append(network(t, "during"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        start = record["start"] = now() + 100_000_000
        churn = (
            pool.submit(viewers, t, start, seconds)
            if case in ("viewer", "both")
            else None
        )
        # Merge deadlines so a viewer launching or waiting for exit never pauses sends.
        sends = [
            (i * SECOND // t.hz, "pub", f"send {i}") for i in range(seconds * t.hz)
        ]
        takes = (
            [(i * SECOND // 2, "slow", "take") for i in range(1, seconds * 2 + 1)]
            if "slow" in names
            else []
        )
        for offset, name, cmd in sorted(
            sends + takes, key=lambda x: (x[0], x[1] == "pub")
        ):
            until(start + offset)
            t.command(name, cmd)
        until(start + seconds * SECOND)
        record["end"] = now()
        if churn:
            churn.result()
        time.sleep(0.25)


def collect(binary, destination, revision, seconds=60, cases=None):
    import gzip
    import hashlib
    import platform
    import sys

    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    destination.mkdir(parents=True, exist_ok=True)
    for repeat, image, case, mode in schedule() if cases is None else cases:
        key = f"{repeat}-{image}-{case}-{mode}"
        print(key, flush=True)
        target = destination / (key + ".json.gz")
        if target.exists():
            raise FileExistsError(target)
        if platform.system() == "Linux" and list(Path("/dev/shm").glob("*.zenoh")):
            raise RuntimeError("unexpected existing Zenoh segments")
        t = Trial(binary, mode, image)
        record = dict(
            key=key,
            repeat=repeat,
            image=image,
            case=case,
            mode=mode,
            hz=t.hz,
            size=t.size,
            seconds=seconds,
            revision=revision,
            sha256=digest,
            host=platform.node(),
            machine=platform.machine(),
            utc=time.time_ns(),
            args=sys.argv,
            pool=16777216 if mode == "zenoh" else None,
            threshold=4096 if mode == "zenoh" else None,
            events=t.events,
            logs=t.logs,
            clock="CLOCK_MONOTONIC ns",
        )
        try:
            with t:
                measure(t, case, seconds, record)
            record["network"].append(network(t, "after"))
            if list(Path("/dev/shm").glob("*.zenoh")):
                raise RuntimeError("unexpected residual Zenoh segments")
        except BaseException as exc:
            record["failure"] = repr(exc)
            raise
        finally:
            with gzip.open(target, "xt", compresslevel=4) as f:
                json.dump(record, f, separators=(",", ":"))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    collect(args.binary.resolve(), args.destination, args.revision)
