"""Run from the checkout root. See scripts/manual_mapping.md."""

import argparse
import json
import socket
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def supervise(commands):
    children = []
    stopped = None

    def stop(signum, frame):
        nonlocal stopped
        stopped = signum

    previous = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        for command in commands:
            children.append(
                subprocess.Popen(
                    command, cwd=ROOT, stdin=subprocess.DEVNULL, start_new_session=True
                )
            )
        while not stopped:
            codes = [child.poll() for child in children]
            if any(code is not None for code in codes):
                return next((code for code in codes if code), 0)
            time.sleep(0.05)
        return 128 + stopped
    finally:
        for child in children:
            if child.poll() is None:
                # The native viewer handles Ctrl+C by flushing its recording.
                child.send_signal(
                    signal.SIGINT if "--rerun" in child.args else signal.SIGTERM
                )
        for child in children:
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        for s, handler in previous.items():
            signal.signal(s, handler)


def local_router(endpoint):
    import zenoh

    config = zenoh.Config()
    config.insert_json5("mode", '"router"')
    config.insert_json5("listen/endpoints", json.dumps([endpoint]))
    config.insert_json5("scouting/multicast/enabled", "false")
    return zenoh.open(config)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", nargs="?", default="replay", choices=["replay", "desktop", "firefly"]
    )
    parser.add_argument(
        "--floor-m", type=float, help="Measured local floor Z for desktop"
    )
    parser.add_argument(
        "--seconds", type=int, help="Firefly capture duration (default 60)"
    )
    parser.add_argument(
        "--calibration",
        type=Path,
        metavar="PATH",
        help="Firefly capture profile or desktop CAM_B heading profile",
    )
    viewer = parser.add_mutually_exclusive_group()
    viewer.add_argument(
        "--matplotlib", action="store_true", help="Use the 2D plot instead of Rerun"
    )
    viewer.add_argument(
        "--save-rrd", type=Path, help="Record to a new file without opening Rerun"
    )
    parser.add_argument(
        "--trail", action="store_true", help="Show pose history in Rerun"
    )
    parser.add_argument(
        "--inject-delayed",
        action="store_true",
        help="Test replay with late pose and depth pairs",
    )
    args = parser.parse_args(argv)
    if args.inject_delayed and args.mode != "replay":
        parser.error("--inject-delayed requires replay")
    calibration = []
    if args.calibration is not None:
        if args.mode == "replay":
            parser.error("--calibration cannot be used with replay")
        if args.mode == "desktop" and not args.calibration.is_file():
            parser.error(f"Missing desktop calibration file: {args.calibration}")
        calibration = ["--calibration", str(args.calibration.absolute())]
    if args.trail and args.matplotlib:
        parser.error("--trail is for Rerun. Matplotlib already shows pose history.")
    if args.mode == "firefly" and (args.matplotlib or args.save_rrd or args.trail):
        parser.error("viewer options require desktop or replay mode")
    if args.save_rrd and args.save_rrd.exists():
        parser.error("choose a new recording path")
    if args.mode == "desktop":
        if args.floor_m is None or not math.isfinite(args.floor_m):
            parser.error("desktop requires a finite --floor-m")
    elif args.floor_m is not None:
        parser.error("--floor-m is only for desktop")
    if args.mode == "firefly":
        if args.seconds is not None and args.seconds <= 0:
            parser.error("--seconds must be positive")
        os.chdir(ROOT / "third_party/open_vins")
        output = Path(tempfile.mkdtemp(prefix="mapping-")) / "poses.csv"
        print(f"Writing {output}", flush=True)
        return os.execv(
            sys.executable,
            [
                sys.executable,
                "oak_live.py",
                "--zenoh",
                "--metric-depth",
                "--seconds",
                str(args.seconds or 60),
                "--output",
                str(output),
                *calibration,
            ],
        )
    if args.seconds is not None:
        parser.error("--seconds is only for firefly")
    floor = 0.0 if args.mode == "replay" else args.floor_m
    commands = [
        [sys.executable, "-m", "mapping.live", "--floor-m", str(floor)],
        [
            sys.executable,
            "apps/pose_viewer/viewer.py",
            "--zenoh",
            "--map",
            *calibration,
        ],
    ]
    if args.mode == "desktop":
        for command in commands:
            command.append("--confirm-run")
    if not args.matplotlib:
        commands[1].extend(["--rerun", "--depth"])
        if args.trail:
            commands[1].append("--trail")
        if args.save_rrd:
            commands[1].extend(["--save-rrd", str(args.save_rrd.absolute())])
    if args.mode == "replay":
        commands.append([sys.executable, "scripts/mapping_replay.py"])
        if args.inject_delayed:
            commands[-1].append("--inject-delayed")
        # Zenoh does not expose the selected port when listening on port zero.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            endpoint = f"tcp/127.0.0.1:{sock.getsockname()[1]}"
        with local_router(endpoint):
            return supervise([c + ["--connect", endpoint] for c in commands])
    return supervise(commands)


if __name__ == "__main__":
    sys.exit(main())
