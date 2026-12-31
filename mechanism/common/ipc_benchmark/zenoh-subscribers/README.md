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

The native regression uses independent ZeroMQ and Zenoh processes. It withholds the first slow take until two fast readers have all 12 images. A viewer joins after the first publication and leaves before the last. Four negative runs per transport suppress one receipt, corrupt a payload byte, block publication during the hold or stall shutdown. The healthy run checks reuse, including the same Zenoh port. The test has completion deadlines and no hardware latency threshold.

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
