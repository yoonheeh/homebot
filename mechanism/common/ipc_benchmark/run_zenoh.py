"""Collect separate Zenoh runs from the repository root under an exclusive claim."""

import hashlib
import json
import pathlib
import re
import shlex
import subprocess
import sys

from run_zeromq import BINARY, BOARD, CASES, OPTIONS, remote, timestamp


def require_empty_shm():
    result = remote("find /dev/shm -name '*.zenoh' -print -quit")
    if result.stdout.strip():
        raise RuntimeError(f"Zenoh segment remains: {result.stdout.strip()}")


def collect(output):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    digest = hashlib.sha256(pathlib.Path(BINARY).read_bytes()).hexdigest()
    board = remote("hostname && uname -m").stdout.splitlines()
    if board != ["firefly", "aarch64"]:
        raise RuntimeError(board)
    directory = remote("mktemp -d /tmp/ipc.XXXXXXXX").stdout.strip()
    if not re.fullmatch(r"/tmp/ipc\.[a-zA-Z0-9]{8}", directory):
        raise RuntimeError(directory)
    binary = directory + "/ipc_benchmark"
    safe_to_remove = True
    try:
        subprocess.run(["scp", *OPTIONS, BINARY, BOARD + ":" + binary], check=True)
        if remote("sha256sum " + binary).stdout.split()[0] != digest:
            raise RuntimeError("binary mismatch")
        require_empty_shm()
        for trial in range(1, 4):
            for mode in ("zenoh_uds", "zenoh_tcp", "zenoh_shm"):
                for kind, flag, value, hz, count in CASES:
                    command = shlex.join(
                        [
                            binary,
                            "--transport",
                            mode,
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
                    load = remote("cat /proc/loadavg").stdout.strip()
                    start = timestamp()
                    # Preserve the executable for recovery if SSH disconnects or cleanup fails.
                    safe_to_remove = False
                    result = remote(command, check=False)
                    if result.returncode == 255:
                        raise RuntimeError(
                            f"SSH lost, check board before removing {binary}"
                        )
                    try:
                        row = dict(
                            board=board[0],
                            arch=board[1],
                            revision=revision,
                            sha256=digest,
                            run=f"{directory}/{trial}/{mode}/{kind}",
                            kind=kind,
                            command=command,
                            start=start,
                            finish=timestamp(),
                            load=load,
                            status=result.returncode,
                            stdout=result.stdout,
                            stderr=result.stderr,
                        )
                        print(json.dumps(row), file=output, flush=True)
                        print(row["run"], result.returncode, flush=True)
                    finally:
                        if mode == "zenoh_shm":
                            remote(binary + " --cleanup-zenoh-shm")
                            require_empty_shm()
                        safe_to_remove = True
                    result.check_returncode()
                    stats = json.loads(result.stdout)
                    path, cpu = map(json.loads, result.stderr.splitlines())
                    if (
                        stats["transport"] != mode
                        or stats["sent"] != count
                        or path["shm"] + path["socket"] != stats["received"]
                        or (mode != "zenoh_shm" and path["shm"])
                        or path["checked"]
                        or min(cpu["sender_cpu_ns"], cpu["receiver_cpu_ns"]) <= 0
                    ):
                        raise RuntimeError(row)
    finally:
        if safe_to_remove:
            remote(f"rm -f {binary} && rmdir {directory}")
        else:
            print(f"Keep the board reserved and inspect {binary}", file=sys.stderr)


if __name__ == "__main__":
    with open(sys.argv[1], "x", encoding="utf-8") as stream:
        collect(stream)
