# Measure one-way latency on one host

Use Bazel 9.4.0 on the development machine. Run these commands from the repository root.
The CLI regression test requires Python 3. Use either named or positional arguments.
The arguments are payload bytes (1–16777216), messages per second (1–1000000)
and number of messages (1–1000000). Payloads are synthetic. The 16-byte header
is separate. Use a count greater than one to measure jitter.

```sh
bazel test //mechanism/common/ipc_benchmark:all
bazel run //mechanism/common/ipc_benchmark -- --transport unix_stream --bytes 64 --hz 50 --count 500
bazel run //mechanism/common/ipc_benchmark -- 64 50 500 > result.json
bazel run //mechanism/common/ipc_benchmark -- 384000 15 150
bazel run //mechanism/common/ipc_benchmark -- 614400 10 100
```

## Collect separate ZeroMQ workloads on Firefly

The [nine Firefly runs](results/zeromq.jsonl) at `a656bc4` delivered all 2,250
messages. Each range below spans three runs. CPU is the sum of sender and
receiver process time per run. These results cover each workload separately.

| Workload | p50 (µs) | p99 (µs) | Largest delay (µs) | CPU (ms) |
|---|---:|---:|---:|---:|
| Wheel | 568–642 | 678–709 | 898 | 229–282 |
| RGB | 1711–2136 | 2340–3828 | 4129 | 355–433 |
| Depth | 2074–2374 | 3643–5304 | 5681 | 293–350 |

Reserve exclusive access first. Run these commands from a clean checkout on the
development host with the SSH key and verified host key for this board. Use a
fresh output filename. Release the board when the script has finished.

```bash
USE_BAZEL_VERSION=9.4.0 bazel build --lockfile_mode=off --config=arm64 //mechanism/common/ipc_benchmark
python3 mechanism/common/ipc_benchmark/run_zeromq.py zeromq.jsonl
```

Each round runs these commands in order, three rounds total. Only one pair of
processes runs at a time. The camera cases send synthetic bytes. No camera or
motor is required.

```bash
ipc_benchmark --transport zeromq --payload wheel --hz 50 --count 500 --cpu process
ipc_benchmark --transport zeromq --bytes 384000 --hz 15 --count 150 --cpu process
ipc_benchmark --transport zeromq --bytes 614400 --hz 10 --count 100 --cpu process
```

- The wheel payload is exactly 41 UTF-8 bytes, `{"v_left": 1.000000, "v_right": 2.000000}`,
  with no newline or NUL. It follows `ZmqTelemetryPublisher::publishAction` in
  `mechanism/hal/hardware_impl.h`. RGB and depth repeat ASCII x (0x78).
- Each message is one frame with two native uint64 values (ID and monotonic
  nanoseconds) followed by the payload. ZeroMQ uses cppzmq 4.10.0.bcr.2 and
  libzmq 4.3.5.bcr.5, separate contexts with one I/O thread each, default
  send and receive high water marks of 1000 messages, zero linger and an
  empty subscription prefix. PUB binds a fresh private `ipc:///tmp/homebot.PID.XXXXXX/data`
  and SUB connects. PUB can drop frames when its queue fills.
- PUB sends one-byte probes until SUB acknowledges receipt on a pipe.
  SUB consumes the end marker before signaling readiness to the runner.
  Neither setup nor these frames count toward latency or CPU.
- With `--cpu process`, stderr reports process CPU nanoseconds including
  all threads via CLOCK_PROCESS_CPUTIME_ID. Sender time begins after readiness
  and ends just after computing the last-send cutoff. Receiver time begins
  immediately before signaling readiness and ends after leaving the receive
  loop, including any drain work. Neither includes summarizing or shutdown.
  Sum both counters and divide by 1e6 for CPU milliseconds per run.
- Each JSON line keeps the original stdout and stderr strings, exit status,
  command, board hostname, architecture, source revision, binary SHA-256, unique run path and
  host UTC start and finish times around SSH. Parse both strings with
  `json.loads` on success. The script saves failures and stops. Keep the file
  and use a new filename for a retry. SSH times are for ordering only.

## Repeat Unix stream runs on a Firefly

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
the sender waits for it. Setup, writes and the final wait have five-second limits. The receiver gets
one additional second to drain delayed messages before reporting. For unix_stream, no filesystem socket or persistent service is created.

## Historical Firefly results before runner extraction at `73d040c`

**Median one-way latency ranged from 199.2 to 222.0 µs across 12 runs. All 360 messages arrived.** The slowest message took 283.5 µs.

Two processes on one Firefly ITX-3588J exchanged synthetic payloads over a Unix stream socket. Each setting ran three times with 30 messages per run. The table shows the range of each run’s p50 and p95, the slowest message across all three runs, and the median of the three jitter and throughput measurements.

| Payload | Rate | p50 (µs) | p95 (µs) | Max (µs) | Jitter (µs) | Payload B/s | Delivered |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 B | 10 Hz | 208.5–215.8 | 226.6–247.3 | 267.2 | 16.5 | 662 | 90/90 |
| 64 B | 100 Hz | 203.6–205.6 | 218.2–251.7 | 271.5 | 17.0 | 6,611 | 90/90 |
| 1,024 B | 10 Hz | 212.6–222.0 | 233.6–276.2 | 283.5 | 10.9 | 10,591 | 90/90 |
| 1,024 B | 100 Hz | 199.2–204.8 | 215.5–228.1 | 279.1 | 12.7 | 105,767 | 90/90 |

With 30 messages per run, nearest-rank p99 equals the maximum. The sender paced each run, so throughput reflects the requested rate. These results establish a local baseline for future transport comparisons.

## Read the result

Each successful invocation writes one JSON object to stdout. Diagnostics go
to stderr. Record the exit status and discard output on failure.

- `transport` is `unix_stream` or `zeromq`. Check `sender_pid` and `receiver_pid` for the two
  processes. `payload_bytes` and `rate_hz` describe the request. Sends follow
  absolute deadlines and can fall behind if writes block.
- The receiver signals readiness after allocating buffers and preparing its endpoint. Both processes use
  CLOCK_MONOTONIC. Delay runs from immediately before the header write through
  receipt of the full payload. It includes blocking time and excludes setup.
- `sent` counts completed sends. A failed send aborts the run. Count the first
  receipt per sequence number through the last completed send plus `grace_ms`
  (1000 ms). The sender reports this cutoff over a dedicated control pipe.
  The receiver continues collecting until every ID arrives, the deadline passes,
  or the transport reports permanent closure. A second pipe carries readiness
  and the final report. Neither pipe contributes measured payloads.
  `lost` is sent minus received and `loss_fraction` is lost divided by sent.
- `p50_us`, `p95_us` and `p99_us` use one-based rank ceil(percent × received / 100)
  in sorted delays. `max_us` is the largest. `jitter_us` is the mean absolute
  difference between consecutive delays in arrival order. Undefined values are null.
- `bytes_per_second` divides delivered payload bytes by elapsed seconds from the
  first send through the last accepted receipt. No deliveries give zero. A zero-length delivery interval gives null.
  Short runs include the first payload without a preceding pacing interval.

## Add a transport

Implement `TransportFactory`, `Publisher` and `Subscriber` from `transport.h`.
Create a fresh factory per run. Prepare shared addresses or descriptors before
fork and open process-local endpoints in `publisher()` and `subscriber()`.
Close unused descriptors in each process. If connecting requires a handshake,
finish it within the setup deadline and keep probes out of the measured stream.

Publish one header and exactly the requested payload bytes. Return a full frame,
timeout or permanent closure from `receive_until()`. Preserve partial frames
across timeouts. Throw on transport errors. Register production factories in
`main.cpp` and add their Bazel dependencies. Tests can pass a factory directly
to `run_benchmark()` without extending the CLI.

Keep the same payload, rate, count and board conditions when comparing runs.
`benchmark_runner.cpp` owns pacing, sequence numbers, both timestamp reads,
the one-second cutoff and the call to `summarize()`. Do not move timestamps
into individual transports or include startup in the measured interval.
The test-only pipe exercises this interface without testing PUB/SUB discovery.
