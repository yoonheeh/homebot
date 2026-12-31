"""Recompute subscriber results from the original process logs."""

import argparse
import gzip
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from run import IMAGES, SECOND, schedule


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def events(rows, kind):
    return [r for r in rows if r["event"] == kind]


def intervals(samples):
    return [b - a for a, b in zip(samples, samples[1:])]


def stats(values):
    ordered = sorted(values)
    if not ordered:
        return {"count": 0}
    return dict(
        count=len(values),
        min=ordered[0],
        max=ordered[-1],
        **{
            f"p{p}": ordered[math.ceil(len(values) * p / 100) - 1] for p in (50, 95, 99)
        },
    )


def cpu(rows):
    require(
        rows[0]["event"] == "start" and rows[-1]["event"] == "exit",
        "incomplete process",
    )
    elapsed = rows[-1]["time"] - rows[0]["time"]
    used = rows[-1]["cpu"] - rows[0]["cpu"]
    return dict(cpu_ns=used, elapsed_ns=elapsed, cpu_percent=100 * used / elapsed)


def retained(samples):
    # A single publication can back several live loans. Count its image once.
    active = Counter()
    peak = 0
    timeline = []
    for timestamp, delta, frame in sorted(samples):
        active[frame] += delta
        if not active[frame]:
            del active[frame]
        peak = max(peak, len(active))
        timeline.append((timestamp, len(active)))
    require(not active, "unreleased sample")
    return peak, timeline


def viewer_events(run):
    changes = []
    for name, rows in run["logs"].items():
        if not name.startswith("viewer"):
            continue
        times = {r["event"]: r["time"] for r in run["events"] if r.get("name") == name}
        arrivals = events(rows, "receive")
        require(arrivals, f"{name} never received")
        tail = 2 * SECOND // run["hz"]
        changes.extend(
            [
                (name, "join", times["launch"], arrivals[0]["arrival"] + tail),
                (
                    name,
                    "leave",
                    times["disconnect"],
                    events(rows, "exit")[0]["time"] + tail,
                ),
            ]
        )
    return sorted(changes, key=lambda x: x[2])


def timing(rows):
    d = [r["arrival"] - r["sent"] for r in rows]
    return dict(
        latency_ns=stats(d),
        over10ms=sum(x > 10_000_000 for x in d),
        jitter_ns=statistics.mean(map(abs, intervals(d))) if len(d) > 1 else None,
    )


def event_delays(received, changes):
    windows = defaultdict(list)
    spikes = []
    for r in received:
        s, a = r["sent"], r["arrival"]
        matches = [
            (who, kind, s - left, a - left)
            for who, kind, left, right in changes
            if s <= right and a >= left
        ]
        preceding = [
            kind
            for _, kind, left, right in changes
            if 2 * left - right <= s and a < left
        ]
        labels = {m[1] for m in matches} | {"before_" + kind for kind in preceding}
        for label in labels or {"other"}:
            windows[label].append(r)
        if a - s > 10_000_000:
            nearest = min(changes, key=lambda c: abs(c[2] - s), default=None)
            spikes.append(
                dict(
                    id=r["id"],
                    delay_ns=a - s,
                    labels=sorted(labels),
                    matches=matches,
                    nearest=[*nearest[:2], s - nearest[2], a - nearest[2]]
                    if nearest
                    else None,
                )
            )
    return {k: timing(v) for k, v in windows.items()}, spikes


def reader(run, name, rows, sent, changes, loans):
    received = events(rows, "receive")
    ids = [r["id"] for r in received]
    require(ids and len(set(ids)) == len(ids), f"{name} silent or duplicate IDs")
    require(
        all(
            r["valid"] and sent[r["id"]] == r["sent"] and r["bytes"] == run["size"] + 16
            for r in received
        ),
        name + " invalid payload or header",
    )
    links = events(rows, "link")[0]
    paths = Counter(r["path"] for r in received)
    if run["mode"] == "zenoh":
        require(
            links["negotiated"]
            and links["links"][0]["dst"].startswith("tcp/")
            and paths["shm"],
            name + " SHM unverified",
        )
    else:
        require(
            links["endpoint"].startswith("ipc://") and paths == {"ipc": len(ids)},
            name + " IPC unverified",
        )

    start, end = run["start"], run["end"]
    if name.startswith("viewer"):
        start = events(rows, "ready")[0]["time"]
        end = next(c[2] for c in changes if c[:2] == (name, "leave"))
    expected = {i for i, t in sent.items() if start <= t < end}
    if not name.startswith("viewer"):
        expected = set(sent)
    arrivals = [r["arrival"] for r in received]
    result = dict(
        **cpu(rows),
        **timing(received),
        paths=paths,
        bytes_per_second=sum(start <= a < end for a in arrivals)
        * run["size"]
        * SECOND
        / (end - start),
        missing=sorted(expected - set(ids)),
        outside=sorted(set(ids) - expected),
        reordered=[b for a, b in zip(ids, ids[1:]) if b < a],
        tcp_ids=[r["id"] for r in received if r["path"] == "tcp"],
        gaps_ns=stats(
            intervals([start] + [t for t in arrivals if start <= t <= end] + [end])
        ),
    )
    first = {}
    for r in received:
        first.setdefault(r["path"], r["id"])
    startup = set(first.values()) | {0, 1}
    result["startup_ids"] = sorted(startup.intersection(ids))
    result["startup"] = timing([r for r in received if r["id"] in startup])
    result["later"] = timing([r for r in received if r["id"] not in startup])

    result["windows"], result["spikes"] = event_delays(received, changes)

    # Reconstruct the one-frame application queue, including discarded samples.
    held = None
    ages = []
    times = []
    drops = []
    busy = [0, 0, 0]
    for row in rows:
        kind = row["event"]
        if kind == "receive":
            require(held is None and row["depth"] == 1, "overlapping holds")
            held = row
        elif kind in ("drop", "take", "discard"):
            require(
                held and held["id"] == row["id"] and row["depth"] == 0,
                "release mismatch",
            )
            left, right = held["held_since"], row["end"]
            for part in range(3):
                busy[part] += max(
                    0,
                    min(right, start + (end - start) * (part + 1) // 3)
                    - max(left, start + (end - start) * part // 3),
                )
            if held["path"] == "shm":
                loans.extend([(left, 1, row["id"]), (right, -1, row["id"])])
            if kind == "take":
                require(
                    row["pixel"] == ((16 * 31) ^ row["id"] ^ (row["id"] >> 8)) % 256,
                    "consumed pixel",
                )
                times.append(right)
                ages.append(right - held["sent"])
            else:
                drops.append(row["id"])
            held = None
    require(held is None and times, "queue failed to drain")
    result.update(
        frame_age_ns=stats(ages),
        take_interval_ns=stats(intervals(times)),
        consumption_hz=(len(times) - 1) * SECOND / (times[-1] - times[0])
        if len(times) > 1
        else None,
        outside_take_count=sum(not start <= t < end for t in times),
        dropped_ids=drops,
        peak_depth=1,
        final_depth=0,
        mean_depth_by_third=[3 * x / (end - start) for x in busy],
    )
    result["age_by_third_ns"] = [
        stats(
            [
                age
                for t, age in zip(times, ages)
                if min(2, max(0, 3 * (t - start) // (end - start))) == part
            ]
        )
        for part in range(3)
    ]
    if name == "slow":
        result["take_offset_ns"] = stats(
            [t - start - i * SECOND // 2 for i, t in enumerate(times, 1)]
        )
    consumed = [
        dict(id=r["id"], arrival=r["end"], sent=sent[r["id"]])
        for r in events(rows, "take")
    ]
    result["age_windows"], result["age_spikes"] = event_delays(consumed, changes)
    result["flags"] = flags(result, name, run["hz"], run["seconds"])
    if name in ("a", "b"):
        result["event_stats"] = phase_stats(received, changes)
    return result


def phase_stats(rows, changes):
    # Count a send that spans a join even if the frame is delivered much later.
    grouped = defaultdict(list)
    for row in rows:
        sent, arrival = row["sent"], row["arrival"]
        for who, kind, left, right in changes:
            if sent <= right and arrival >= left:
                grouped[who + "_" + kind].append(row)
            if 2 * left - right <= sent and arrival < left:
                grouped[who + "_before_" + kind].append(row)
    return {
        who + "_" + phase: timing(grouped[who + "_" + phase])
        for who, kind, _, _ in changes
        for phase in (kind, "before_" + kind)
    }


def flags(result, name, hz, duration):
    notices = []
    if result["missing"] or result["reordered"]:
        notices.append("missing or reordered")
    if name == "slow":
        if result["frame_age_ns"]["count"] != 2 * duration:
            notices.append("missed slow consumption")
    elif result["dropped_ids"]:
        notices.append("unexpected application drops")
    if result["gaps_ns"]["max"] > 2 * SECOND / hz:
        notices.append("silence over two publication periods")
    for label, series in (
        ("mean depth", result["mean_depth_by_third"]),
        ("median age", [x.get("p50") for x in result["age_by_third_ns"]]),
    ):
        if None not in series and series[0] < series[1] < series[2]:
            notices.append(label + " increased across thirds")
    return notices


def ranges(trials):
    values = defaultdict(list)
    for (_, image, case, mode), t in trials.items():
        for name, r in t["readers"].items():
            if name.startswith("viewer"):
                continue
            values["-".join((image, case, mode, name))].append(
                {
                    "later_max_ns": r["later"]["latency_ns"]["max"],
                    "later_p99_ns": r["later"]["latency_ns"]["p99"],
                    "cpu_percent": r["cpu_percent"],
                    "frame_age_p99_ns": r["frame_age_ns"]["p99"],
                    "missing": len(r["missing"]),
                    "over10ms": r["later"]["over10ms"],
                }
            )
    return {
        k: {m: [min(row[m] for row in v), max(row[m] for row in v)] for m in v[0]}
        for k, v in values.items()
    }


def summarize(run):
    require("failure" not in run, run.get("failure"))
    logs = run["logs"]
    hz = run["hz"]
    require((run["size"], hz) == IMAGES[run["image"]], "image format")
    duration = run["seconds"]
    expected = {"pub", "a"}
    if run["case"] != "one":
        expected.add("b")
    if run["case"] in ("slow", "both"):
        expected.add("slow")
    if run["case"] in ("viewer", "both"):
        expected.update(f"viewer{s}" for s in range(5, duration - 2, 5))
    require(set(logs) == expected, "membership")
    sends = events(logs["pub"], "send")
    require([r["id"] for r in sends] == list(range(hz * duration)), "publication count")
    sent = {r["id"]: r["sent"] for r in sends}
    changes = viewer_events(run)
    loans = []
    consumers = {
        n: reader(run, n, rows, sent, changes, loans)
        for n, rows in logs.items()
        if n != "pub"
    }
    result = dict(
        key=run["key"],
        readers=consumers,
        publisher=cpu(logs["pub"]),
        events=changes,
        intervals_ns=stats(intervals(list(sent.values()))),
        send_lateness_ns=stats(
            [t - run["start"] - i * SECOND // hz for i, t in sent.items()]
        ),
        missed_deadlines=[
            i for i, t in sent.items() if t - run["start"] >= (i + 1) * SECOND // hz
        ],
    )
    if run["mode"] == "zenoh":
        peak, timeline = retained(loans)
        pool = [r["pool"] for r in sends]
        result["pool"] = dict(
            capacity=run["pool"],
            states=Counter(r["state"] for r in pool),
            available=stats(
                [r["available"] for r in pool if r["available"] is not None]
            ),
            peak_held_image_bytes=peak * run["size"],
            peak_held_by_third=[
                max(
                    (
                        count
                        for t, count in timeline
                        if part
                        <= 3 * (t - run["start"]) / (run["end"] - run["start"])
                        < part + 1
                    ),
                    default=0,
                )
                for part in range(3)
            ],
        )
    return result


def compare(trials):
    comparisons = {}
    for (repeat, image, case, mode), trial in trials.items():
        comparisons[trial["key"]] = {}
        for control in ("one", "two", "slow", "viewer"):
            if control == case or control in ("slow", "viewer") and case != "both":
                continue
            base = trials[repeat, image, control, mode]
            deltas = {}
            for name in ("a", "b"):
                if name not in base["readers"] or name not in trial["readers"]:
                    continue
                a, b = trial["readers"][name], base["readers"][name]
                deltas[name] = {
                    key: a["later"]["latency_ns"][key] - b["later"]["latency_ns"][key]
                    for key in ("p50", "p95", "p99", "max")
                }
                deltas[name]["over10ms"] = (
                    a["later"]["over10ms"] - b["later"]["over10ms"]
                )
                deltas[name]["missing"] = len(a["missing"]) - len(b["missing"])
            comparisons[trial["key"]][control] = deltas
    return comparisons


def project(rows, changes, offset):
    # Replay the measured viewer intervals at the same elapsed time in a control.
    shifted = [
        (who, kind, left + offset, right + offset) for who, kind, left, right in changes
    ]
    return phase_stats(rows, shifted)


def audit(directory):
    trials = {}
    starts = set()
    controls = {}
    control_takes = {}
    for case in schedule():
        key = "-".join(map(str, case))
        with gzip.open(directory / (key + ".json.gz")) as f:
            run = json.load(f)
        require(
            run["key"] == key
            and tuple(run[k] for k in ("repeat", "image", "case", "mode")) == case,
            key + " identity",
        )
        require(
            run["seconds"] == 60
            and run["host"] == "firefly"
            and run["machine"] == "aarch64",
            key + " environment",
        )
        require(run["start"] not in starts, key + " duplicate")
        starts.add(run["start"])
        trials[case] = summarize(run)
        repeat, image, condition, mode = case
        if condition in ("one", "two", "slow"):
            sent = {r["id"]: r["sent"] for r in events(run["logs"]["pub"], "send")}
            control_takes[case] = {
                n: [
                    dict(sent=sent[r["id"]], arrival=r["end"])
                    for r in events(rows, "take")
                ]
                for n, rows in run["logs"].items()
                if n in ("a", "b")
            }
            controls[case] = (
                run["start"],
                {
                    n: events(rows, "receive")
                    for n, rows in run["logs"].items()
                    if n in ("a", "b")
                },
            )
        else:
            matched = trials[case]["matched_controls"] = {}
            ages = trials[case]["matched_ages"] = {}
            for control in (
                ("one", "two", "slow") if condition == "both" else ("one", "two")
            ):
                origin, readers = controls[repeat, image, control, mode]
                ages[control] = {
                    n: project(rows, trials[case]["events"], origin - run["start"])
                    for n, rows in control_takes[repeat, image, control, mode].items()
                }
                matched[control] = {
                    n: project(rows, trials[case]["events"], origin - run["start"])
                    for n, rows in readers.items()
                }
    return dict(
        trials=list(trials.values()), delta_ns=compare(trials), ranges=ranges(trials)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.directory), separators=(",", ":")))
