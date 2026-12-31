# ADR-002 — Keep the Firefly communication experiments available for replay

**2026-12-31 · Experiment retention decided · Production migration pending**

Keep the existing ZeroMQ wheel and camera streams in place while we decide whether to migrate them. Preserve the experiments at the revisions below. A developer can reproduce the comparison without adding the two new benchmark suites to every checkout and pre-push run.

## Why we compared the transports

Zenoh could let a camera publisher and its readers use the same data names as processes move between machines. We measured the cost of local delivery on Firefly before committing to that change. These tests used synthetic payloads and local endpoints. They do not measure remote routing, real camera capture or a full localization workload.

## What changed the decision

| Firefly workload | Observation | Implication |
|---|---|---|
| Wheel commands at 50 Hz | Across three five-minute runs per configuration with both cameras active, ZeroMQ had the lowest median wheel p99 at 0.799 ms. All 270,000 scheduled messages across the three streams and four configurations arrived. | The current wheel transport performed well under concurrent camera traffic. |
| RGB at 15 Hz and depth at 10 Hz | In isolated runs, Zenoh with shared memory reduced median RGB latency from 1.874 to 1.527 ms and depth from 2.084 to 1.861 ms versus ZeroMQ. ZeroMQ used less process CPU. | The typical image arrived sooner, but the saving was under 0.4 ms per frame. |
| Starting a camera stream | In 14 isolated diagnostic starts and 12 concurrent image streams, frame 0 used TCP. Frame 1 was the first shared-memory image and the slowest. No later image took over 10 ms to arrive. | The spike coincided with first use. The tests did not isolate the internal cause. |
| Restarting or joining | All 240 events recovered. The first shared-memory image took over 10 ms in 210 events. After ten publisher replacements, each surviving subscriber retained 193–194 MiB more pages classified as private. Segments rose from 4 to 24 and cleared on subscriber exit. | Starting once and warming up cannot cover subsequent restarts. Ten replacements do not establish whether memory growth levels off. |
| Adding viewers and a 2 Hz reader | Across 60 trials, existing readers had no receipt delays over 10 ms during viewer joins or departures. With a slow reader, the second continuous Zenoh reader missed frame 0 in 10 of 12 trials. New viewers saw first-image delays over 10 ms in 128 of 132 joins. | Test first-frame delivery separately from steady delivery. The slow reader kept the latest image while its receive callback remained active. |

## What to keep testing

Keep [the C++ to Python exchange test](../../examples/zenoh/exchange_test.py) in the host suite. It exercises both programs and checks payload bytes. If the production streams move to Zenoh, test the actual publisher and readers for recovery, stale frames, startup loss, resource release and progress when another reader slows down. Before enabling shared memory for long-running readers, establish whether retained memory stabilizes and how the application handles first-frame delays and missing frames.

## Reproduce the measurements

Each linked directory contains the commands and recorded results for that revision. Use a separate checkout at the linked commit for replay. Reserve Firefly before running board measurements.

- [Isolated and concurrent benchmarks, including raw traces](https://github.com/yoonheeh/homebot/tree/773d9e1bdbb5e92735fd9d6fa42e6e963bc68983/mechanism/common/ipc_benchmark) · [startup follow-up](https://github.com/yoonheeh/homebot/pull/79). The original isolated summaries lack frame IDs. The startup finding comes from a separate diagnostic.
- [Recovery after restarts and joins](https://github.com/yoonheeh/homebot/tree/b3dd165fba86e3f07b5732b8111375ded40ff2de/mechanism/common/ipc_benchmark/zenoh-reconnect) · [#112](https://github.com/yoonheeh/homebot/pull/112)
- [Multiple readers and slow consumption](https://github.com/yoonheeh/homebot/tree/675c218d26d7766e61cdc6b3f74b69ca84f424a2/mechanism/common/ipc_benchmark/zenoh-subscribers) · [#113](https://github.com/yoonheeh/homebot/pull/113)

After the production decision, retire the original benchmark directory from the active tree. The pinned revisions above preserve its history.
