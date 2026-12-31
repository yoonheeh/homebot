"""Read the newest complete camera sample on a local Zenoh connection."""

import json
import os
from pathlib import Path
import re
import stat
import sys
import threading
import time

import zenoh


CONFIG = json.loads(Path(__file__).with_name("vision_config.json").read_text())


def socket_path():
    # Keep the same trust boundary as infrastructure/zenoh/socket_path.h.
    parent = (os.environ.get("TMPDIR") or "/tmp").rstrip("/")
    if sys.platform == "darwin" and (
        parent == "/tmp" or parent.startswith(("/tmp/", "/var/"))
    ):
        parent = "/private" + parent
    if not re.fullmatch(r"(/[a-zA-Z0-9._-]+)+", parent):
        raise ValueError("Invalid camera TMPDIR")
    path = Path("/")
    for part in parent.split("/")[1:]:
        if part in (".", ".."):
            raise ValueError("Invalid camera TMPDIR")
        path /= part
        info = path.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid not in (0, os.geteuid())
            or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)
        ):
            raise ValueError(f"Unsafe camera directory {path}")
    return path / f"homebot-{os.geteuid()}-camera" / "data.sock"


def identity(path):
    directory = path.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.geteuid()
        or directory.st_mode & 0o077
    ):
        raise PermissionError(path.parent)
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError(path)
    return info.st_dev, info.st_ino


def client_config(path):
    return zenoh.Config.from_json5(
        json.dumps(
            {
                "mode": "client",
                "scouting": {
                    "multicast": {"enabled": False},
                    "gossip": {"enabled": False},
                },
                "transport": {
                    "unicast": {"open_timeout": 250},  # Match session.h.
                    "link": {"protocols": ["unixsock-stream"]},
                    "shared_memory": {"enabled": False},
                },
                "connect": {
                    "endpoints": [f"unixsock-stream/{path}"],
                    "timeout_ms": 0,
                    "exit_on_failure": True,
                },
            }
        )
    )


class Frames:
    """One bounded queue per reader. A paused viewer cannot consume another's frame."""

    def __init__(self, key, stop=None):
        self.key = key
        self.cancel = stop
        self.stop = threading.Event()
        self.session = self.sub = None
        self.generation = 0
        self.lock = threading.Lock()

    def _disconnect(self):
        if self.session is not None:
            self.sub = None
            self.session.close()
            self.session = None

    def close(self):
        self.stop.set()
        with self.lock:
            self._disconnect()

    def recv(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.stop.is_set() and not (self.cancel and self.cancel.is_set()):
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(self.key)
            with self.lock:
                if self.stop.is_set():
                    break
                try:
                    if self.session is None:
                        self.path = socket_path()
                        self.peer = identity(self.path)
                        self.session = zenoh.open(client_config(self.path))
                        self.sub = self.session.declare_subscriber(
                            self.key, zenoh.handlers.RingChannel(1)
                        )
                        self.generation += 1
                    # A killed peer leaves the socket behind and the client
                    # session can stay open even after its transport disappears.
                    if (
                        self.session.is_closed()
                        or not self.session.info.peers_zid()
                        or identity(self.path) != self.peer
                    ):
                        self._disconnect()
                        continue
                    sample = self.sub.try_recv()
                    if sample is not None:
                        return bytes(sample.payload)
                except (OSError, zenoh.ZError):
                    self._disconnect()
            self.stop.wait(0.002 if self.session else 0.05)
        raise InterruptedError(self.key)
