"""Compare IMU poses at recorded left exposures, offline."""

import argparse
import csv
import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from replay import calibration, numbers, records

POSE = "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized"
STOP = "device_s,x_m,y_m,z_m,heading_deg,bound_m,bound_deg"


def rows(path, header):
    result = {}
    with path.open() as source:
        reader = csv.reader(source)
        columns = header.split(",")
        if next(reader, None) != columns:
            raise ValueError(f"Expected {header}")
        last = -math.inf
        for row in reader:
            t, *values = numbers(row, len(columns))
            if t <= last:
                raise ValueError("Non-increasing CSV times")
            last = t
            result[t] = np.array(values)
    return result


def yaw(q, axis):
    # Rotate the measured IMU direction into the local Z-up frame.
    v = q[:3]
    x, y, _ = axis + 2 * np.cross(v, np.cross(v, axis) + q[3] * axis)
    if math.hypot(x, y) < 0.1:
        raise ValueError("Survey direction nearly vertical")
    return math.degrees(math.atan2(y, x))


def survey(poses, stops, axis):
    start = next(iter(stops))
    if start not in poses:
        return {"unavailable": "missing initialized origin"}
    base = poses[start]
    initial = yaw(base[3:7], axis)
    angle = math.radians(stops[start][3] - initial)
    c, s = math.cos(angle), math.sin(angle)
    rotate = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    results = []
    for t, ref in stops.items():
        item = {"device_s": t, "bound_m": ref[4], "bound_deg": ref[5]}
        results.append(item)
        if t not in poses:
            item["unavailable"] = "missing initialized pose"
            continue
        pose = poses[t]
        delta = rotate @ (pose[:3] - base[:3])
        expected = ref[:3] - stops[start][:3]
        turn = math.remainder(yaw(pose[3:7], axis) - initial, 360)
        error = math.dist(delta, expected)
        item.update(
            turn_deg=turn,
            turn_error_deg=math.remainder(turn - (ref[3] - stops[start][3]), 360),
            displacement_m=delta.tolist(),
            translation_error_m=error,
        )
        if t != start and not expected.any():
            item["return_error_m"] = error
    return results


def measure(frames, raw, jump, still=None, stops=None, axis=None):
    if raw.keys() - set(frames):
        raise ValueError("Pose outside capture exposure times")
    poses = {}
    for t, p in raw.items():
        if p[7] not in (0, 1) or abs(math.hypot(*p[3:7]) - 1) > 1e-5:
            raise ValueError("Invalid pose")
        if p[7]:
            poses[t] = p
    jumps = []
    gaps = []
    previous = None
    for t in frames:
        if t not in poses:
            if previous is not None or not gaps:
                gaps.append([t, t])
            gaps[-1][1] = t
            previous = None
            continue
        if previous is not None:
            distance = math.dist(previous, poses[t][:3])
            if distance > jump:
                jumps.append([t, distance])
        previous = poses[t][:3]
    leading = frames.index(next(iter(raw))) if raw else len(frames)
    stats = {
        "before_first_row": leading,
        "missing_after_first_row": len(frames) - len(raw) - leading,
        "uninitialized": len(raw) - len(poses),
        "initialized": len(poses),
        "gap_ranges_s": gaps,
        "jumps_s_m": jumps,
        "stationary_max_m": None,
    }
    if still:
        points = [p[:3] for t, p in poses.items() if still[0] <= t <= still[1]]
        stats["stationary_samples"] = len(points)
        if len(points) >= 2:
            stats["stationary_max_m"] = max(math.dist(points[0], p) for p in points)
    if stops:
        stats["survey"] = survey(poses, stops, axis)
        if any(t in raw and t not in poses for t in stops):
            stats["provisional_survey_including_uninitialized"] = survey(
                raw, stops, axis
            )
    return stats, poses


def run(command, capture, log, timeout):
    # wait4 reports this child alone, even after a larger estimator has exited.
    with (
        capture.open("rb") as source,
        log.open("xb") as output,
        subprocess.Popen(
            command, stdin=source, stdout=output, stderr=subprocess.STDOUT
        ) as child,
    ):
        deadline = time.monotonic() + timeout
        expired = False
        while True:
            pid, status, usage = os.wait4(child.pid, os.WNOHANG)
            if pid:
                break
            if time.monotonic() > deadline:
                expired = True
                os.kill(child.pid, signal.SIGKILL)
                _, status, usage = os.wait4(child.pid, 0)
                break
            time.sleep(0.02)
        child.returncode = os.waitstatus_to_exitcode(status)
    return {
        "exit_code": child.returncode,
        "timeout": expired,
        "cpu_s": usage.ru_utime + usage.ru_stime,
        "peak_bytes": usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
    }


def save(path, frames, streams):
    import rerun as rr

    rr.init("oak_comparison")
    rr.save(str(path))
    previous = {}
    for index, t in enumerate(frames):
        rr.set_time("device_s", duration=t)
        for name, poses in streams.items():
            if t in poses:
                rr.log(name + "/imu", rr.Points3D([poses[t][:3]]))
                if name in previous:
                    rr.log(
                        f"{name}/trail/{index}",
                        rr.LineStrips3D([[previous[name], poses[t][:3]]]),
                    )
                previous[name] = poses[t][:3]
            else:
                previous.pop(name, None)
                rr.log(name + "/imu", rr.Clear(recursive=False))
    rr.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--live", type=Path)
    parser.add_argument("--probe", action="store_true")
    for kind in ("odom", "corrected"):
        parser.add_argument("--" + kind, type=Path, action="append", default=[])
    parser.add_argument("--still", type=float, nargs=2)
    parser.add_argument("--axis", type=float, nargs=3)
    parser.add_argument("--stops", type=Path)
    parser.add_argument("--jump", type=float, default=0.5)
    parser.add_argument("--rrd", action="store_true")
    args = parser.parse_args()
    if not (args.live or args.probe or args.odom or args.corrected):
        parser.error("Choose an estimator or CSV")
    if not 0 < args.jump < math.inf:
        parser.error("Expected a positive jump threshold")
    axis = None
    stops = None
    if args.stops:
        if not args.axis or not math.isclose(math.hypot(*args.axis), 1, abs_tol=1e-5):
            parser.error("Supply a measured unit --axis")
        axis = np.array(args.axis)
        stops = rows(args.stops, STOP)
        if not stops or any(min(r[4:]) < 0 for r in stops.values()):
            parser.error("Expected surveyed stops with nonnegative bounds")
    with args.capture.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        f.seek(0)
        cameras = calibration(f)
        frames = [t for t, _, pair in records(f) if pair is not None]
    if args.still and not frames[0] <= args.still[0] < args.still[1] <= frames[-1]:
        parser.error("Stationary interval outside capture or reversed")
    out = args.out
    out.mkdir()
    report = {
        "sha256": digest,
        "frames": len(frames),
        "jump_m": args.jump,
        "still_s": args.still,
        "axis": args.axis,
        "cameras": [(k, m.tolist()) for k, m in cameras],
        "runs": {},
        "metrics": {},
    }
    paths = {}
    if args.live:
        path = out / "openvins.csv"
        result = run(
            [args.live.resolve(), path],
            args.capture,
            out / "live.log",
            max(60, len(frames)),
        )
        report["runs"]["openvins"] = result
        if result["exit_code"] == 0:
            paths["odom/openvins"] = path
    if args.probe:
        for name in ("BasaltVIO", "RTABMapVIO", "RTABMapSLAM"):
            result = run(
                [sys.executable, Path(__file__).with_name("replay.py"), name],
                args.capture,
                out / (name + ".log"),
                30 + len(frames) * 0.1,
            )
            result["scope"] = (
                "unverified transforms" if name == "BasaltVIO" else "startup only"
            )
            report["runs"][name] = result
    for kind in ("odom", "corrected"):
        for i, path in enumerate(getattr(args, kind)):
            paths[f"{kind}/csv{i}"] = path
    streams = {}
    for name, path in paths.items():
        stats, streams[name] = measure(
            frames, rows(path, POSE), args.jump, args.still, stops, axis
        )
        stats["source"] = path.name
        stats["pose_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        report["metrics"][name] = stats
    (out / "report.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    if args.rrd and streams:
        save(out / "paths.rrd", frames, streams)
    if args.live and "odom/openvins" not in streams:
        sys.exit("OpenVINS failed. See live.log")


if __name__ == "__main__":
    main()
