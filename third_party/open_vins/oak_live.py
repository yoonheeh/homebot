"""Stream OAK-D Lite measurements to the OpenVINS live executable."""

import argparse
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--output", default="poses.csv")
    parser.add_argument(
        "--motion", type=Path, help="Write per-frame optical flow and gyro peaks"
    )
    parser.add_argument("--stop-file", type=Path, help="Finish when this file appears")
    parser.add_argument("--zenoh", action="store_true", help="Publish live poses")
    args = parser.parse_args()
    if Path(__file__).with_name("capture.py").is_file():
        # Standalone deployment copies capture.py alongside this script.
        from capture import capture, dai
    else:
        root = Path(__file__).resolve().parent.parent.parent
        if not (root / "infrastructure/tools/calibration/oakd/capture.py").is_file():
            parser.error("Copy capture.py alongside oak_live.py")
        sys.path.insert(0, str(root))
        from infrastructure.tools.calibration.oakd.capture import capture, dai

    if args.stop_file and args.stop_file.exists():
        parser.error("Stop file already exists")
    if args.motion and args.motion.resolve() == Path(args.output).resolve():
        parser.error("Use separate files for poses and motion")
    command = ["./live", args.output]
    if args.zenoh:
        command = [
            sys.executable,
            str(Path(__file__).with_name("pose_stream.py")),
            "live",
            args.output,
        ]
    with (
        args.motion.open("x") if args.motion else nullcontext() as motion,
        subprocess.Popen(command, stdin=subprocess.PIPE) as process,
        dai.Pipeline() as pipeline,
    ):
        capture(pipeline, process.stdin, args.seconds, motion, args.stop_file)
    raise SystemExit(process.returncode)
