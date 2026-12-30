#!/usr/bin/env bash
set -eu
python3 - "$1" <<'PY'
import glob
import json
import os
import socket
import subprocess
import sys

initial = set(glob.glob("/dev/shm/*.zenoh"))
assert not initial, "requires an isolated board with no Zenoh segments"
# Refuse an occupied loopback address without dialing the existing listener.
with socket.socket() as guard:
    guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    guard.bind(("127.0.0.1", 27391))
    guard.listen()
    blocked = subprocess.run(["timeout", "-k", "2", "8", sys.argv[1], "--transport", "zenoh_tcp", "--payload", "wheel",
                              "--hz", "50", "--count", "1"], capture_output=True)
    assert blocked.returncode == 1 and not blocked.stdout, blocked
    guard.setblocking(False)
    try:
        guard.accept()
    except BlockingIOError:
        pass
    else:
        raise AssertionError("contacted unrelated listener")

for mode in ["zenoh_uds", "zenoh_tcp", "zenoh_shm"]:
    for args, size in [(("--payload", "wheel"), 41), (("--bytes", "384000"), 384000),
                       (("--bytes", "614400"), 614400)]:
        # GNU timeout signals the entire benchmark process group.
        try:
            run = subprocess.run(["timeout", "-k", "2", "15", sys.argv[1],
                                  "--transport", mode, *args, "--hz", "10",
                                  "--count", "3", "--cpu", "process"],
                                 capture_output=True, env=dict(os.environ, IPC_CHECK_BYTES="1"))
        finally:
            if mode == "zenoh_shm":
                subprocess.run([sys.argv[1], "--cleanup-zenoh-shm"], check=True, timeout=8)
                assert not glob.glob("/dev/shm/*.zenoh")
        assert run.returncode == 0, run.stderr
        row = json.loads(run.stdout)
        assert row["transport"] == mode and row["payload_bytes"] == size
        assert row["received"] == row["sent"] == 3
        assert not glob.glob(f"/tmp/homebot.{row['sender_pid']}.*")
        path, cpu = map(json.loads, run.stderr.splitlines())
        assert cpu["sender_cpu_ns"] > 0 and cpu["receiver_cpu_ns"] > 0
        assert path["checked"] == path["shm"] + path["socket"] == 3
        assert path["negotiated_shm"] == (mode == "zenoh_shm"), path
        if mode == "zenoh_shm":
            assert len(path["socket_ids"]) == path["socket"]
        if mode != "zenoh_shm" or size < 4096:
            assert path["shm"] == 0
        else:
            # Automatic pool creation can send initial frames over TCP.
            assert path["shm"] > 0, path
        prefix = "unixsock-stream/" if mode == "zenoh_uds" else "tcp/127.0.0.1:"
        assert all(path[k].startswith(prefix) for k in ["src", "dst"]), path
        assert set(glob.glob("/dev/shm/*.zenoh")) == initial
        print(mode, size, path)
PY
