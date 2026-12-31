# Check camera delivery when readers join, leave or read slowly

The publisher sends synthetic RGB (384,000 bytes at 15 Hz) or depth (614,400 bytes at 10 Hz) with a separate 16-byte frame ID and monotonic timestamp. Each trial uses new processes. Readers A and B consume immediately. The slow reader accepts arrivals into one slot, holds the latest original sample and consumes at 2 Hz. Each take reads the first pixel from the retained buffer and records it for verification. A newer arrival replaces any waiting sample. This tests a slow application with an active receive callback. It does not model a suspended receive thread or an unbounded FIFO.

| Case | Continuous readers | Additional activity |
|---|---|---|
| one | A | None |
| two | A, B | None |
| slow | A, B | One 2 Hz reader |
| viewer | A, B | Eleven fresh viewers |
| both | A, B | Viewers and the 2 Hz reader |

Each viewer starts at a multiple of five seconds from 5 through 55 and disconnects two seconds after the scheduled launch. A separate thread manages these processes so startup and teardown do not delay the publication loop. Compare each case with both controls. Compare **both** with **slow** and **viewer** separately to isolate each change. Three rounds × two images × two transports × five cases give 60 one-minute trials. Transport order reverses in round two.

## Run locally

From the checkout root with the repository's Bazel setup and Python 3, run

```sh
p=mechanism/common/ipc_benchmark/zenoh-subscribers
bazel test --jobs=1 --lockfile_mode=off --nocache_test_results --test_output=all "//$p:all"
bazel build --jobs=1 --lockfile_mode=off --config=arm64 -c opt "//$p:subscribers"
```

The native regression uses independent ZeroMQ and Zenoh processes. It withholds the first slow take until two fast readers have all 12 images. A viewer joins after the first publication and leaves before the last. Four negative runs per transport suppress one receipt, corrupt a payload byte, block publication during the hold or stall shutdown. The healthy run checks reuse, including the same Zenoh port. On macOS each trial gives its Zenoh children a private TMPDIR. It opens their named shared-memory objects read-only while live, reclaims remaining names after all children exit and verifies that reopening every name returns ENOENT. The test has completion deadlines and no hardware latency threshold.

## Repeat on Firefly

Follow the [board instructions](../../../../.agents/skills/firefly-board/SKILL.md) and [SSH setup](../README.md#set-up-firefly-access). Reserve exclusive access. Use a clean commit, a quiet board and a private directory outside the board checkout. Verify the board name, architecture and binary digest before collection. Keep the claim until the processes have stopped.

```sh
p=mechanism/common/ipc_benchmark/zenoh-subscribers
rev=$(git rev-parse HEAD)
dir=$(ssh -F config/firefly.ssh homebot-firefly 'mktemp -d /tmp/ipc85.XXXXXXXX')
scp -F config/firefly.ssh "bazel-bin/$p/subscribers" "$p/run.py" "homebot-firefly:$dir/"
shasum -a 256 "bazel-bin/$p/subscribers" "$p/run.py"
ssh -F config/firefly.ssh homebot-firefly "cd $dir && hostname && uname -m && sha256sum subscribers run.py"
```

Run the board skill's idle checks immediately before and after each timed batch. Save the output. Defer if a competing workload is active. The collector records endpoint-specific unprivileged socket snapshots before launch, while peers are connected and after shutdown. It refuses pre-existing or remaining Zenoh segments on Linux. It only removes new Zenoh segments whose mapped inode and user match these peers after all children have exited.

```sh
ssh -F config/firefly.ssh homebot-firefly "cd $dir && python3 -B run.py ./subscribers results $rev"
scp -r -F config/firefly.ssh "homebot-firefly:$dir/results" ./ipc85-results
python3 -B "$p/report.py" ./ipc85-results > ipc85-summary.json
```

Use a new destination each time. Verify the transferred files against the board copies before removing this run's files and releasing the claim. Retain failed records separately. The report requires all 60 distinct scheduled cases. For saved trials substitute `"$p/results"` for `./ipc85-results`.

## Read the records

The compressed JSON contains launch commands, process start and exit events, reader links, scheduled start and end, all publications, receipts, releases and actual departures. One-byte discovery probes confirm existing subscriptions before timing. They can affect initialization. No image is sent before frame 0. ZeroMQ uses a private IPC socket. Zenoh C 1.10.2 uses a listening publisher peer and connecting clients on TCP loopback, with discovery off and automatic shared memory (16 MiB, threshold 4096 bytes). Each receipt checks the buffer with `z_bytes_as_loaned_shm` before copying and validating the bytes.

- Latency runs from the publisher timestamp just before transport submission to callback entry or completed socket receive. Frame age ends at actual consumption after validation. Both clocks use CLOCK_MONOTONIC in nanoseconds. Jitter averages absolute successive latency changes. Percentiles use nearest rank. Process CPU divides process CPU time by elapsed time from start to exit. Delivered image bytes per second count arrivals in the active interval and exclude headers. Consumption rate uses elapsed time between the first and last take.
- Startup includes publisher IDs 0 and 1 plus the first receipt on each path for that reader. Overall totals and the spike list keep every frame. A new viewer never resets an existing reader's clock. Viewer eligibility runs from local subscription readiness to disconnect request. Receipts outside that interval are listed separately. A missing viewer frame before the first match can reflect subscription establishment.
- A delay strictly above 10 ms is associated with a join if any part of the send-to-receive interval intersects launch through two frame periods after first delivery. Departure spans disconnect request through two periods after process exit. Compare with fully contained deliveries in equal preceding intervals. A frame can intersect more than one event. Signed offsets refer to launch or disconnect request. Timing alone cannot establish cause.
- Missing IDs, reordered frames, unexpected application drops and silence exceeding two publication periods warrant inspection. The report flags increasing median age or mean occupied slots across thirds. Check actual intervals, pending depth, drops and drain before inferring starvation or backlog. Middleware queue depths are unknown.
- The publisher queries the automatic provider after each image without waiting. The query itself can initiate initialization. The raw available-byte reading is not evidence of exhaustion. For a lower bound, count each distinct image ID once while any reader holds a verified shared sample, from slot insertion until release. This excludes copies, headers, allocator overhead and any time before insertion.

## Firefly results, 31 December 2026

**No persistent reader took over 10 ms to receive a frame during a viewer join or departure. Zenoh did lose startup images.** Reader B missed ID 0 in 10 of the 12 Zenoh runs with a slow reader, including five runs without a viewer. The first viewer arrived five seconds later. This pattern does not establish the cause. ZeroMQ delivered every expected persistent image. Both transports delivered every subsequent image to A and B.

The [60 raw trials](results/) used commit `b05ab297e3705044ca72170d48c191bd7b9ede64` on the exclusively reserved `firefly` (Linux aarch64). Binary SHA-256 was `e5bb7c5b4df064fcdf4ffd876e4b146464b56dc57114380253708085ae88d7c9`. The host and board digests matched for the binary, collector and all records. The separate [nine-second smoke runs](smoke/) also showed B missing Zenoh ID 0. They do not count toward the totals.

Unprivileged process checks showed no competing benchmark, build, inference or transfer immediately before or after collection. Four one-second vmstat samples per check showed 99–100% CPU idle with no swapping or I/O wait. Socket snapshots after shutdown showed only TCP TIME-WAIT entries. No Zenoh segments remained after cleanup. These checks cannot exclude transient interference between snapshots.

### What happened to existing readers

The table gives ranges across individual A and B results in three rounds, with A alone for **one**. Counts sum reader events, so two readers affected by one publication count twice. CPU is a percentage of one core. Later means after the startup IDs described above.

| Image | Mode | Case | Later p99 ms | Later max ms | Later >10 ms | Startup >10 ms | Missing | Reader CPU % |
|---|---|---|---:|---:|---:|---:|---:|---:|
| rgb | zeromq | one | 2.040–2.113 | 2.376–3.255 | 0 | 0 | 0 | 5.918–6.465 |
| rgb | zeromq | two | 1.808–2.547 | 2.262–2.868 | 0 | 0 | 0 | 6.186–7.463 |
| rgb | zeromq | slow | 2.245–3.462 | 2.841–4.087 | 0 | 0 | 0 | 5.790–6.764 |
| rgb | zeromq | viewer | 1.982–2.749 | 2.295–3.263 | 0 | 0 | 0 | 6.424–7.737 |
| rgb | zeromq | both | 2.198–3.057 | 3.452–4.276 | 0 | 0 | 0 | 6.189–7.553 |
| rgb | zenoh | one | 1.789–1.899 | 1.902–2.203 | 0 | 3 | 0 | 6.460–8.626 |
| rgb | zenoh | two | 1.237–2.477 | 1.270–2.531 | 0 | 6 | 0 | 5.582–8.215 |
| rgb | zenoh | slow | 1.855–3.513 | 1.923–3.784 | 0 | 5 | 2 | 6.543–9.133 |
| rgb | zenoh | viewer | 1.256–2.482 | 1.341–2.539 | 0 | 6 | 0 | 5.747–6.862 |
| rgb | zenoh | both | 2.697–3.561 | 2.834–3.621 | 0 | 5 | 3 | 5.864–8.143 |
| depth | zeromq | one | 2.946–4.215 | 3.557–4.506 | 0 | 0 | 0 | 5.896–8.395 |
| depth | zeromq | two | 2.372–3.725 | 2.907–4.419 | 0 | 0 | 0 | 5.585–8.298 |
| depth | zeromq | slow | 4.034–5.166 | 4.260–5.844 | 0 | 0 | 0 | 5.653–7.749 |
| depth | zeromq | viewer | 2.814–4.019 | 4.024–4.555 | 0 | 0 | 0 | 6.913–8.244 |
| depth | zeromq | both | 2.928–5.544 | 3.099–5.943 | 0 | 0 | 0 | 6.105–7.304 |
| depth | zenoh | one | 1.879–2.442 | 1.938–2.793 | 0 | 3 | 0 | 5.652–8.594 |
| depth | zenoh | two | 1.500–3.545 | 1.527–3.837 | 0 | 6 | 0 | 5.614–8.586 |
| depth | zenoh | slow | 3.443–4.971 | 3.864–5.039 | 0 | 6 | 3 | 5.645–7.779 |
| depth | zenoh | viewer | 1.491–3.499 | 1.523–3.560 | 0 | 6 | 0 | 5.750–8.337 |
| depth | zenoh | both | 2.428–5.026 | 3.895–5.212 | 0 | 7 | 2 | 5.979–8.106 |

- **Joining.** The largest persistent-reader latency across 1,052 Zenoh and 1,056 ZeroMQ deliveries overlapping joins was 3.909 ms and 5.432 ms respectively. The corresponding preceding maxima were 4.087 ms and 4.828 ms.
- **Leaving.** Across 581 Zenoh and 790 ZeroMQ deliveries overlapping departures, maxima were 3.923 ms and 4.980 ms. Preceding maxima were 2.609 ms and 5.455 ms. Frame pacing and endpoint teardown duration change the number of eligible observations.
- **Starting.** All 53 persistent Zenoh deliveries above 10 ms were at startup (52 on ID 1, one on ID 0, maximum 49.033 ms). A took the first image over TCP in all 30 runs. B took it over TCP in 14 of 24 and missed it in ten. All later persistent Zenoh deliveries used shared memory. ZeroMQ never exceeded 10 ms for receipt. Consumption after validation took longer, with maximum persistent frame ages of 55.116 ms for Zenoh and 15.339 ms for ZeroMQ.

### Receipt and consumption during matched intervals

To compare the same part of each run, shift every measured event and preceding interval by the difference in scheduled start times. In the one-reader and two-reader controls, maximum receipt latency during projected joins was 1.733 and 2.381 ms for Zenoh and 2.838 and 3.399 ms for ZeroMQ. During projected departures the corresponding maxima were 1.882 and 2.470 ms for Zenoh and 2.844 and 3.420 ms for ZeroMQ.

**Consumption often took over 10 ms.** The table counts persistent frames whose age exceeded 10 ms at the pixel read, divided by all reads overlapping the interval. This includes copying, validating the payload and logging the receipt. A longer interval from send to consumption can overlap an event even when receipt alone did not. The last column compares only the combined case's intervals with those in the slow-only control. These descriptive counts do not establish cause.

| Transport | Event | With viewers | Preceding | One reader | Two readers | Slow only |
|---|---|---:|---:|---:|---:|---:|
| Zenoh | Join | 155/1056 | 102/792 | 2/528 | 114/1056 | 70/528 |
| Zenoh | Departure | 103/657 | 97/521 | 5/329 | 64/649 | 40/342 |
| ZeroMQ | Join | 117/1056 | 86/790 | 75/526 | 92/1056 | 37/528 |
| ZeroMQ | Departure | 78/790 | 57/528 | 61/391 | 66/784 | 41/394 |

The JSON report lists receipt and consumption outliers separately in `spikes` and `age_spikes`, including signed event offsets. See `matched_controls` and `matched_ages` for each projected interval.

### What happened to the other readers

**Viewers.** 128 of 132 new Zenoh viewers saw their first image take over 10 ms from publication to receipt (maximum 25.596 ms). All 3,267 viewer receipts used shared memory. No subsequent viewer receipt exceeded 10 ms. Twelve RGB viewer images published 0.36–2.27 ms before disconnect went unreceived. ZeroMQ viewers had no missing eligible frames and 73 extra receipts published after disconnect was requested, while their receive threads were still closing. The report separates these from expected membership. Neither effect caused a missing persistent image.

**Slow consumption.** Each of the 24 slow readers verified 120 pixels from retained frames. Intervals ranged from 498.797 to 501.195 ms. Each transport delivered all 9,000 expected frames to slow callbacks, replaced 7,560 waiting frames and consumed 1,440. The largest consumed ages were 97.140 ms for Zenoh and 96.681 ms for ZeroMQ. Zenoh's slow reader received ID 0 in shared memory 11 times and via TCP once. It saw 17 startup receipts above 10 ms (maximum 94.503 ms) and none later.

**Backlog.** No reader stopped progressing. All application slots drained. Mean slow-reader occupancy by third was 0.935–0.974 of one slot. Median age rose across thirds for five Zenoh and six ZeroMQ slow readers. Mean occupancy rose for six on each transport. The report flags these trends, including small changes. The slot can hold only one frame and slow-reader ages stayed below 100 ms. There is no evidence here of an accumulating application queue. Unobserved middleware queues remain unresolved.

**Pool.** The 16 MiB automatic provider reported zero available bytes on every successful query even as delivery continued. The readings cannot establish free capacity or rule out exhaustion. Deduplicated live shared images peaked at one image without the slow reader and two with it (768,000 RGB or 1,228,800 depth bytes). These are lower bounds.

### Compare the combined case with each stressor

Each cell gives the minimum and maximum change in persistent-reader later p99 latency in ms. Subtract the same reader's result in the same round, image and transport. Positive values mean slower delivery in the combined case.

| Image | Transport | Both minus slow | Both minus viewer |
|---|---|---:|---:|
| RGB | ZeroMQ | −0.834 to +0.378 | +0.216 to +0.614 |
| RGB | Zenoh | +0.048 to +1.409 | +0.830 to +2.209 |
| Depth | ZeroMQ | −1.523 to +1.454 | −0.174 to +2.039 |
| Depth | Zenoh | −1.477 to +1.107 | +0.936 to +3.284 |

Run `report.py` for all per-reader results, including jitter, throughput, frame age, gaps, CPU, fallback IDs, queue trends and individual spike offsets. Its `delta_ns` section includes both controls and both single stressors. Its `ranges` section spans the three repeats. These trials measure this topology and latest-frame policy only. The startup losses and viewer delays remain relevant to any migration decision.
