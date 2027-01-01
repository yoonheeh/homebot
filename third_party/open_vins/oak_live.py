"""Stream OAK-D Lite measurements to the OpenVINS live executable."""

import argparse
import subprocess
import sys
import uuid
from contextlib import nullcontext
from functools import partial
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--output", default="poses.csv")
    parser.add_argument(
        "--motion", type=Path, help="Write per-frame optical flow and gyro peaks"
    )
    parser.add_argument("--stop-file", type=Path, help="Finish when this file appears")
    parser.add_argument("--zenoh", action="store_true", help="Publish live poses")
    parser.add_argument("--metric-depth", action="store_true")
    parser.add_argument("--connect")
    parser.add_argument(
        "--calibration", type=Path, help="Apply an OAK-D JSON calibration profile"
    )
    args = parser.parse_args()
    if (args.metric_depth or args.connect) and not args.zenoh:
        parser.error("--metric-depth and --connect require --zenoh")
    if Path(__file__).with_name("capture.py").is_file():
        # Standalone deployment copies capture.py alongside this script.
        from capture import Profile, capture, dai
    else:
        root = Path(__file__).resolve().parent.parent.parent
        if not (root / "infrastructure/tools/calibration/oakd/capture.py").is_file():
            parser.error("Copy capture.py alongside oak_live.py")
        sys.path.insert(0, str(root))
        from infrastructure.tools.calibration.oakd.capture import Profile, capture, dai

    if args.calibration:
        try:
            profile = Profile(args.calibration)
        except (OSError, ValueError, TypeError, OverflowError) as error:
            parser.error(f"Invalid calibration {args.calibration}: {error}")
        if args.calibration.resolve() == Path(args.output).resolve():
            parser.error("Use separate files for calibration and poses")
        capture = partial(capture, profile=profile)
    if args.stop_file and args.stop_file.exists():
        parser.error("Stop file already exists")
    if args.motion and args.motion.resolve() == Path(args.output).resolve():
        parser.error("Use separate files for poses and motion")
    command = ["./live", args.output]
    if args.zenoh:
        import pose_stream

        generation = pose_stream.next_generation()
        command = [
            sys.executable,
            str(Path(__file__).with_name("pose_stream.py")),
            "live",
            args.output,
            "--generation",
            str(generation),
        ]
        if args.connect:
            command.extend(["--connect", args.connect])
        if args.metric_depth:
            import metric_depth

            stream_id = uuid.uuid4().hex
            command.extend(["--stream-id", stream_id])
    recording = nullcontext()
    if args.dataset:
        if Path(__file__).with_name("capture.py").is_file():
            from dataset import Writer
        else:
            from infrastructure.tools.calibration.oakd.dataset import Writer
        recording = Writer(
            args.dataset,
            poses=str(Path(args.output).resolve()),
            motion=str(args.motion.resolve()) if args.motion else None,
            stream_id=stream_id if args.metric_depth else None,
        )
    with (
        recording as writer,
        args.motion.open("x") if args.motion else nullcontext() as motion,
        subprocess.Popen(command, stdin=subprocess.PIPE) as process,
        dai.Pipeline() as pipeline,
    ):
        if writer:
            capture = partial(capture, dataset=writer)
        inputs = (pipeline, process.stdin, args.seconds, motion, args.stop_file)
        if args.metric_depth:
            metric_depth.capture_with_depth(
                capture, stream_id, args.connect, *inputs, generation=generation
            )
        else:
            capture(*inputs)
    raise SystemExit(process.returncode)
