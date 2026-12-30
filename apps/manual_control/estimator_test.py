#!/usr/bin/env python3
"""Exercise the actual estimator against a pseudo-terminal without a Pico."""

import binascii
import math
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile


def frame(payload):
    # All protocol packets are shorter than a 254-byte COBS block.
    raw = payload + struct.pack("<H", binascii.crc_hqx(payload, 0xFFFF))
    return b"".join(bytes([len(part) + 1]) + part for part in raw.split(b"\0")) + b"\0"


def check(binary, directory):
    calibration = directory / "test.txt"
    calibration.write_text("ticks_per_rev=100\nwheel_radius=0.05\nscale_factor=1\n")
    master, slave = pty.openpty()
    try:
        port = directory / "pico"
        port.symlink_to(os.ttyname(slave))
        with subprocess.Popen(
            [binary, calibration, "--port", port], cwd=directory, stdout=subprocess.PIPE
        ) as estimator:
            try:
                # First published row means serial setup has finished.
                assert select.select([estimator.stdout], [], [], 5)[0]
                assert estimator.stdout.readline()
                first = struct.pack("<I4i", 20000, 0, 0, 0, 0) + bytes(62)
                second = struct.pack("<I4i", 40000, 100, 100, 100, 100) + bytes(62)
                os.write(master, frame(first) + frame(bytes(48)) + frame(second))
                for _ in range(40):
                    row = list(map(float, estimator.stdout.readline().split(b",")))
                    assert len(row) == 4 and all(map(math.isfinite, row))
                    if math.isclose(row[0], 0.1 * math.pi, rel_tol=1e-5):
                        break
                else:
                    raise AssertionError("Expected one wheel revolution")
                assert not select.select([master], [], [], 0)[0], (
                    "Estimator wrote to Pico"
                )
                estimator.send_signal(signal.SIGINT)
                assert estimator.wait(timeout=5) == 0
            finally:
                if estimator.poll() is None:
                    estimator.kill()
    finally:
        os.close(slave)
        os.close(master)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(), Path(tmp))
