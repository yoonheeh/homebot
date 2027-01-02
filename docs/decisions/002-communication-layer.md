# ADR-002 — Use Zenoh for wheel and camera messages on Firefly

**2027-01-02 · Migration complete**

Control publishes wheel values on `homebot/control/wheels`. The camera publisher sends RGB and depth on `homebot/camera/rgb` and `homebot/camera/depth`. The recorder and Python viewer subscribe to the streams they need. One publish/subscribe system lets C++ and Python readers select data by name and lets us maintain one set of connection settings across these programs.

Wheel messages use `$TMPDIR/homebot-<uid>-wheel/data.sock`. RGB and depth share a separate private Unix socket at `$TMPDIR/homebot-<uid>-camera/data.sock`. Run peers as the same user with the same temporary directory (default `/tmp`). Each reader connects directly to its publisher. [C++ sessions](../../infrastructure/zenoh/session.h) and the [Python camera reader](../../mechanism/perception/stream/camera.py) disable multicast and gossip discovery and shared memory. Large images therefore stay on the socket without an automatic switch to shared memory.

## Why we compared the transports

Zenoh could let a camera publisher and its readers use the same data names as processes move between machines. We measured the cost of local delivery on Firefly before committing to that change. These tests used synthetic payloads and local endpoints. They do not measure remote routing, real camera capture or a full localization workload.

## What changed the decision

| Firefly workload | Observation | Implication |
|---|---|---|
| Wheel commands at 50 Hz | Across three five-minute runs per configuration with both cameras active, the median of the three wheel p99 values was 0.799 ms for ZeroMQ and 1.060 ms for Zenoh over Unix sockets. All 270,000 scheduled messages across the three streams and four configurations arrived. | We accepted the higher wheel latency for a common interface. Both medians were below the provisional 2 ms p99 goal. |
| RGB at 15 Hz and depth at 10 Hz | In isolated runs, Zenoh with shared memory reduced median RGB latency from 1.874 to 1.527 ms and depth from 2.084 to 1.861 ms versus ZeroMQ. ZeroMQ used less process CPU. | The typical image arrived sooner, but the saving was under 0.4 ms per frame. |
| Starting a camera stream | In 14 isolated diagnostic starts and 12 concurrent image streams, frame 0 used TCP. Frame 1 was the first shared-memory image and the slowest. No later image took over 10 ms to arrive. | The spike coincided with first use. The tests did not isolate the internal cause. |
| Restarting or joining | All 240 events recovered. The first shared-memory image took over 10 ms in 210 events. After ten publisher replacements, each surviving subscriber retained 193–194 MiB more pages classified as private. Segments rose from 4 to 24 and cleared on subscriber exit. | Starting once and warming up cannot cover subsequent restarts. Ten replacements do not establish whether memory growth levels off. |
| Adding viewers and a 2 Hz reader | Across 60 trials, existing readers had no receipt delays over 10 ms during viewer joins or departures. With a slow reader, the second continuous Zenoh reader missed frame 0 in 10 of 12 trials. New Zenoh viewers saw first-image delays over 10 ms in 128 of 132 joins. | Test first-frame delivery separately from steady delivery. The slow reader kept the latest image while its receive callback remained active. |

The image measurements with shared memory describe an experimental configuration. Its small median saving did not justify first-frame delays, missed frames and unresolved memory growth on publisher restarts. The socket configuration avoids that switch. These experiments do not guarantee lossless delivery or a deadline for live camera data.

## What to keep testing

[Camera restart timing remains open (#130)](https://github.com/yoonheeh/homebot/issues/130). In a Mac test after a publisher restart, the depth reader skipped a sample even though the publisher reported a successful send. Frame timing jitter reached 18.1 ms against the 15 ms limit. The logs do not establish where the sample was lost. This host test is separate from the Firefly measurements above.

Keep [the C++ to Python exchange test](../../examples/zenoh/exchange_test.py) in the host suite. It exercises both programs and checks payload bytes. Continue testing the actual publisher and readers for recovery, stale frames, startup loss, resource release and progress when another reader slows down. Before enabling shared memory for long-running readers, establish whether retained memory stabilizes and how the application handles first-frame delays and missing frames.

## Reproduce the measurements

Each linked directory contains the commands and recorded results for that revision. Use a separate checkout at the linked commit for each study, including its build files and dependencies. For the two closed PRs, fetch the corresponding head with `git fetch origin refs/pull/112/head` or `git fetch origin refs/pull/113/head` and check out the full commit linked below. Run the commands in that revision’s README. Reserve Firefly before running board measurements.

- [Isolated and concurrent benchmarks, including raw traces](https://github.com/yoonheeh/homebot/tree/773d9e1bdbb5e92735fd9d6fa42e6e963bc68983/mechanism/common/ipc_benchmark) · [original isolated runs](https://github.com/yoonheeh/homebot/pull/79) · [startup follow-up covering all 26 streams](https://github.com/yoonheeh/homebot/pull/107). The original isolated summaries lack frame IDs. PR #107 reports the separate 14-start diagnostic alongside the 12 concurrent image traces.
- [Recovery after restarts and joins](https://github.com/yoonheeh/homebot/tree/b3dd165fba86e3f07b5732b8111375ded40ff2de/mechanism/common/ipc_benchmark/zenoh-reconnect) · [#112](https://github.com/yoonheeh/homebot/pull/112)
- [Multiple readers and slow consumption](https://github.com/yoonheeh/homebot/tree/675c218d26d7766e61cdc6b3f74b69ca84f424a2/mechanism/common/ipc_benchmark/zenoh-subscribers) · [#113](https://github.com/yoonheeh/homebot/pull/113)
