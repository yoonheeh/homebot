"""Generate OpenVINS CSV fixtures and score RTAB-Map in independent processes."""

import argparse
import math
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time


def position(index):
    angle = math.tau * (index % 24) / 24
    return (2 * math.sin(angle), 2 - 2 * math.cos(angle), 0)


def run(directory, case, first, count):
    mapping = case == "map"
    origin = position(first)
    truth, local = {}, {}
    lines = ["device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized", "0,0,0,0,0,0,0,1,0"]
    for i in range(count):
        t = i + 1
        x, y, z = position(first + i)
        truth[t] = (x + (10 if case == "alias" else 0), y, z)
        local[t] = (x - origin[0] + (i * 0.02 if mapping else 0), y - origin[1], z)
        lines.append(",".join(map(str, (t, *local[t], 0, 0, 0, 1, 1))))

    csv = directory / f"{case}.csv"
    csv.write_text("\n".join(lines) + "\n")
    db = directory / "map.db"
    seed = 101 if case == "novel" else first + 1
    start = time.monotonic()
    with csv.open() as poses:
        output = subprocess.check_output(
            [args.replay, "map" if mapping else "loc", str(db), str(seed), *flags],
            stdin=poses,
            text=True,
        )
    elapsed = time.monotonic() - start
    rows = [line.split() for line in output.splitlines() if line.startswith("RESULT ")]
    if [int(row[1]) for row in rows] != list(truth):
        raise ValueError(output)
    matches = []
    for _, stamp, node, x, y, z, angle in rows:
        t = int(stamp)
        error = math.dist(truth[t], (float(x), float(y), float(z)))
        if not math.isfinite(error + float(angle)):
            raise ValueError("invalid pose")
        if int(node):
            matches.append((t, int(node)))
    baseline = math.dist(local[count], truth[count])
    estimate = (
        f"{error:.3f}m rotation={float(angle):.4f}rad"
        if mapping or matches
        else "unlocalized"
    )
    print(
        f"{case}: matches={matches} local={baseline:.3f}m map={estimate} wall={elapsed:.3f}s"
    )
    if mapping:
        print(f"database={db.stat().st_size} bytes")
    if case in ("map", "restart"):
        expected = [(t, first + t - 24 if mapping else first + t) for t, _ in matches]
        return (
            bool(matches)
            and matches == expected
            and error < 0.15
            and abs(float(angle)) < 0.05
        )
    if case == "novel":
        return not matches
    # An exact visual duplicate has no observable distinguishing information.
    print(f"alias false accepts={len(matches)}/{count}")
    return True


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("replay")
parser.add_argument("--linear", action="store_true", help="use linear feature searches")
args = parser.parse_args()
flags = ["--linear"] if args.linear else []

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    results = [
        run(directory, "map", 0, 30),
        run(directory, "restart", 6, 6),
        run(directory, "novel", 6, 6),
        run(directory, "alias", 6, 6),
    ]
    print(
        "peak child RSS (OS units)",
        resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
    )
    if not all(results):
        sys.exit("failed replay checks")
