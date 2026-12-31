"""Run from the repository root after an exclusive Firefly reservation."""

import datetime
import hashlib
import json
import pathlib
import re
import shlex
import subprocess
import sys

BOARD = "homebot-firefly"
OPTIONS = ["-F", "config/firefly.ssh"]
BINARY = "bazel-bin/mechanism/common/ipc_benchmark/ipc_benchmark"
CASES = [
    ("wheel", "--payload", "wheel", 50, 500),
    ("rgb", "--bytes", "384000", 15, 150),
    ("depth", "--bytes", "614400", 10, 100),
]


def remote(command, check=True):
    return subprocess.run(
        ["ssh", *OPTIONS, BOARD, "cd ~/homebot && " + command],
        capture_output=True,
        text=True,
        check=check,
    )


def timestamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def collect(output):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    digest = hashlib.sha256(pathlib.Path(BINARY).read_bytes()).hexdigest()
    board = remote("hostname && uname -m").stdout.splitlines()
    if len(board) != 2 or board[1] != "aarch64":
        raise RuntimeError(board)
    directory = remote("mktemp -d /tmp/ipc.XXXXXXXX").stdout.strip()
    if not re.fullmatch(r"/tmp/ipc\.[a-zA-Z0-9]{8}", directory):
        raise RuntimeError(directory)
    binary = directory + "/ipc_benchmark"
    try:
        subprocess.run(["scp", *OPTIONS, BINARY, BOARD + ":" + binary], check=True)
        for trial in range(1, 4):
            for kind, flag, value, hz, count in CASES:
                command = shlex.join(
                    [
                        binary,
                        "--transport",
                        "zeromq",
                        flag,
                        value,
                        "--hz",
                        str(hz),
                        "--count",
                        str(count),
                        "--cpu",
                        "process",
                    ]
                )
                start = timestamp()
                result = remote(command, check=False)
                row = dict(
                    board=board[0],
                    arch=board[1],
                    revision=revision,
                    sha256=digest,
                    run=f"{directory}/{trial}/{kind}",
                    kind=kind,
                    command=command,
                    start=start,
                    finish=timestamp(),
                    status=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                )
                print(json.dumps(row), file=output, flush=True)
                print(row["run"], result.returncode, flush=True)
                result.check_returncode()
                json.loads(result.stdout)
                json.loads(result.stderr)
    finally:
        remote(f"rm -f {binary} && rmdir {directory}")


if __name__ == "__main__":
    with open(sys.argv[1], "x", encoding="utf-8") as stream:
        collect(stream)
