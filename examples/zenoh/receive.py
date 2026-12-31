"""Receive and check one synthetic Zenoh sample on Firefly."""

import argparse
import json
import os
from pathlib import Path
import queue
import re
import stat
import sys


def matches(stream, data):
    if stream == "wheel":
        return data == b'{"v_left": 1.000000, "v_right": 2.000000}'
    if stream == "rgb":
        return data == bytes(range(256)) * (384000 // 256)
    if stream == "depth":
        return data == bytes(reversed(range(256))) * (614400 // 256)
    raise ValueError(stream)


def socket_directory():
    root = os.environ.get("TMPDIR", "")
    if not re.fullmatch(r"/tmp/z41\.[a-zA-Z0-9]+", root):
        raise ValueError("Set TMPDIR to a fresh private directory under /tmp")
    info = os.lstat(root)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("TMPDIR must be a private directory owned by this user")
    directory = Path(root) / f"homebot-zenoh-{os.geteuid()}"
    directory.mkdir(mode=0o700)
    return directory


def receive(stream):
    import zenoh

    directory = socket_directory()
    key = f"homebot/examples/fixtures/{stream}"
    config = zenoh.Config.from_json5(
        json.dumps(
            {
                "mode": "peer",
                "listen": {"endpoints": [f"unixsock-stream/{directory}/sample.sock"]},
                "scouting": {
                    "multicast": {"enabled": False},
                    "gossip": {"enabled": False},
                },
                "transport": {
                    "link": {"protocols": ["unixsock-stream"]},
                    "shared_memory": {"enabled": False},
                },
            }
        )
    )
    samples = queue.Queue()
    with zenoh.open(config) as session:
        with session.declare_subscriber(key, samples.put):
            print(f"Ready {key}", flush=True)
            return bytes(samples.get(timeout=20).payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stream", choices=("wheel", "rgb", "depth"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        data = receive(args.stream)
    except queue.Empty:
        print("No publisher sample within 20 seconds", file=sys.stderr)
        return 1
    with args.output.open("xb") as output:
        output.write(data)
    if not matches(args.stream, data):
        print(f"Rejected {args.stream} {len(data)} bytes", file=sys.stderr)
        return 1
    print(f"Received {args.stream} {len(data)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
