#!/usr/bin/env python3
"""Exercise the live reader and stationary initialization and rotation without a camera."""

import csv
import math
import random
import subprocess
import sys
import tempfile
from pathlib import Path

CALIBRATION = (
    b"450 450 320 200 1 0 0 0 0 1 0 0 0 0 1 0\n"
    b"450 450 320 200 1 0 0 -0.075 0 1 0 0 0 0 1 0\n"
)


def stereo(points, angle):
    # Rotate the camera around its optical axis, facing a plane at 3.375 m.
    # The 75 mm baseline and 450 px focal length give ten pixels of disparity.
    c, s = math.cos(angle), math.sin(angle)
    left = bytearray(640 * 400)
    for x, y, patch in points:
        u = round(320 + c * x + s * y)
        v = round(200 - s * x + c * y)
        if 10 <= u <= 632 and 0 <= v <= 392:
            for row in patch:
                start = v * 640 + u
                left[start : start + 8] = row
                v += 1
    right = bytearray(640 * 400)
    for start in range(0, len(left), 640):
        right[start : start + 630] = left[start + 10 : start + 640]
    return left + right


def measurements():
    rng = random.Random(63)
    points = [
        (
            rng.randrange(-320, 320),
            rng.randrange(-200, 200),
            [rng.randbytes(8) for _ in range(8)],
        )
        for _ in range(500)
    ]
    data = bytearray()
    pair = stereo(points, 0)
    for i in range(801):
        # Remain stationary for three seconds, then turn 0.2 radians in one second.
        rate = 0.2 if i > 600 else 0
        data.extend(f"I {1 + i / 200} 0 0 {rate} 0 0 9.81\n".encode())
        if i and i % 10 == 0:
            t = 1 + i / 200 - 0.002
            data.extend(f"F {t}\n".encode())
            data.extend(pair if t < 4 else stereo(points, rate * (t - 4)))
    return data + b"E\n"


def run(binary, output, data, error=None, stream=None, flag="--pose-fd"):
    result = subprocess.run(
        [binary, output] + ([flag, str(stream.fileno())] if stream else []),
        pass_fds=(stream.fileno(),) if stream else (),
        check=False,
        input=CALIBRATION + data,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if error:
        assert result.returncode == 1 and error in result.stderr, result.stderr
    else:
        assert result.returncode == 0, result.stderr
    return result.stderr


with tempfile.TemporaryDirectory() as directory:
    output = Path(directory) / "poses.csv"
    binary = sys.argv[1]
    imu = b"I 1 0 0 0 0 0 9.81\n"
    run(binary, output, imu * 2, b"IMU time reversed")
    run(binary, output, imu + b"F 2\n", b"missing IMU coverage")
    run(binary, output, imu + b"I 2 0 0 0 0 0 9.81\nF 1.5\n", b"Truncated stereo pair")
    run(binary, output, measurements())
    with output.open() as file:
        poses = [list(map(float, row)) for row in list(csv.reader(file))[1:]]
    with tempfile.TemporaryFile(mode="w+") as stream:
        run(binary, output, measurements(), stream=stream)
        stream.seek(0)
        rows = [list(map(float, row)) for row in csv.reader(stream)]
    with output.open() as file:
        assert [r[:9] for r in rows] == [
            list(map(float, row)) for row in list(csv.reader(file))[1:]
        ]
    assert rows and all(
        len(r) == 15 and all(math.isfinite(x) and x >= 0 for x in r[9:]) for r in rows
    )
    original = output.read_bytes()
    with tempfile.TemporaryFile(mode="w+") as stream:
        log = run(
            binary, output, measurements(), stream=stream, flag="--pose-status-fd"
        )
        stream.seek(0)
        status = [list(map(float, row)) for row in csv.reader(stream)]
    assert output.read_bytes() == original
    assert [r[:-1] for r in status] == rows
    assert any(r[-1] == 1 and r[8] == 0 for r in status if r[0] < 4)
    assert any(r[-1] == 0 and r[8] == 1 for r in status if r[0] >= 4)
    assert log.count(b"from first image") == 2
    assert log.index(b"First fresh pose") < log.index(b"First full visual update")
    still = [p for p in poses if p[0] < 4]
    assert len(still) >= 10
    assert all(poses[i - 1][0] < poses[i][0] for i in range(1, len(poses)))
    assert all(math.hypot(*p[1:4]) < 0.01 for p in still)
    assert all(math.isclose(math.hypot(*p[4:8]), 1.0) for p in poses)
    assert poses[-1][8] == 1
    dot = sum(a * b for a, b in zip(still[-1][4:8], poses[-1][4:8]))
    angle = 2 * math.acos(min(1, abs(dot)))
    assert abs(angle - 0.2) < 0.02, angle
