# Measure one-way latency on one host

Use Bazel 9.4.0 on the development machine. Run these commands from the repository root.
The arguments are payload bytes (1–16777216), messages per second (1–1000000)
and number of messages (1–1000000). Payloads are synthetic. The 16-byte header
is separate. Use a count greater than one to measure jitter.

```sh
bazel test //mechanism/common/ipc_benchmark:metrics_test
bazel run //mechanism/common/ipc_benchmark -- 64 50 500 > result.json
bazel run //mechanism/common/ipc_benchmark -- 384000 15 150
bazel run //mechanism/common/ipc_benchmark -- 614400 10 100
```

## Repeat on a Firefly

Reserve an idle Linux ARM64 board for exclusive use. Set BOARD to its SSH login
with a verified host key and key-based access. If SSH needs a specific key,
set `FIREFLY_IDENTITY` to its private key path before running the commands.
For example, use `export FIREFLY_IDENTITY="$HOME/.ssh/id_ed25519_firefly"`.
The board needs an existing `~/homebot` directory and an executable temporary directory. Run the following in Bash on the development machine.
Each invocation appends four JSON objects to firefly.jsonl in the current directory.
Run three times for twelve samples. Use a fresh output path for a new comparison.

```bash
(
set -e
BOARD=firefly@88.88.88.161
opts=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5)
if [[ -n "${FIREFLY_IDENTITY:-}" ]]; then
  opts+=(-i "$FIREFLY_IDENTITY" -o IdentitiesOnly=yes)
fi
bazel build --lockfile_mode=off --config=arm64 //mechanism/common/ipc_benchmark
ssh "${opts[@]}" "$BOARD" 'hostname && uname -m' >&2
dir=$(ssh "${opts[@]}" "$BOARD" 'mktemp -d /tmp/ipc.XXXXXXXX')
trap 'ssh "${opts[@]}" "$BOARD" "rm -f $dir/ipc_benchmark && rmdir $dir"' EXIT
scp "${opts[@]}" bazel-bin/mechanism/common/ipc_benchmark/ipc_benchmark "$BOARD:$dir/"
for bytes in 64 1024; do
  for hz in 10 100; do
    ssh "${opts[@]}" "$BOARD" "cd ~/homebot && $dir/ipc_benchmark $bytes $hz 30" >> firefly.jsonl
  done
done
python3 -c 'import json,sys; [print(json.loads(line)) for line in sys.stdin]' < firefly.jsonl
)
```

Release the board after the final run. The receiver exits after reporting and
the sender waits for it. Socket operations and the final wait time out after five seconds. No filesystem socket or persistent service is created.

## Read the result

Each successful invocation writes one JSON object to stdout. Diagnostics go
to stderr. Record the exit status and discard output on failure.

- `transport` is `unix_stream`. Check `sender_pid` and `receiver_pid` for the two
  processes. `payload_bytes` and `rate_hz` describe the request. Sends follow
  absolute deadlines and can fall behind if writes block.
- The receiver signals readiness after allocating buffers. Both processes use
  CLOCK_MONOTONIC. Delay runs from immediately before the header write through
  receipt of the full payload. It includes blocking time and excludes setup.
- `sent` counts completed sends. A failed send aborts the run. Count the first
  receipt per sequence number through the last completed send plus `grace_ms`
  (1000 ms). The ordered stream ends with a marker carrying this cutoff.
  `lost` is sent minus received and `loss_fraction` is lost divided by sent.
- `p50_us`, `p95_us` and `p99_us` use one-based rank ceil(percent × received / 100)
  in sorted delays. `max_us` is the largest. `jitter_us` is the mean absolute
  difference between consecutive delays in arrival order. Undefined values are null.
- `bytes_per_second` divides delivered payload bytes by elapsed seconds from the
  first send through the last accepted receipt. No deliveries give zero. A zero-length delivery interval gives null.
  Short runs include the first payload without a preceding pacing interval.

For another transport, replace the frame I/O in local_transport.cpp and the
socket setup and completion exchange in main.cpp. Preserve the timestamp points,
sequence numbers and payload size. For unordered delivery, collect through the
cutoff even if the completion message arrives first. Pass receipts in arrival
order to summarize() in metrics.cpp and set the transport name in the result.
