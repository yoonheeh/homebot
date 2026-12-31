# Does Zenoh resume camera delivery after a peer changes?

**After ten publisher replacements, the surviving subscriber held 193–194 MiB more private pages.** In each of six runs the number of Zenoh segments climbed from 4 to 24, two per replacement, reaching 198,991,872 bytes. All disappeared when the subscriber exited. This shows retention over ten replacements. Longer runs are needed to tell whether it plateaus. Investigate mapping lifetime before migrating long-running camera readers.

**The first shared-memory frame exceeded 10 ms on 210 of 240 changes** and all 24 first connections. Every case recovered without reopening a surviving session. Publisher replacements and fresh connections delivered frame zero over TCP, then used SHM. Replacement subscribers and new viewers started directly on SHM. The original join reader had no sequence holes or frames over 10 ms from the first join onward. The spike affected the newcomer.

### Recovery and first-frame delays on Firefly

Times in milliseconds. Each row compares three fresh connections with 30 events. First valid and first SHM are median elapsed times from event start. Delay is the median and maximum send-to-receive time of the first SHM frame. The last column counts accepted sends without a corresponding receipt before the first fresh frame across the 30 events.

| Workload and event | Fresh first valid | First valid | First SHM | Delay median / max | Over 10 ms | Before first |
|---|---:|---:|---:|---:|---:|---:|
| RGB graceful | 75.7 | 1063.6 | 1063.6 | 20.3 / 24.1 | 28 | 451 |
| RGB abrupt | 55.3 | 1060.0 | 1060.0 | 10.6 / 22.9 | 28 | 450 |
| RGB publisher | 56.5 | 72.4 | 168.8 | 28.6 / 49.8 | 30 | 0 |
| RGB join | 72.1 | 87.7 | 87.7 | 10.3 / 20.9 | 18 | 18 |
| Depth graceful | 58.9 | 1080.3 | 1080.3 | 11.3 / 23.4 | 29 | 300 |
| Depth abrupt | 82.4 | 1083.9 | 1083.9 | 11.4 / 22.6 | 30 | 300 |
| Depth publisher | 55.2 | 71.5 | 198.6 | 33.2 / 55.1 | 30 | 0 |
| Depth join | 48.8 | 53.5 | 53.5 | 10.3 / 20.0 | 17 | 3 |

The longest interval from the last receipt before a request to the next receipt across the change was 1142 / 1122 ms for graceful replacement, 1155 / 1222 ms for abrupt replacement and 129 / 156 ms for publisher replacement (RGB / depth). For joins this interval on the persistent reader peaked at 68 / 101 ms. See boundary_ms for each event and gaps_ns for subsequent intervals.

Subscriber replacements took about a second to receive anything. Eight RGB and one depth send preceded replacement launch during graceful shutdown. Other missed sends were during connection or subscription setup. All 264 observations supplied 20 valid delays. One additional frame exceeded 10 ms. On the fresh RGB connection in publisher round zero, the third frame took 11.408 ms. All other delays above 10 ms in those vectors were on the first SHM frame. Within each observation there were no missing IDs after delivery began. Across 7,467 successful puts and 7,269 receipts (including the second reader and traffic between events), no invalid, duplicate, reordered or stale frames were detected. The two totals cover different numbers of active readers.

### Resident memory and leftover files

The subscriber gained 197,564–198,796 KiB classified private and 64–192 KiB classified shared. Proportional resident memory grew 197,596–198,830 KiB. Linux can classify a shared mapping as private when only one process maps its pages. These measurements do not identify heap allocations or establish the cause. In the other scenarios the publisher gained 400–692 KiB private over ten events. Segment counts peaked at four for subscriber restarts and five for joins.

One or two segments remained a second after exit in each of the 18 runs that retained a publisher. The following runs include these in their starting samples. The final 1,310,720-byte segment (inode 449) was absent before the final run and persisted through its last sample. After verifying ownership, inode, size and no users, we removed only that object. Zero Zenoh segments remained. Network listeners, routes and device state matched before and after.

[Raw records](results/raw.jsonl.gz) were collected on firefly (Linux aarch64) on 2026-12-31 at revision 19f2d0cc72a4424c56108ee645e653527c294a44. SHA-256 of the uncompressed file is `5df2e178dff5e131f6963ce302365ddf2f71837e1a72468e1efef7ef961a1251`. The recorded runner hash identifies that revision. A later cleanup fix ensures all children are reaped even if reading another peer’s log fails. The peer and successful measurement sequence are unchanged. [Board observations and cleanup counts](results/board.txt) include the process lists, vmstat output, matching network snapshot digests and the remaining segment before and after cleanup. The exclusive board showed 99–100% idle, zero swap traffic and zero I/O wait in the four live vmstat samples before and after the batch. No competing job was observed. Recompute all eight groups with the command below. Time triples are minimum, median and maximum. Memory arrays follow sample order.

```sh
p=mechanism/common/ipc_benchmark/zenoh-reconnect
python3 -B "$p/report.py" "$p/results/raw.jsonl.gz"
```

## Repeat the study

Use the repository root, Bazel 9.4.0 and [Firefly SSH configuration](../README.md#set-up-firefly-access).
Follow [the board instructions](../../../../.agents/skills/firefly-board/SKILL.md) to check availability, claim exclusive access, verify identity and check for other work.
Only use an isolated Firefly with no existing Zenoh processes or segments. No camera or robot service participates.

```sh
p=mechanism/common/ipc_benchmark/zenoh-reconnect
export USE_BAZEL_VERSION=9.4.0
bazel test --jobs=1 --lockfile_mode=off //$p:recovery_test
bazel build --jobs=1 --config=arm64 --nostamp --lockfile_mode=off //$p:peer
board() { ssh -F config/firefly.ssh homebot-firefly "$@"; }
d=$(board 'mktemp -d /tmp/gh84.XXXXXXXX')
scp -F config/firefly.ssh bazel-bin/$p/peer $p/run.py homebot-firefly:$d/
shasum -a 256 bazel-bin/$p/peer $p/run.py
board "cd $d && sha256sum peer run.py"
board 'uptime; ps -eo pid,user,etime,stat,pcpu,comm --sort=-pcpu; vmstat 1 5'
```

Check that both hashes match and the board is idle. Start from a clean commit. The runner creates a new file and writes one JSON line per completed group of ten events.

```sh
board "cd $d && python3 -B run.py ./peer raw.jsonl $(git rev-parse HEAD)"
board 'uptime; ps -eo pid,user,etime,stat,pcpu,comm --sort=-pcpu; vmstat 1 5'
scp -F config/firefly.ssh homebot-firefly:$d/raw.jsonl ./raw.jsonl
python3 -B "$p/report.py" raw.jsonl
```

Check the process list, listeners and remaining segments before cleanup. Confirm the local copy against the remote SHA-256. Remove only the three named files in your private directory, remove that empty directory and release your claim. The runner never sweeps system-wide shared memory.

## What a record means

Each of three rounds runs RGB (384000 bytes at 15 Hz) then depth (614400 at 10 Hz). For each workload, four independent pairs start fresh. Event zero measures first connection. Events 1–10 repeat the same operation on the surviving session.

| Case | Operation at event start | Continues running |
|---|---|---|
| stop | Close subscriber stdin, wait for orderly exit, start replacement | Publisher |
| kill | Send subscriber SIGKILL, wait for exit −9, start replacement | Publisher |
| publisher | Close publisher stdin, wait for orderly exit, start replacement | Subscriber |
| join | Start a second subscriber, then close it after observation | Publisher and original subscriber |

Zenoh C 1.10.2 uses TCP loopback on a per-run port with multicast and gossip off. Automatic shared memory (SHM) uses a 16 MiB pool and 4096-byte threshold.
Like [the earlier benchmark](../README.md), the subscriber listens and the publisher connects for restarts. Here the client uses connect timeout −1 and exit-on-failure false to allow automatic retry. Only the first match gates publication. The publisher keeps calling put even without a reader. For joins the publisher listens so both clients connect directly. Each peer calls z_open once. Compare process start, PID and Zenoh ID in state records, including the live link endpoints and negotiated SHM flag.

Times use CLOCK_MONOTONIC nanoseconds on one machine except UTC run boundaries. Event start precedes the stop request or launch. Recovery ends at the first valid fresh receipt. A 16-byte header carries publisher generation, sequence starting at zero and send time. Delay starts before copying the frame into the send buffer and ends after the callback checks its backing and copies bytes, before validation. Every payload byte must equal (31 × generation + sequence) modulo 251. This differs from the earlier queue-based receiver. The actual path comes from z_bytes_as_loaned_shm for each receipt, independently of negotiation. A zero put return records local acceptance only.

The runner waits up to five seconds for initial state per process and eight seconds for 20 valid frames after launch. It requests final state with a one-second deadline per peer and allows 150 ms for receipts of sends through event end. Shutdown allows two seconds before forced termination and another two to reap. Raw peer logs include traffic between events. The summary counts IDs sent before the first valid receipt separately from holes after delivery begins. The first group includes sends before replacement launch and during discovery. The original join reader is checked against the same sends. Each ordered delay vector includes the first valid frame. The 10 ms comparison is descriptive.

Linux smaps_rollup supplies KiB per process. Compare the same surviving process at each observed phase, starting at event zero. Private and shared totals each sum clean and dirty pages. PSS divides shared pages among mappings. File records give inode and size in bytes under /dev/shm. Samples include before startup, transitions, exit and one second after exit. They cannot rule out transient allocations or slower leaks.

The host test uses real TCP peers without SHM and checks process recovery, byte validation and cleanup under deadlines. It includes malformed records, a damaged live payload, a suspended process and a failed launch. Host timing never sets a Firefly performance limit.
