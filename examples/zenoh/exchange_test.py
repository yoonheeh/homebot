#!/usr/bin/env python3
"""Exercise the actual Zenoh publisher and receiver on the build host."""

import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile


# -I -S excludes the caller's environment and site packages. Check the
# package origin before executing the unchanged subscriber in this process.
RUN_RECEIVER = """
import runpy, sys
from pathlib import Path

sys.argv.pop(0)  # -c
wheel_dir = Path(sys.argv.pop(0)).resolve()
sys.path.insert(0, str(wheel_dir))
import zenoh
if Path(zenoh.__file__).resolve() != wheel_dir / "zenoh" / "__init__.py":
    raise ImportError("Expected Zenoh from the staged wheel")
print(f"Using {zenoh.__file__}", flush=True)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def exchange(publisher, receiver, stream, expected):
    # Keep the Unix socket short even when TEST_TMPDIR is a long sandbox path.
    root = Path("/tmp") / ("z41." + secrets.token_hex(8))
    root.mkdir(mode=0o700)
    try:
        print(f"{stream}: {root}", flush=True)
        sent, received = root / "sent.bin", root / "received.bin"
        log = root / "receiver.log"
        with log.open("wb") as output:
            rx = subprocess.Popen(
                [*receiver, stream, received],
                env=dict(os.environ, TMPDIR=str(root)),
                stdout=output,
            )
            try:
                print(f"Receiver PID {rx.pid}", flush=True)
                deadline = time.monotonic() + 10
                ready = f"Ready homebot/examples/fixtures/{stream}"
                while ready not in log.read_text().splitlines():
                    if rx.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError(f"{stream}: subscriber did not become ready")
                    time.sleep(0.02)

                # SocketPath rejects symlink ancestors, including /tmp on macOS.
                subprocess.run(
                    [publisher, stream, sent],
                    env=dict(os.environ, TMPDIR=str(root.resolve())),
                    timeout=15,
                    check=True,
                )
                if rx.wait(timeout=10) != 0:
                    raise RuntimeError(f"{stream}: receiver failed")
            finally:
                if rx.poll() is None:
                    rx.kill()
                    rx.wait()
                print(log.read_text(), end="")

        if (
            f"Received {stream} {len(expected)} bytes"
            not in log.read_text().splitlines()
        ):
            raise RuntimeError(f"{stream}: missing receipt")
        for path in (sent, received):
            if path.read_bytes() != expected:
                raise RuntimeError(f"{stream}: unexpected bytes in {path.name}")
    finally:
        shutil.rmtree(root)


def main():
    publisher, source, wheel = sys.argv[1:]
    with tempfile.TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as work:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(work)
        receiver = [sys.executable, "-I", "-S", "-B", "-c", RUN_RECEIVER, work, source]
        exchange(
            publisher, receiver, "wheel", b'{"v_left": 1.000000, "v_right": 2.000000}'
        )
        exchange(publisher, receiver, "rgb", bytes(range(256)) * 1500)
        exchange(publisher, receiver, "depth", bytes(reversed(range(256))) * 2400)


if __name__ == "__main__":
    main()
