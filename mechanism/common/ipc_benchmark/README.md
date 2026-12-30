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

## Set up Firefly access

All Firefly benchmarks use the same SSH settings as the board skill.
From the repository root, if this worktree has no `config/firefly.ssh`, run
`cp -n config/firefly.ssh.example config/firefly.ssh`. Replace the example
host, login and key path in the ignored copy. Keep the private key outside
the repository. Verify the board's host key before running either benchmark.
Use `ssh -G -F config/firefly.ssh homebot-firefly` to inspect the settings offline.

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

## Compare Zenoh with ZeroMQ on Firefly

[All 27 Zenoh runs](results/zenoh.jsonl) delivered all 6,750 messages.
[ZeroMQ IPC](results/zeromq.jsonl) had the lowest median wheel p50 (570 µs)
and lowest median process CPU time for every workload. Enabling shared
memory over Zenoh TCP reduced the median RGB p50 from 2729 to 1527 µs
and depth p50 from 3806 to 1861 µs. The largest observed delays with
that setting reached 40.8 ms for RGB and 54.0 ms for depth. The records
do not identify which frame had the longest delay.

All three rounds showed the same paths. With shared memory (SHM) disabled,
all 2250 frames per mode used the selected Unix socket or TCP loopback.
With SHM enabled over TCP, the peers negotiated SHM in all nine runs:

| Workload | TCP payloads per run | SHM payloads per run | What arrived over TCP |
|---|---:|---:|---|
| Wheel | 500 | 0 | Every 41-byte message was below the threshold. |
| RGB | 1 | 149 | Frame 0 only |
| Depth | 1 | 99 | Frame 0 only |

The first image in every run fell back to TCP. Zenoh can initialize the
pool asynchronously on first use. The observations establish the fallback
but do not establish its cause. No subsequent image fell back.

Each cell shows the median of three run statistics with the minimum and
maximum in parentheses, rounded to whole units. Latency and jitter are in
µs. Max is the per-run maximum. CPU sums both processes in milliseconds.
Throughput reflects the requested pacing. All loss fractions were zero.

| Payload | Transport | p50 | p95 | p99 | Max | Jitter | B/s | Lost | CPU ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| wheel | ZeroMQ IPC | 570 (568–642) | 676 (617–688) | 690 (678–709) | 824 (765–898) | 27 (25–41) | 2054 (2054–2054) | 0 | 247 (229–282) |
| wheel | Zenoh Unix | 748 (675–750) | 922 (901–936) | 1008 (990–1014) | 2275 (1724–2597) | 99 (91–130) | 2054 (2054–2054) | 0 | 408 (404–425) |
| wheel | Zenoh TCP | 773 (765–775) | 978 (978–984) | 1058 (1043–1120) | 1152 (1150–1550) | 121 (120–132) | 2054 (2054–2054) | 0 | 402 (400–417) |
| wheel | Zenoh TCP + SHM | 840 (764–856) | 1043 (960–1096) | 1130 (1058–1174) | 1205 (1196–1729) | 124 (121–149) | 2054 (2054–2054) | 0 | 501 (440–501) |
| rgb | ZeroMQ IPC | 1874 (1711–2136) | 2101 (1863–2352) | 3091 (2340–3828) | 4062 (2815–4129) | 96 (89–117) | 5797317 (5797248–5797531) | 0 | 378 (355–433) |
| rgb | Zenoh Unix | 2363 (2357–2376) | 3186 (3163–3195) | 3526 (3487–3829) | 3981 (3610–4378) | 371 (344–378) | 5797259 (5797020–5797423) | 0 | 622 (582–634) |
| rgb | Zenoh TCP | 2729 (2663–2749) | 3228 (3198–3319) | 3606 (3366–3683) | 3973 (3931–4432) | 263 (245–284) | 5796994 (5796941–5797003) | 0 | 695 (686–700) |
| rgb | Zenoh TCP + SHM | 1527 (1436–1686) | 2074 (1743–2314) | 3206 (2493–3424) | 32165 (30759–40847) | 533 (529–703) | 5797736 (5797472–5797741) | 0 | 412 (408–448) |
| depth | ZeroMQ IPC | 2084 (2074–2374) | 2346 (2328–2439) | 3767 (3643–5304) | 4379 (4311–5681) | 119 (111–161) | 6204643 (6204426–6204752) | 0 | 341 (293–350) |
| depth | Zenoh Unix | 3501 (3302–3615) | 4673 (4469–5033) | 5046 (4991–5902) | 5981 (5566–7989) | 504 (480–678) | 6203852 (6203685–6204237) | 0 | 633 (625–665) |
| depth | Zenoh TCP | 3806 (3728–3987) | 4529 (4428–4562) | 4894 (4724–5689) | 6459 (4998–7329) | 313 (287–319) | 6203541 (6203346–6203929) | 0 | 711 (664–760) |
| depth | Zenoh TCP + SHM | 1861 (1761–2291) | 2945 (2764–3132) | 7802 (4924–8132) | 30817 (26252–53974) | 754 (590–1161) | 6204776 (6204539–6204945) | 0 | 431 (407–466) |

Both collectors target the reserved Firefly, recorded as
`firefly` on aarch64. The Zenoh runs used revision `9a39db0` on December 30
and the same runner and metrics code as the December 29 ZeroMQ runs.
The Zenoh one-minute load average before each run ranged from 1.52 to 2.55.
The earlier records lack load samples and a hardware serial number. The
reservation and hostname identify the board, without independent serial
confirmation. Different run dates, links, queues and measurement work
limit what can be attributed to middleware alone.

### Reproduce the Zenoh runs

Use an exclusive, idle Firefly with no other Zenoh processes or segments,
no production services and loopback port 27391 free. Use the same SSH setup
as the ZeroMQ collector. From a clean checkout on the development machine:

```bash
p=mechanism/common/ipc_benchmark
USE_BAZEL_VERSION=9.4.0 bazel build --jobs=1 --config=arm64 --nostamp --lockfile_mode=off //$p:all
python3 -B "$p/run_zenoh.py" zenoh.jsonl
```

The Linux ARM64 build adds three values for `--transport`. Each of three
rounds runs `zenoh_uds`, `zenoh_tcp`, then `zenoh_shm`, with wheel, RGB and
depth separately in that order. The collector reuses the ZeroMQ cases,
copies the binary into a private directory and verifies its SHA-256.
It records the host, source revision, command, UTC times, load average,
exit status and original output for each invocation. The first stderr line
contains the receiver's path counts and the second has process CPU time.
For manual SHM runs on an isolated board, run `ipc_benchmark --cleanup-zenoh-shm`
after the pair exits. This invokes Zenoh's system-wide orphan check. The
collector does this outside timing and checks for remaining Zenoh segments.

Zenoh C 1.10.2 uses one listening peer and one publishing client on
`homebot/benchmark/frames`. Multicast and gossip are off. Each session
allows only its selected protocol. Unix uses a unique mode-0700 directory
with `bench.sock`. Both TCP modes use `127.0.0.1:27391`. Only the last mode
enables shared memory on both ends, with automatic transport optimization,
a 16 MiB pool and a 4096-byte threshold. The subscriber queues up to 64
samples and fails on overflow. The pinned C header defaults to dropping
messages on congestion. Publisher reliability and internal queue sizes
use library defaults, which were not independently measured. ZeroMQ settings are listed above.

After subscription matching, the receiver records the live link with
`z_info_links` and negotiation with `z_transport_is_shm`. It checks
`z_bytes_as_loaned_shm` on each received payload before copying the header
and data. With SHM negotiated, `socket_ids` lists zero-based frame IDs
delivered as ordinary bytes. The sender always supplies an ordinary buffer.
There is no explicit warm-up publication. These measurements include buffer
allocation, copying, queueing and the per-frame path checks. The receiver
still copies into the runner's payload even for shared memory. Neither
dataset isolates instrumentation cost. No overhead was subtracted.

To check every payload byte separately, stage `tests/zenoh_test.sh` and
the ARM64 binary together in a private directory on Firefly. Run
`bash zenoh_test.sh ./ipc_benchmark` there. This also checks a busy port,
the live endpoints, path counts and cleanup. The timed runs omit the
test's extra byte scan. See the raw records for all per-run statistics.

## Repeat Unix stream runs on a Firefly

Reserve an idle Linux ARM64 board for exclusive use. Follow
[Set up Firefly access](#set-up-firefly-access) in this worktree.
The board needs an existing `~/homebot` directory and an executable temporary directory. Run the following in Bash on the development machine.
Each invocation appends four JSON objects to firefly.jsonl in the current directory.
Run three times for twelve samples. Use a fresh output path for a new comparison.

```bash
(
set -e
BOARD=homebot-firefly
opts=(-F config/firefly.ssh)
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

## Run wheel, RGB and depth together on Firefly (#40)

Reserve the entire board for at least 75 minutes. Use the Firefly reservation
instructions and SSH configuration from the shared resource guide. Check
the board address, hostname, load, running jobs, available disk space,
absence of Zenoh processes and segments, and availability of loopback TCP
ports 27391–27393. Use a new private directory outside the shared checkout.
No cameras, motor services or serial devices participate.

From a clean checkout, with SSH_CONFIG pointing at the verified Firefly
configuration, build and transfer the benchmark. Keep the private network
snapshots local. Repeat the idle checks immediately before and after timing.

```sh
(
set -eu
p=mechanism/common/ipc_benchmark
USE_BAZEL_VERSION=9.4.0 bazel build --jobs=1 --config=arm64 --nostamp --lockfile_mode=off //$p:all
b=bazel-bin/$p/ipc_benchmark
sha=$(shasum -a 256 "$b" | cut -d' ' -f1)
rev=$(git rev-parse HEAD)
dir=$(ssh -F "$SSH_CONFIG" homebot-firefly 'mktemp -d /tmp/ipc40.XXXXXXXX')
printf '%s\n' "$dir" | grep -Eq '^/tmp/ipc40\.[[:alnum:]]{8}$'
test "${#dir}" -eq 19
test ! -e ./ipc40-raw
scp -F "$SSH_CONFIG" "$b" "$p/run_concurrent.py" "homebot-firefly:$dir/"
ssh -F "$SSH_CONFIG" homebot-firefly "cd $dir && python3 -B run_concurrent.py $rev $sha"
scp -r -F "$SSH_CONFIG" "homebot-firefly:$dir" ./ipc40-raw
python3 -B "$p/analyze_concurrent.py" ./ipc40-raw > concurrent.json
)
```

Use a separate directory and pass `--smoke` to both Python commands for a
two-second functional check per configuration. Keep all partial results
on failure. Confirm all parents and children are gone before inspecting
leftover sockets or segments. Run `./ipc_benchmark --cleanup-zenoh-shm`
only on the still-exclusive idle board with no other Zenoh users. It checks
orphans system-wide. Remove only this run's private files after transfer.

Each of three rounds rotates the order of all ZeroMQ IPC, all Zenoh Unix,
Zenoh TCP wheels with TCP/shared-memory images, and Zenoh Unix wheels with
TCP/shared-memory images. Each trial starts six fresh processes. After
handshakes, one monotonic start time sets three 300-second schedules.
Wheel JSON uses 41 bytes at 50 Hz, RGB 384000 bytes at 15 Hz and depth
614400 bytes at 10 Hz, excluding 16-byte headers. The last send is due one
period before the end. Compare the observed common span, gaps and per-second
counts with these schedules. All Zenoh socket-only sessions disable SHM.

Each trial.json records the command, endpoint, PIDs, timestamps and CPU.
The index of each send timestamp is its zero-based ID. Receive rows are
[ID, echoed send ns, receive ns, SHM backing flag] in arrival order.
Timestamps use CLOCK_MONOTONIC before publication and after receiving the
whole frame. The receiver drains for one second after publication ends.
CPU deltas use CLOCK_PROCESS_CPUTIME_ID over publication and reception,
including receiver wait for the scheduled start and drain. Serialization
follows timing. Load samples contain monotonic ns and the board's 1, 5
and 15 minute load averages, sampled about once per second. During each
trial the coordinator also collects one network snapshot.

Report every run in full. Startup always means IDs 0 and 1 per stream,
even if the first shared buffer arrives later. Steady state starts at ID 2.
Use first valid arrivals through cutoff, nearest-rank latency, mean absolute
successive latency change in arrival order, and delivered payload bytes
per second from first send through last valid receipt in each phase.
Outstanding sends include in-flight and lost frames, with sends first on
ties. This does not measure internal queue depth.

Flag any loss, wheel p99 at least 2 ms or maximum at least 5 ms, and
every image delay above 10 ms. Retain cold alerts separately. Report each
fallback and path transition. Recurring or unexplained image spikes,
including cold spikes, preclude recommending shared memory. Timing alerts
are measurement results and never determine native test success.

### Wheel delivery with both image streams active

**All 270,000 scheduled messages arrived.** Each wheel stream stayed under
the provisional p99 and maximum limits, including camera startup. ZeroMQ
had the lowest wheel p99 and used the least wheel CPU per send.
**Withhold a shared-memory recommendation.** The first shared image exceeded
10 ms in every RGB and depth stream using SHM. Later frames stayed below
10 ms, but the startup delay recurred and its cause remains unknown.

[Per-trial measurements, comparisons and compressed raw records](results/concurrent/README.md)
include cold and steady results. P99 values below are medians of three
full runs. The last column is the largest individual wheel delay across
those runs. Changes use unrounded values.

| Configuration | Isolated p99 µs | Concurrent p99 µs | Change µs | Worst wheel µs |
|---|---:|---:|---:|---:|
| ZeroMQ IPC throughout (zmq) | 690 | 799 | +110 | 2381 |
| Zenoh Unix throughout (unix) | 1008 | 1060 | +52 | 2519 |
| Zenoh TCP wheel, TCP/SHM images (tcp) | 1058 | 1156 | +98 | 2504 |
| Zenoh Unix wheel, TCP/SHM images (mixed) | 1008 | 1047 | +39 | 2477 |

The slowest wheel p99 was 1169 µs. In each of the 12 SHM image streams,
ID 0 used TCP and every subsequent image used SHM. ID 1 took 27.18–41.65 ms.
That pattern is consistent with the earlier startup observations. The #39
summary maxima of 40.8 and 54.0 ms have no frame IDs, so those individual
peaks remain unexplained. From ID 2 onward the highest RGB and depth
latencies across all configurations were 4.99 and 6.24 ms. SHM reduced
median image latency compared with all-Unix Zenoh, while the mixed
configuration reduced median wheel CPU per send from 898 to 830 µs.

Each trial had six processes and approximately 299.90 seconds between
the latest first send and earliest final send. All sends fell within
their scheduled periods. No duplicate, reordered or late deliveries
appeared. Each stream peaked at one outstanding message and ended at zero.
Only the expected loopback listeners appeared during TCP trials. Network
snapshots matched before and after, and no benchmark segments remained.

The exclusive Firefly ran Ubuntu 22.04.5 on aarch64 on 2026-12-30 UTC.
CPU idle was 84–86% before and 87–90% after the batch, with no swapping
or I/O wait in either sample. No competing workload was observed.
The collector and binary were built from revision `8612d03659524d7c41db9eec30fb4be88c211760`.
The binary SHA-256 was `2bcb71b72aa303147d7443c696815cdfa7308eebde504fb4164e20e4ce1b6d29`.
All 12 timed attempts completed without retries. An earlier two-second
smoke check stopped before cleanup because a metadata file appeared after
the ownership sample. Moving that sample later allowed all four smoke
checks to complete before timing.

Compare the full trials with the [isolated ZeroMQ](results/zeromq.jsonl)
and [isolated Zenoh](results/zenoh.jsonl) triplicates. The isolated runs
lasted ten seconds, so observed maxima had fewer opportunities to grow.
They lack event traces, steady-state splits and backlog. ZeroMQ also lacks
load samples. Different dates, board load, trace collection, CPU intervals
and setup limit attribution of the changes to concurrent traffic alone.
No claim about physical wheel response follows from synthetic IPC.

To replay the published data from the repository root, run
`python3 -B mechanism/common/ipc_benchmark/analyze_concurrent.py mechanism/common/ipc_benchmark/results/concurrent`.
