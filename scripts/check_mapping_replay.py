"""Check the synthetic mapping launcher without a camera, motors or a display."""

import math
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import numpy as np
import psutil
import rerun as rr


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def record(path):
    launcher = Path(__file__).with_name("manual_mapping.py")
    command = [
        sys.executable,
        str(launcher),
        "replay",
        "--trail",
        "--inject-delayed",
        "--save-rrd",
        str(path),
    ]
    with psutil.Popen(command) as process:
        children = set()
        deadline = time.monotonic() + 90
        try:
            while process.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        "Mapping replay did not finish within 90 seconds"
                    )
                try:
                    children.update(process.children())
                except psutil.NoSuchProcess:
                    process.wait()
                    break
                time.sleep(0.2)
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
            require(len(children) >= 3, "Did not observe mapper, viewer and publisher")
            require(
                not any(p.is_running() for p in children), "Replay left a child running"
            )
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=8)
                except psutil.TimeoutExpired:
                    process.kill()
            for child in children:
                if child.is_running():
                    child.kill()


def read_recording(path):
    # Keep the catalog client alive until DataFusion has materialized the rows.
    with rr.server.Server(temporary=True, datasets={"replay": [path]}) as server:
        client = server.client()
        dataset = client.get_dataset("replay")
        return dataset.reader(index="log_time").to_arrow_table().sort_by("log_time")


def check_run(rows, run):
    def samples(column):
        values = rows[column].drop_null().to_pylist()
        require(len(values) >= 2, f"Run {run}: missing samples for {column}")
        return values

    status = samples("/status:TextDocument:text")
    require(
        any(f"resets {run}" in text and "Grid: fresh" in text for (text,) in status),
        f"Run {run}: no fresh grid",
    )
    require(
        all(f"{topic}: STALE" in status[-1][0] for topic in ("Pose", "Grid", "Depth")),
        f"Run {run}: pose, grid and depth did not go stale",
    )

    positions = samples("/local/position:Points3D:positions")
    start, end = positions[0][0], positions[-1][0]
    require(
        all(a[0][0] <= b[0][0] for a, b in zip(positions, positions[1:])),
        f"Run {run}: pose moved backwards",
    )
    require(
        math.dist(start, [0, 0, 0.4]) < 0.2 and math.dist(end, [2.97, 0, 0.4]) < 0.2,
        f"Run {run}: unexpected motion {start} to {end}",
    )
    arrows = samples("/local/heading:Arrows3D:vectors")
    angles = [
        math.degrees(math.atan2(v[0][1], v[0][0])) for v in (arrows[0], arrows[-1])
    ]
    require(
        abs(angles[0]) < 2 and abs(angles[1] - 22.7) < 2, f"Run {run}: heading {angles}"
    )
    paths = samples("/local/path:LineStrips3D:strips")
    require(
        sum(map(len, paths[0])) < 10 and sum(map(len, paths[-1])) >= 50,
        f"Run {run}: trail did not start short and grow",
    )

    # Count rendered free and occupied cells, ignoring the unknown border.
    images = samples("/map/cells:Image:buffer")
    counts = []
    for image in images:
        pixels = np.asarray(image[0], dtype=np.uint8).reshape(-1, 3)
        require(len(pixels) > 6, "Viewer displayed a delayed grid")
        counts.append(int(np.any(pixels != pixels[0], axis=1).sum()))
    if run == 1:
        require(
            counts[-1] > 650 and all(a <= b for a, b in zip(counts, counts[1:])),
            "Delayed pair interrupted growth of the second map",
        )
    # The mapper needs two consecutive hits before marking a wall occupied.
    require(
        np.unique(pixels, axis=0).shape[0] == 3, f"Run {run}: missing final map class"
    )
    require(
        100 < counts[0] < 350 and counts[-1] > 2 * counts[0],
        f"Run {run}: known cells {counts}",
    )
    print(
        f"Run {run}: {counts[0]} -> {counts[-1]} known cells, X {start[0]:.2f} -> {end[0]:.2f} m, heading {angles[-1]:.1f}°, stale"
    )


def check(rows):
    # The viewer logs the new map before its reset status. Split at the last
    # stale frame of the first run so the first new map stays in run two.
    statuses = rows["/status:TextDocument:text"].to_pylist()
    resets = [
        int(text[0].splitlines()[0].split("resets ")[1]) for text in statuses if text
    ]
    require(
        resets == sorted(resets) and set(resets) == {0, 1},
        "Expected exactly one restart",
    )
    stale = [
        i
        for i, value in enumerate(statuses)
        if value and "resets 0" in value[0] and "Pose: STALE" in value[0]
    ]
    require(stale, "No pause before restart")
    cut = stale[-1] + 1
    check_run(rows.slice(0, cut), 0)
    check_run(rows.slice(cut), 1)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "mapping.rrd"
        record(path)
        check(read_recording(path))
        print("Replay restarted and all launcher processes exited.")
