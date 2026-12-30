"""Run on the exclusively reserved board, from a private directory."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

MODES = {
    "zmq": ("zeromq", "zeromq"),
    "unix": ("zenoh_uds", "zenoh_uds"),
    "tcp": ("zenoh_tcp", "zenoh_shm"),
    "mixed": ("zenoh_uds", "zenoh_shm"),
}
CASES = (("wheel", 41, 50), ("rgb", 384000, 15), ("depth", 614400, 10))


def schedule():
    modes = list(MODES)
    return [mode for i in range(3) for mode in modes[i:] + modes[:i]]


def commands(binary, mode, seconds):
    result = []
    for index, (kind, size, hz) in enumerate(CASES):
        transport = MODES[mode][int(index != 0)]
        args = [
            binary,
            "--transport",
            transport,
            "--hz",
            str(hz),
            "--count",
            str(seconds * hz),
            "--cpu",
            "process",
        ]
        args += ["--payload", "wheel"] if not index else ["--bytes", str(size)]
        if transport in ("zenoh_tcp", "zenoh_shm"):
            args += ["--port", str(27391 + index)]
        result.append(args + ["--trace-dir", kind])
    return result


def network():
    # Keep the network inventory private and separate from published traces.
    cmd = """set -eo pipefail; ss -H -lntu | awk '{print $1,$2,$5,$6}' | LC_ALL=C sort; ip route show table all | sed -E 's/expires [^ ]+//g' | LC_ALL=C sort; nmcli -t -f DEVICE,TYPE,STATE device status | LC_ALL=C sort"""
    return subprocess.check_output(["bash", "-c", cmd], text=True)


def mappings(processes):
    owned = {}
    for process in processes:
        if process.poll() is not None:
            continue
        for line in Path(f"/proc/{process.pid}/maps").read_text().splitlines():
            fields = line.split()
            if fields[-1].startswith("/dev/shm/") and fields[-1].endswith(".zenoh"):
                owned[fields[-1]] = int(fields[4])
    return owned


def clean_segments(binary, owned):
    # The library checks all orphans. Refuse even one unrecognized inode.
    running = subprocess.check_output(["ps", "-eo", "comm="], text=True).splitlines()
    if any(name in ("ipc_benchmark", "zenohd") for name in running):
        raise RuntimeError("other IPC process active")
    for file in Path("/dev/shm").glob("*.zenoh"):
        if owned.get(str(file)) != file.stat().st_ino:
            raise RuntimeError("unverified Zenoh segment")
    subprocess.run([binary, "--cleanup-zenoh-shm"], check=True)


def load():
    return [time.clock_gettime_ns(time.CLOCK_MONOTONIC), list(os.getloadavg())]


def trial(binary, mode, root, seconds, snapshot=False):
    args = commands(binary, mode, seconds)
    folders = [root / kind for kind, _, _ in CASES]
    processes = []
    samples = []
    owned = {}
    if (root / "start").exists():
        raise RuntimeError("refusing to reuse trial")
    (root / "commands.json").write_text(json.dumps(args))
    with ExitStack() as stack:
        try:
            for cmd, folder in zip(args, folders):
                folder.mkdir(mode=0o700)
                processes.append(
                    subprocess.Popen(
                        cmd,
                        cwd=root,
                        stdin=subprocess.DEVNULL,
                        stdout=stack.enter_context((folder / "stdout").open("x")),
                        stderr=stack.enter_context((folder / "stderr").open("x")),
                    )
                )
            deadline = time.monotonic() + 15
            while not all(
                (f / name).exists()
                for f in folders
                for name in ["ready", "receiver-ready"]
            ):
                if (
                    any(p.poll() is not None for p in processes)
                    or time.monotonic() > deadline
                ):
                    raise RuntimeError(
                        f"pair setup failed, inspect {root}: {[(f / 'stderr').read_text() for f in folders]}"
                    )
                time.sleep(0.01)
            samples.append(load())
            start = time.clock_gettime_ns(time.CLOCK_MONOTONIC) + 500000000
            (root / "pending").write_text(str(start))
            (root / "pending").rename(root / "start")
            net = None
            while any(p.poll() is None for p in processes):
                if (
                    any(p.poll() not in (None, 0) for p in processes)
                    or time.monotonic() > deadline + seconds
                ):
                    raise RuntimeError(f"trial failed, inspect {root}")
                if time.clock_gettime_ns(time.CLOCK_MONOTONIC) >= start:
                    samples.append(load())
                    if snapshot and net is None and samples[-1][0] - start >= 500000000:
                        if mode in ("tcp", "mixed"):
                            owned = mappings(processes)
                        net = network()
                        (root / "during.txt").write_text(net)
                time.sleep(0.25 if seconds < 5 else 1)
        finally:
            # A live peer owns its own shutdown. Never run global SHM cleanup after failure.
            for p in processes:
                if p.poll() is None:
                    try:
                        p.wait(timeout=seconds + 15)
                    except subprocess.TimeoutExpired:
                        p.terminate()
                        p.wait(timeout=5)
            (root / "status.json").write_text(
                json.dumps(
                    dict(
                        load=samples,
                        status=[p.returncode for p in processes],
                        owned=owned,
                    )
                )
            )
    if any(p.returncode for p in processes):
        raise RuntimeError(
            f"pair exited with failure, inspect {root}: {[(f / 'stderr').read_text() for f in folders]}"
        )
    streams = []
    for folder, cmd, p in zip(folders, args, processes):

        def read(name):
            return json.loads((folder / name).read_text())

        stderr = (folder / "stderr").read_text().splitlines()
        cpu = json.loads(stderr[-1])
        streams.append(
            dict(
                **read("sender.json"),
                kind=folder.name,
                command=cmd,
                sender=p.pid,
                status=p.returncode,
                ready=read("ready"),
                peer=read("receiver-ready"),
                receive=read("receiver.json"),
                summary=read("stdout"),
                cpu=cpu,
                path=json.loads(stderr[-2]) if mode != "zmq" else None,
                stderr=stderr,
            )
        )
    return dict(mode=mode, streams=streams, load=samples, owned=owned, start=start)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("revision")
    parser.add_argument("sha256")
    args = parser.parse_args()
    os.umask(0o077)
    binary = Path("ipc_benchmark").resolve()
    board = platform.node(), platform.machine()
    if (
        board != ("firefly", "aarch64")
        or hashlib.sha256(binary.read_bytes()).hexdigest() != args.sha256
    ):
        raise RuntimeError("board or binary mismatch")
    for n, mode in enumerate(list(MODES) if args.smoke else schedule()):
        if list(Path("/dev/shm").glob("*.zenoh")):
            raise RuntimeError("existing Zenoh segments")
        root = Path(f"{n:02d}-{mode}")
        root.mkdir()
        meta = dict(
            board=board,
            revision=args.revision,
            kernel=platform.release(),
            os=Path("/etc/os-release").read_text().splitlines()[0],
            sha256=args.sha256,
            trial=root.name,
            utc_ns=time.time_ns(),
            smoke=args.smoke,
        )
        (root / "metadata.json").write_text(json.dumps(meta))
        (root / "before.txt").write_text(network())
        result = trial(str(binary), mode, root, 2 if args.smoke else 300, True)
        # Successful parent exit means waitpid has reaped the receiver.
        if mode in ("tcp", "mixed"):
            clean_segments(str(binary), result["owned"])
        (root / "after.txt").write_text(network())
        meta["segments"] = [p.name for p in Path("/dev/shm").glob("*.zenoh")]
        (root / "trial.json").write_text(
            json.dumps(dict(**meta, **result), separators=(",", ":"))
        )
        if meta["segments"]:
            raise RuntimeError("residual shared memory")
        print(root, flush=True)


if __name__ == "__main__":
    main()
