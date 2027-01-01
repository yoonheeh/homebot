"""Run the live estimator and mapper offline on one validated OAK-D recording."""

import argparse
import csv
import itertools
import json
import math
import subprocess
import tempfile
import time
from pathlib import Path

import metric_depth
import numpy as np
import pose_stream

from infrastructure.tools.calibration.oakd import dataset


def read_poses(source, run_id):
    rows = csv.reader(source)
    if next(rows, None) != pose_stream.HEADER:
        raise ValueError("Unexpected OpenVINS header")
    poses = {}
    previous = -math.inf
    for i, row in enumerate(rows):
        pose = pose_stream.pose(row, run_id, i, "replay")
        t = pose["device_s"]
        if not math.isfinite(t) or t <= previous:
            raise ValueError("Expected strictly increasing finite pose timestamps")
        poses[t] = pose
        previous = t
    return poses


def pose_timing(poses, first_pair):
    """Measure both startup delays from the same left exposure."""
    first = next(iter(poses), None)
    ready = next((t - first_pair for t, p in poses.items() if p["initialized"]), None)
    return {
        "first_pose_s": first - first_pair if first is not None else None,
        "first_visual_ready_s": ready,
        "init_s": ready,
    }


def grid_gaps(first, last, updates):
    """Return time before the first grid and later time past viewer.TIMEOUT."""
    if not updates:
        return last - first, 0.0
    stale = sum(max(0, b - a - 0.5) for a, b in itertools.pairwise([*updates, last]))
    return updates[0] - first, stale


def run(args):
    from mapping.live import DEPTH, POSE, Mapper

    start = time.monotonic()
    info = dataset.validate(args.root)
    args.output.mkdir(mode=0o700)
    path = args.output / "poses.csv"
    with tempfile.TemporaryFile() as stream:
        dataset.export(args.root, stream)
        stream.seek(0)
        estimator_start = time.monotonic()
        result = subprocess.run([args.live, path], stdin=stream, check=False)
    estimator_s = time.monotonic() - estimator_start
    with path.open() as source:
        poses = read_poses(source, info["run"])
    initialized = {t: p for t, p in poses.items() if p["initialized"]}
    if args.rrd:
        import rerun as rr

        rr.init("oakd_offline")
        rr.save(str(args.output / "mapping.rrd"))
    mapper = Mapper(args.floor_m, args.resolution)
    cameras = [
        (np.array(k), np.array(d), np.array(t))
        for (k, d, _), t in zip(info["original"], info["active_imu_to_camera"])
    ]
    stereo = metric_depth.Stereo(cameras, np.array(info["active_stereo"]))
    pairs = depths = 0
    first = None
    updates = []
    for kind, fields, pair in dataset.events(args.root, info):
        if kind != "pair":
            continue
        t = fields[0]
        if first is None:
            first = t
        last = t
        pairs += 1
        if t not in poses:
            continue
        images = np.frombuffer(pair, np.uint8).reshape(2, 400, 640)
        z = stereo.compute(*images)
        raw = metric_depth.encode(
            info["run"], depths, t, stereo.intrinsics, stereo.transform, z
        )
        depths += 1
        grid = None
        if t in initialized:
            mapper.receive(POSE, json.dumps(poses[t]).encode(), t)
            grid = mapper.receive(DEPTH, raw, t)
        if grid:
            updates.append(t)
        if args.rrd:
            rr.set_time("device_s", duration=t)
            rr.log("position", rr.Points3D([poses[t]["position_m"]]))
            rr.log("depth", rr.DepthImage(z, meter=1))
            if grid:
                rr.log("grid", rr.Image(mapper.cells.copy() * 120))
    if args.rrd:
        rr.disconnect()
    if depths != len(poses):
        raise ValueError("Pose timestamps do not match original pairs")
    positions = [p["position_m"] for p in initialized.values()]
    startup, stale = grid_gaps(first, last, updates)
    summary = {
        "run": info["run"],
        "samples_sha256": info["sha256"],
        "resolution_m": args.resolution,
        "floor_m": args.floor_m,
        "estimator_exit": result.returncode,
        "pairs": pairs,
        "emitted": info["emitted"],
        "poses": len(poses),
        "depths": depths,
        "grids": len(updates),
        "initialized": len(initialized),
        **pose_timing(poses, first),
        "grid_startup_missing_s": startup,
        "grid_stale_after_startup_s": stale,
        "duration_s": last - first,
        "estimator_s": estimator_s,
        "rrd": "mapping.rrd" if args.rrd else None,
        "max_step_m": max(
            (math.dist(a, b) for a, b in itertools.pairwise(positions)), default=None
        ),
        "delta_z_m": positions[-1][2] - positions[0][2] if positions else None,
        "elapsed_s": time.monotonic() - start,
    }
    report = json.dumps(summary, indent=2, allow_nan=False)
    print(report)
    (args.output / "metrics.json").write_text(report + "\n")
    result.check_returncode()
    if not updates:
        raise SystemExit("No grid coverage")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", required=True)
    parser.add_argument("--floor-m", type=float, required=True)
    parser.add_argument("--resolution", type=float, choices=(0.1, 0.25), default=0.1)
    parser.add_argument("--rrd", action="store_true")
    run(parser.parse_args())
