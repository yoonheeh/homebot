"""Recompute per-event results and compare matched first connections."""

import gzip
import json
import sys
from collections import defaultdict
from statistics import median

from run import CASES, analyze, require_success


def ms(values):
    return [round(v / 1e6, 3) for v in values if v is not None]


def describe(values):
    return [min(values), median(values), max(values)] if values else []


def performance(rows):
    first_shm = [r["first_shm"] for r in rows if r["first_shm"]]
    delays = [r["delays_ns"] for r in rows]
    return dict(
        events=len(rows),
        recovered=sum(bool(r["valid"]) for r in rows),
        shm=len(first_shm),
        first_ms=describe(ms(r["recovery_ns"] for r in rows)),
        shm_ms=describe(ms(r["shm_ns"] for r in rows)),
        first_shm_delay_ms=describe(ms(r["t"] - r["sent"] for r in first_shm)),
        first_shm_over_10ms=sum(r["t"] - r["sent"] > 10000000 for r in first_shm),
        first20_over_10ms=sum(t > 10000000 for d in delays for t in d),
        first20_max_ms=[
            max(ms(d[i] for d in delays if len(d) > i), default=None) for i in range(20)
        ],
        short=sum(len(d) < 20 for d in delays),
        socket=sum(len(r["socket_ids"]) for r in rows),
        gap_ms=describe(ms(t for r in rows for t in r["gaps_ns"])),
        **{
            k: sum(len(r.get(k, [])) for r in rows)
            for k in ("during_shutdown", "before_first", "missing", "anchor_missing")
        },
        **{
            k: sum(r[k] for r in rows)
            for k in ("valid", "stale", "duplicates", "corrupt", "reordered", "errors")
        },
    )


def resources(run):
    survivor = str(run["events"][0]["sub" if run["case"] == "publisher" else "pub"])
    samples = run["samples"]
    live = [s["kib"].get(survivor) for s in samples if s["phase"] == "observed"]

    def series(*keys):
        return [sum(m[k] for k in keys) if m else None for m in live]

    zenoh = [
        [v for name, v in s["segments"].items() if name.endswith(".zenoh")]
        for s in samples
    ]
    return dict(
        rss_kib=series("Rss"),
        private_kib=series("Private_Clean", "Private_Dirty"),
        shared_kib=series("Shared_Clean", "Shared_Dirty"),
        pss_kib=series("Pss"),
        segments=[len(z) for z in zenoh],
        bytes=[sum(size for _, size in z) for z in zenoh],
    )


def continuity(run, require_shm=True):
    """Also check traffic between event boundaries, including the original reader."""
    require_success(run)
    sends = {}
    arrivals = defaultdict(list)
    for p in run["peers"]:
        for r in p["rows"]:
            if r["kind"] == "tx":
                key = (r["gen"], r["id"])
                if r["rc"] or key in sends:
                    raise ValueError("failed or repeated send")
                sends[key] = r["t"]
            elif r["kind"] == "rx":
                arrivals[p["pid"]].append(r)
            elif r["links"] and (
                (require_shm and not r["negotiated"])
                or any(
                    not ep.startswith("tcp/127.0.0.1:")
                    for pair in r["links"]
                    for ep in pair.values()
                )
            ):
                raise ValueError("unexpected link or negotiation")
    for frames in arrivals.values():
        previous = None
        for r in frames:
            key = (r["gen"], r["id"])
            if (
                not r["valid"]
                or r["length"] != run["size"] + 16
                or r["t"] < r["sent"]
                or sends.get(key) != r["sent"]
                or (previous and key <= previous)
            ):
                raise ValueError("invalid, stale or duplicate receipt")
            previous = key
    first = run["events"][0]
    original = arrivals[first["sub"]]
    result = dict(sends=len(sends), receipts=sum(map(len, arrivals.values())))
    # Include the last receipt before the request, even during the drain interval.
    interruption = []
    for prior, event in zip(run["events"], run["events"][1:]):
        before = arrivals[prior["anchor"] or prior["sub"]]
        after = arrivals[event["anchor"] or event["sub"]]
        last = max(r["t"] for r in before if r["t"] < event["start"])
        first_next = min(
            r["t"]
            for r in after
            if r["t"] >= event["start"] and r["gen"] == event["gen"]
        )
        interruption.append(first_next - last)
    result["boundary_ms"] = ms(interruption)
    if run["case"] == "join":
        for event in run["events"][1:]:
            if not original[0]["t"] < event["start"] < event["end"] < original[-1]["t"]:
                raise ValueError("reader did not span join")
        result.update(
            original_gaps=sum(
                b["id"] - a["id"] - 1 for a, b in zip(original, original[1:])
            ),
            original_later_over_10ms=sum(
                r["t"] - r["sent"] > 10000000
                for r in original
                if r["t"] >= run["events"][1]["start"]
            ),
        )
    return result


def observed_continuity(run):
    # A negative result is still a measurement. Keep the strict host assertions.
    try:
        return continuity(run)
    except (AssertionError, ValueError) as error:
        return dict(
            failure=str(error),
            timeouts=[e["index"] for e in run["events"] if e.get("timeout")],
        )


def report(path):
    groups = defaultdict(list)
    with (gzip.open if path.endswith(".gz") else open)(path, "rt") as src:
        for line in src:
            run = json.loads(line)
            if analyze(run) != run["summary"]:
                raise ValueError("summary differs from peer logs")
            groups[run["size"], run["case"]].append(run)
    for size in (384000, 614400):
        for case in CASES:
            runs = groups[size, case]
            if sorted(r["round"] for r in runs) != [0, 1, 2] or any(
                len(r["events"]) != 11 for r in runs
            ):
                raise ValueError((size, case, "incomplete"))
            yield dict(
                size=size,
                case=case,
                errors=[r["errors"] for r in runs],
                initial=performance([r["summary"][0] for r in runs]),
                later=performance([s for r in runs for s in r["summary"][1:]]),
                continuity=[observed_continuity(r) for r in runs],
                memory=[resources(r) for r in runs],
            )


if __name__ == "__main__":
    for group in report(sys.argv[1]):
        print(json.dumps(group))
