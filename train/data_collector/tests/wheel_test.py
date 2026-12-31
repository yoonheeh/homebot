#!/usr/bin/env python3
"""Run the production simulation driver and wheel receivers without hardware."""

import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager


@contextmanager
def child(args, stdin):
    process = subprocess.Popen(args, stdin=stdin, stdout=subprocess.PIPE, bufsize=0)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@contextmanager
def control(crash=False, owns=True):
    master, slave = os.openpty()
    try:
        args = [sys.argv[1], "--mode", "sim", "--sim-port", str(udp.getsockname()[1])]
        with child(args, slave) as process:
            yield master
            if crash:
                process.kill()
                assert process.wait(timeout=1) == -signal.SIGKILL
                return
            os.write(master, b"x")
            assert process.wait(timeout=1) == 0
            if owns:
                assert not directory.exists(), "listener left socket or lock behind"
    finally:
        os.close(master)
        os.close(slave)


def drive(master, key, receiver=None):
    expected = b"-9.500000,9.500000" if key == b"a" else b"9.500000,-9.500000"
    deadline = time.monotonic() + 3
    matches = 0
    received = receiver is None
    while time.monotonic() < deadline:
        os.write(master, key)
        packet = udp.recv(128)
        matches += packet == expected
        if receiver and select.select([receiver.stdout], [], [], 0)[0]:
            line = receiver.stdout.readline()
            assert line, "receiver exited early"
            received |= line.strip() == expected
        if matches >= 15 and received:
            return
    raise AssertionError((key, matches, received))


def stop(receiver):
    receiver.stdin.close()
    assert receiver.wait(timeout=1) == 0


with (
    tempfile.TemporaryDirectory(dir="/tmp") as tmp,
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
):
    os.environ["TMPDIR"] = str(Path(tmp).resolve())
    directory = Path(tmp) / f"homebot-{os.geteuid()}-wheel"
    udp.bind(("127.0.0.1", 0))
    udp.settimeout(0.5)
    directory.mkdir(mode=0o700)
    with control() as master:
        drive(master, b"a")  # Listener cannot open. Never take over another directory.
        assert directory.is_dir()
        directory.rmdir()
        drive(master, b"d")
        assert (directory / "data.sock").is_socket(), "did not retry after contention"
    with control() as master:
        drive(master, b"d")
        assert (directory / "data.sock").is_socket(), "missing Zenoh listener"
        listener = directory / "data.sock"
        original = listener.stat()
        with control(owns=False) as other:
            drive(other, b"a")
        assert os.path.samestat(original, listener.stat())
    with child([sys.argv[2], "collector"], subprocess.PIPE) as recorder:
        with control(crash=True) as master:
            drive(master, b"a", recorder)
            os.kill(recorder.pid, signal.SIGSTOP)
            drive(master, b"d")
            os.kill(recorder.pid, signal.SIGCONT)
            drive(master, b"d", recorder)
        with control() as master:
            drive(master, b"a", recorder)
            drive(master, b"d", recorder)
        with control() as master:
            drive(master, b"a", recorder)
            stop(recorder)
            drive(master, b"d")
            for mode in ("independent", "collector"):
                with child([sys.argv[2], mode], subprocess.PIPE) as peer:
                    drive(master, b"d", peer)
                    drive(master, b"a", peer)
                    stop(peer)

    lock = directory / "data.sock.lock"
    with control(owns=False) as master:
        drive(master, b"d")
        for entry in (listener, lock):
            entry.unlink()
            entry.write_text("keep")
    for entry in (listener, lock):
        assert entry.read_text() == "keep"
        entry.unlink()
    directory.rmdir()

    with control(crash=True) as master:
        drive(master, b"a")
    lock.unlink()
    lock.write_text("replacement")
    with control(owns=False) as master:
        drive(master, b"d")
    assert lock.read_text() == "replacement"
    assert listener.is_socket()
    listener.unlink()
    listener.symlink_to(lock)
    with control(owns=False) as master:
        drive(master, b"a")
    assert listener.is_symlink() and lock.read_text() == "replacement"
