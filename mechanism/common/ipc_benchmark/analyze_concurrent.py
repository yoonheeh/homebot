"""Recompute concurrent measurements from the paired event logs."""

import collections
import gzip
import json
import statistics
import sys
from pathlib import Path

from run_concurrent import CASES, MODES, schedule


def require(condition, message):
    if not condition:
        raise ValueError(message)


def phase(kind, send, arrivals, ids, size):
    received = [i for i in arrivals if i in ids]
    delays = [arrivals[i] - send[i] for i in received]
    events = [(send[i], 1) for i in ids] + [(arrivals[i], -1) for i in received]
    peak = pending = 0
    for _, delta in sorted(events, key=lambda e: (e[0], -e[1])):
        pending += delta
        peak = max(peak, pending)
    missing = sorted(set(ids) - arrivals.keys())
    result = dict(
        sent=len(ids),
        received=len(received),
        missing=missing,
        loss_alert=bool(missing),
        loss_fraction=len(missing) / len(ids) if ids else None,
        peak=peak,
        end=pending,
        bytes_per_second=0,
        jitter_ns=None,
        p50_ns=None,
        p95_ns=None,
        p99_ns=None,
        max_ns=None,
    )
    if not delays:
        return result
    ordered = sorted(delays)
    for p in (50, 95, 99):
        result[f"p{p}_ns"] = ordered[(len(ordered) * p - 1) // 100]
    result["max_ns"] = ordered[-1]
    result["max_id"] = received[delays.index(ordered[-1])]
    elapsed = arrivals[received[-1]] - send[ids.start]
    result["bytes_per_second"] = len(delays) * size * 1e9 / elapsed if elapsed else None
    if len(delays) > 1:
        result["jitter_ns"] = statistics.mean(
            abs(x - y) for x, y in zip(delays, delays[1:])
        )
    if kind == "wheel":
        result.update(
            p99_alert=result["p99_ns"] >= 2000000, max_alert=ordered[-1] >= 5000000
        )
    return result


def metrics(kind, send, recv, cutoff, size, link, shared):
    arrivals = {}
    result = dict(
        fallback=[],
        late=[],
        duplicates=[],
        reordered=[],
        spikes=[],
        transitions=[],
        first_shm=None,
        first_frames=[],
    )
    last = -1
    previous = None
    highest = -1
    for i, stamp, t, backing in recv:
        require(
            0 <= i < len(send) and stamp == send[i] and t >= max(stamp, last),
            "foreign or invalid receipt",
        )
        require(backing in (0, 1) and (not backing or shared), "unexpected SHM")
        path = "shm" if backing else link
        if path != previous:
            result["transitions"].append([i, t, path])
            previous = path
        if backing and result["first_shm"] is None:
            result["first_shm"] = i
        if shared and not backing:
            result["fallback"].append(i)
        last = t
        if i < 2:
            result["first_frames"].append([i, stamp, t, path, t - stamp])
        if kind != "wheel" and t - stamp > 10000000:
            result["spikes"].append(
                [i, stamp, t, path, t - stamp, "cold" if i < 2 else "steady"]
            )
        if t > cutoff:
            result["late"].append(i)
        elif i in arrivals:
            result["duplicates"].append(i)
        else:
            if i < highest:
                result["reordered"].append(i)
            highest = max(highest, i)
            arrivals[i] = t
    result["no_shm_delivery"] = shared and result["first_shm"] is None
    result["block_shm"] = bool(result["spikes"]) or result["no_shm_delivery"]
    for name, ids in [
        ("all", range(len(send))),
        ("cold", range(min(2, len(send)))),
        ("steady", range(2, len(send))),
    ]:
        result[name] = phase(kind, send, arrivals, ids, size)
    return result


def missed_periods(send, start, hz):
    return [
        i
        for i, t in enumerate(send)
        if t < start + i * 10**9 // hz or t >= start + (i + 1) * 10**9 // hz
    ]


def analyze(trial, seconds=300):
    mode = trial["mode"]
    streams = trial["streams"]
    require(
        len(streams) == 3 and len({s["endpoint"] for s in streams}) == 3,
        "missing or reused endpoint",
    )
    result = {}
    pids = set()
    for index, (s, (kind, size, hz)) in enumerate(zip(streams, CASES)):
        transport = MODES[mode][int(index != 0)]
        summary = s["summary"]
        send = s["send"]
        endpoint = s["endpoint"]
        sender = s["sender"]
        receiver = summary["receiver_pid"]
        pids.update([sender, receiver])
        require(
            s["status"] == 0
            and s["kind"] == kind
            and summary["transport"] == transport
            and summary["rate_hz"] == hz
            and summary["payload_bytes"] == size
            and len(send) == summary["sent"] == seconds * hz,
            "incorrect schedule",
        )
        require(
            summary["sender_pid"] == sender
            and s["ready"] == dict(pid=sender, sender=sender, endpoint=endpoint)
            and s["peer"] == dict(pid=receiver, sender=sender, endpoint=endpoint),
            "crossed pair",
        )
        require(
            trial["start"] == s["start"] <= send[0]
            and send == sorted(send)
            and send[-1] <= s["cutoff"],
            "bad clock",
        )
        shared = transport == "zenoh_shm"
        link = {"zeromq": "ipc", "zenoh_uds": "uds"}.get(transport, "tcp")
        path = s["path"]
        if link == "ipc":
            require(
                endpoint.startswith("ipc:///tmp/") and path is None,
                "wrong IPC endpoint",
            )
        else:
            prefix = "tcp/127.0.0.1:" if link == "tcp" else "unixsock-stream/"
            require(
                path["src"] == endpoint
                and endpoint.startswith(prefix)
                and path["dst"].startswith(prefix)
                and path["negotiated_shm"] == shared,
                "wrong Zenoh path",
            )
            if link == "tcp":
                require(endpoint == prefix + str(27391 + index), "wrong TCP port")
        m = metrics(kind, send, s["receive"], s["cutoff"], size, link, shared)
        if path:
            count = sum(r[3] for r in s["receive"])
            require(
                count == path["shm"]
                and len(s["receive"]) - count == path["socket"]
                and m["fallback"] == path["socket_ids"],
                "path counts disagree",
            )
        require(
            m["all"]["received"] == summary["received"], "summary disagrees with events"
        )
        require(
            min(s["cpu"][k] for k in ("sender_cpu_ns", "receiver_cpu_ns")) > 0,
            "missing process CPU",
        )
        m.update(
            cpu=s["cpu"],
            transport=transport,
            first=send[0],
            last=send[-1],
            outside_period=missed_periods(send, trial["start"], hz),
            largest_gap_ns=max(y - x for x, y in zip(send, send[1:])),
            per_second=dict(
                collections.Counter((x - trial["start"]) // 1000000000 for x in send)
            ),
        )
        result[kind] = m
    span = min(m["last"] for m in result.values()) - max(
        m["first"] for m in result.values()
    )
    require(span > 0 and len(pids) == 6, "no common interval or reused process")
    return dict(mode=mode, streams=result, common_ns=span, load=trial["load"])


def report(directory, smoke=False):
    trials = []
    for f in sorted(directory.glob("*/trial.json*")):
        with (gzip.open if f.suffix == ".gz" else open)(f, "rt") as source:
            trial = json.load(source)
        require(
            trial["trial"] == f.parent.name
            and trial["board"] == ["firefly", "aarch64"]
            and trial["smoke"] == smoke
            and not trial["segments"]
            and trial["load"][0][0] < trial["start"] < trial["load"][-1][0],
            "invalid provenance",
        )
        trials.append(dict(trial=trial["trial"], **analyze(trial, 2 if smoke else 300)))
    require(
        [t["mode"] for t in trials] == (list(MODES) if smoke else schedule()),
        "incomplete schedule",
    )
    return trials


if __name__ == "__main__":
    print(json.dumps(report(Path(sys.argv[1]), "--smoke" in sys.argv), indent=2))
