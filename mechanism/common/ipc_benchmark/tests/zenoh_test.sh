#!/usr/bin/env bash
set -eu
python3 - "$1" <<'PY'
import glob
import json
import os
import subprocess
import sys

for mode in ["zenoh_uds", "zenoh_tcp", "zenoh_shm"]:
    for args, size in [(("--payload", "wheel"), 41), (("--bytes", "384000"), 384000),
                       (("--bytes", "614400"), 614400)]:
        run = subprocess.run([sys.argv[1], "--transport", mode, *args, "--hz", "10",
                              "--count", "3", "--cpu", "process"], timeout=15,
                             capture_output=True, env=dict(os.environ, IPC_CHECK_BYTES="1"))
        assert run.returncode == 0, run.stderr
        row = json.loads(run.stdout)
        assert row["transport"] == mode and row["payload_bytes"] == size
        assert row["received"] == row["sent"] == 3
        assert not glob.glob(f"/tmp/homebot.{row['sender_pid']}.*")
        path, cpu = map(json.loads, run.stderr.splitlines())
        assert cpu["sender_cpu_ns"] > 0 and cpu["receiver_cpu_ns"] > 0
        assert path["checked"] == path["shm"] + path["socket"] == 3
        assert path["shm"] == (3 if mode == "zenoh_shm" and size > 4096 else 0)
        prefix = "unixsock-stream/" if mode == "zenoh_uds" else "tcp/127.0.0.1:"
        assert all(path[k].startswith(prefix) for k in ["src", "dst"]), path
        print(mode, size, path)
PY
