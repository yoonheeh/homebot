"""Record and export private OAK-D runs without importing DepthAI offline."""

import argparse
import hashlib
import json
import shutil
import tempfile
import uuid
from collections import deque
from pathlib import Path
from queue import Full, Queue
from threading import Thread

import cv2
import numpy as np

if __package__:
    from . import calibration
else:
    import calibration


def space(root):
    if shutil.disk_usage(root).free < 64 * 1024**2:
        raise OSError("Less than 64 MiB free for dataset")


def encode(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True) + "\n").encode()


class Writer:
    def __init__(self, root, **links):
        self.root = root
        self.info = {
            "version": 1,
            "status": "partial",
            "run": uuid.uuid4().hex,
            "links": links,
        }
        self.queue = Queue(128)
        self.thread = Thread(target=self.write)
        self.error = None
        self.digest = hashlib.sha256()

    def manifest(self):
        temp = self.root / "manifest.tmp"
        temp.write_bytes(encode(self.info))
        temp.replace(self.root / "manifest.json")

    def __enter__(self):
        self.root.mkdir(mode=0o700)
        self.manifest()
        (self.root / ".gitignore").write_text("*\n")
        space(self.root)
        self.thread.start()
        return self

    def event(self, kind, *fields, images=()):
        if self.error:
            raise self.error
        try:
            self.queue.put_nowait((encode([kind, *fields]), images))
        except Full:
            raise RuntimeError("Dataset queue full, recording incomplete") from None

    def write(self):
        try:
            with (self.root / "samples").open("xb") as output:
                while (item := self.queue.get()) is not None:
                    header, images = item
                    if images:
                        space(self.root)
                    for part in (header, *images):
                        output.write(part)
                        self.digest.update(part)
        except Exception as error:  # noqa: BLE001 - propagate worker failures on the capture thread
            self.error = error

    def __exit__(self, exc, value, traceback):
        while self.thread.is_alive():
            try:
                self.queue.put(None, timeout=0.1)
                break
            except Full:
                continue
        self.thread.join()
        if exc is None:
            if self.error:
                raise self.error
            self.info.update(status="complete", sha256=self.digest.hexdigest())
            self.info["manifest_sha256"] = hashlib.sha256(encode(self.info)).hexdigest()
            self.manifest()


def events(root, info):
    digest = hashlib.sha256()
    with (root / "samples").open("rb") as source:
        for line in source:
            digest.update(line)
            kind, *fields = json.loads(line)
            pair = None
            if kind == "pair":
                pair = source.read(calibration.PAIR)
                if len(pair) != calibration.PAIR:
                    raise ValueError("Truncated stereo pair")
                digest.update(pair)
            yield kind, fields, pair
    if digest.hexdigest() != info["sha256"]:
        raise ValueError("Corrupt samples")


def validate(root):
    info = json.loads((root / "manifest.json").read_bytes())
    if info.get("version") != 1 or info.get("status") != "complete":
        raise ValueError("Unsupported or partial dataset")
    if info.pop("manifest_sha256", None) != hashlib.sha256(encode(info)).hexdigest():
        raise ValueError("Corrupt manifest")
    last = {}
    emitted = consumed = samples = 0
    stamps = set()
    used = set()
    depth = set()
    for kind, fields, pair in events(root, info):
        if kind in ("pair", "imu"):
            for i in (0, 2):
                t, seq = fields[i : i + 2]
                old, previous = last.get((kind, i), (-1, -1))
                if not (old < t and previous < seq and np.isfinite(t)):
                    raise ValueError("Invalid time or sequence")
                last[kind, i] = t, seq
            if kind == "imu" and (
                fields[0] != fields[2]
                or len(fields) != 10
                or not np.isfinite(fields).all()
            ):
                raise ValueError("Invalid BMI270 sample")
            if kind == "imu":
                samples += 1
            if kind == "pair":
                stamps.add(fields[0])
                if (
                    len(fields) != 6
                    or not np.isfinite(fields).all()
                    or fields[4] > samples
                    or abs(fields[0] - fields[2]) > 0.001
                    or consumed >= fields[4]
                ):
                    raise ValueError("Invalid pair or IMU index")
                consumed = fields[4]
        elif kind == "emit":
            if fields[0] not in stamps or fields[0] in used:
                raise ValueError("Invalid emitted timestamp")
            used.add(fields[0])
            emitted += 1
        elif kind == "depth":
            if (
                fields[0] not in stamps
                or fields[0] in depth
                or fields[1] not in ("busy", "throttled", "published")
            ):
                raise ValueError("Invalid depth selection")
            depth.add(fields[0])
        else:
            raise ValueError("Unknown record")
    if (
        not emitted
        or emitted != info["emitted"]
        or samples != info["streams"]["gyro"]["count"]
        or not depth.issubset(used)
        or (info["links"].get("stream_id") and used != depth)
    ):
        raise ValueError("Missing measurements")
    info["clipped_pairs"] = len(stamps - used)
    return info


def export(root, output, profile=None):
    info = validate(root)
    selected = info["profile"] if profile is None else profile
    maps = []
    pending = deque()
    count = 0
    # A batch can arrive well before its readings enter the stream. Only
    # replay the prefix consumed through the first IMU tick after each pair.
    with tempfile.TemporaryFile() as raw:
        for k, d, transform in info["original"]:
            k = np.array(k)
            calibration.line(
                raw, k[0, 0], k[1, 1], k[0, 2], k[1, 2], *np.array(transform).flat
            )
            maps.append(
                cv2.initUndistortRectifyMap(
                    k, np.array(d), None, k, (640, 400), cv2.CV_16SC2
                )
            )
        for kind, fields, pair in events(root, info):
            if kind == "imu":
                pending.append((fields[0], *fields[4:]))
            if kind == "pair":
                while count < fields[4]:
                    calibration.line(raw, "I", *pending.popleft())
                    count += 1
                calibration.line(raw, "F", fields[0])
                for image, m in zip(
                    np.frombuffer(pair, np.uint8).reshape(2, 400, 640), maps
                ):
                    raw.write(cv2.remap(image, *m, cv2.INTER_LINEAR).tobytes())
        calibration.line(raw, "E")
        raw.seek(0)
        if selected is None:
            shutil.copyfileobj(raw, output)
        else:
            calibration.replay(raw, output, selected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("validate").add_argument("root", type=Path)
    cmd = commands.add_parser("export")
    cmd.add_argument("root", type=Path)
    cmd.add_argument("file", type=Path)
    cmd.add_argument("--profile", type=Path)
    args = parser.parse_args()
    if args.command == "validate":
        print(json.dumps(validate(args.root), indent=2))
    else:
        with args.file.open("xb") as output:
            export(
                args.root,
                output,
                json.loads(args.profile.read_text()) if args.profile else None,
            )
