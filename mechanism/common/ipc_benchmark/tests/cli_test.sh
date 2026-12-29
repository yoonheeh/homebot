#!/usr/bin/env bash
set -eu
python3 - "$1" <<'PY'
import glob, json, subprocess, sys

def run(*args):
    return subprocess.run([sys.argv[1], *args], capture_output=True, timeout=8)

for args in ["64 100 3", "--transport unix_stream --bytes 64 --hz 100 --count 3",
             "--count 3 --hz 100 --bytes 64"]:
    result = run(*args.split())
    result.check_returncode()
    row = json.loads(result.stdout)
    assert row["transport"] == "unix_stream"
    assert (row["payload_bytes"], row["rate_hz"], row["sent"]) == (64, 100, 3)
    assert row["received"] == 3 and row["sender_pid"] != row["receiver_pid"]

for args in ["", "64 0 3", "-1 10 3", "64 100 3 --count 2", "--bytes 64 --hz 10",
             "--bytes 64 --bytes 32 --hz 10 --count 2", "--bytes 64 --hz 10 --count 1 --transport pipe",
             "--bytes 64 --hz 10 --count 2 --bad flag"]:
    result = run(*args.split())
    assert result.returncode == 1 and not result.stdout, args

for payload, size in [("--payload wheel", len(b'{"v_left": 1.000000, "v_right": 2.000000}')),
                      ("--bytes 384000", 384000), ("--bytes 614400", 614400)]:
    result = run("--transport", "zeromq", *payload.split(), "--hz", "50", "--count", "3", "--cpu", "process")
    result.check_returncode()
    row = json.loads(result.stdout)
    assert row["transport"] == "zeromq" and row["payload_bytes"] == size
    assert row["received"] == row["sent"] == 3
    assert not glob.glob(f"/tmp/homebot.{row['sender_pid']}.*")
    cpu = json.loads(result.stderr)
    assert cpu["sender_cpu_ns"] > 0 and cpu["receiver_cpu_ns"] > 0
PY
