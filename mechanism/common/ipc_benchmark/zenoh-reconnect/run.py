"""Run independent Zenoh peers and retain the observations needed for replay."""

import argparse
from contextlib import ExitStack
import json
import os
import hashlib
import platform
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path


def now():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


CASES = ("stop", "kill", "publisher", "join")


class Trial:
    def __init__(self, peer, size, case, fault="", shm=False):
        self.peer, self.size, self.case = peer, size, case
        self.fault, self.shm = fault, shm
        self.children, self.errors, self.events, self.samples = [], [], [], []
        self.generation = 0

    def __enter__(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.sample("before")
        return self

    def wait(self, predicate, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(0.02)
        raise TimeoutError("peer deadline")

    def start(self, role, listen):
        if role == "pub":
            self.generation += 1
        cmd = [
            self.peer,
            role,
            "listen" if listen else "connect",
            str(self.port),
            str(self.size),
            str(self.generation),
            "shm" if self.shm else "tcp",
            self.fault,
        ]
        path = self.directory / str(len(self.children))
        start = now()
        with path.open("wb") as out:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out)
        self.children.append(p)
        p.record = dict(cmd=cmd, pid=p.pid, start=start, rows=[])
        p.reader = path.open("rb")
        try:
            self.wait(
                lambda: any(r["kind"] == "state" for r in self.rows(p))
                or p.poll() is not None,
                5,
            )
        except TimeoutError:
            self.errors.append(f"no initial state {p.pid}")
        if p.poll() is not None:
            self.errors.append(f"{role} exited {p.returncode}")
        return p

    def rows(self, p):
        while True:
            pos = p.reader.tell()
            line = p.reader.readline()
            if not line.endswith(b"\n"):
                p.reader.seek(pos)
                return p.record["rows"]
            p.record["rows"].append(json.loads(line))

    def stop(self, p, kill=False):
        if "exit" in p.record:
            return
        p.record["stop"] = now()
        if kill:
            p.kill()
        p.stdin.close()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.errors.append(f"shutdown timeout {p.pid}")
            p.kill()
            p.wait(timeout=2)
        p.record.update(exit=p.returncode, end=now())
        if p.returncode != (-signal.SIGKILL if kill else 0):
            self.errors.append(f"unexpected exit {p.pid}: {p.returncode}")
        with p.reader:
            self.rows(p)
            if p.reader.read():
                self.errors.append(f"partial record {p.pid}")

    def __exit__(self, *args):
        try:
            # Reap earlier peers even if a later peer emitted malformed JSON.
            with ExitStack() as cleanup:
                for p in self.children:
                    cleanup.callback(self.stop, p)
            self.sample("exit")
            if self.shm:
                time.sleep(1)
                self.sample("settled")
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", self.port))
        finally:
            self.tmp.cleanup()
        if self.directory.exists() or any(p.poll() is None for p in self.children):
            raise AssertionError("peer resources remain")

    def sample(self, phase):
        if not self.shm:
            return
        processes = {}
        for p in self.children:
            if p.poll() is None:
                lines = Path(f"/proc/{p.pid}/smaps_rollup").read_text().splitlines()
                processes[p.pid] = {
                    k: int(v.split()[0])
                    for line in lines
                    for k, _, v in [line.partition(":")]
                    if k
                    in (
                        "Rss",
                        "Pss",
                        "Shared_Clean",
                        "Shared_Dirty",
                        "Private_Clean",
                        "Private_Dirty",
                    )
                }
        segments = {}
        for path in Path("/dev/shm").iterdir():
            try:
                stat = path.stat()
                segments[path.name] = [stat.st_ino, stat.st_size]
            except FileNotFoundError:
                pass
        self.samples.append(
            dict(t=now(), phase=phase, kib=processes, segments=segments)
        )

    def observe(self, event, pub, sub, count, anchor=None):
        event.update(
            pub=pub.pid,
            sub=sub.pid,
            gen=self.generation,
            anchor=anchor.pid if anchor else None,
        )

        def enough():
            return (
                sum(
                    r["kind"] == "rx"
                    and r["sent"] >= event["start"]
                    and r["gen"] == self.generation
                    and r["valid"]
                    for r in self.rows(sub)
                )
                >= count
            )

        try:
            self.wait(enough, 8)
        except TimeoutError:
            event["timeout"] = True
        for p in (pub, sub, anchor):
            if p is None:
                continue
            mark = now()
            try:
                p.stdin.write(b"?")
                p.stdin.flush()
                self.wait(
                    lambda: any(
                        r["kind"] == "state" and r["t"] >= mark for r in self.rows(p)
                    ),
                    1,
                )
            except (BrokenPipeError, TimeoutError):
                self.errors.append(f"state unavailable {p.pid}")
        event["end"] = now()
        # Give in-flight sends a chance to arrive before the next transition.
        time.sleep(0.15)
        event["drained"] = now()
        self.sample("observed")

    def run(self, cycles, count):
        join = self.case == "join"
        with self:
            for i in range(cycles + 1):
                event = dict(start=now(), index=i)
                self.events.append(event)
                if i == 0:
                    if join:
                        pub = self.start("pub", True)
                        sub = self.start("sub", False)
                    else:
                        sub = self.start("sub", True)
                        pub = self.start("pub", False)
                elif join:
                    viewer = self.start("sub", False)
                    self.observe(event, pub, viewer, count, sub)
                    self.stop(viewer)
                    self.sample("departed")
                    continue
                else:
                    replace_pub = self.case == "publisher"
                    self.stop(pub if replace_pub else sub, self.case == "kill")
                    self.sample("down")
                    if replace_pub:
                        pub = self.start("pub", False)
                    else:
                        sub = self.start("sub", True)
                self.observe(event, pub, sub, count)
        return dict(
            size=self.size,
            case=self.case,
            events=self.events,
            peers=[p.record for p in self.children],
            errors=self.errors,
            samples=self.samples,
        )


def analyze(result):
    peers = {p["pid"]: p for p in result["peers"]}
    summaries = []
    for event in result["events"]:
        start, end = event["start"], event["end"]

        def records(role, kind):
            return [
                r
                for r in peers[event[role]]["rows"]
                if r["kind"] == kind
                and start <= r["t"] <= event["drained"]
                and (r["sent"] if kind == "rx" else r["t"]) <= end
            ]

        sends = records("pub", "tx")
        sent = {r["id"]: r["t"] for r in sends if r["rc"] == 0}
        seen = set()
        valid = []
        stats = dict(
            stale=0, duplicates=0, reordered=0, corrupt=0, errors=len(sends) - len(sent)
        )
        for r in records("sub", "rx"):
            ident = r["id"]
            stale = r["gen"] != event["gen"] or r["sent"] < start
            duplicate = (r["gen"], ident) in seen
            seen.add((r["gen"], ident))
            corrupt = (
                not r["valid"]
                or r["length"] != result["size"] + 16
                or (not stale and sent.get(ident) != r["sent"])
            )
            stats["stale"] += stale
            stats["duplicates"] += duplicate
            stats["corrupt"] += corrupt
            if not (stale or duplicate or corrupt):
                stats["reordered"] += bool(
                    valid and ident < max(v["id"] for v in valid)
                )
                valid.append(r)
        first = valid[0] if valid else None
        shared = next((r for r in valid if r["shm"]), None)
        missing = sorted(set(sent) - {r["id"] for r in valid})
        stats.update(
            first=first,
            first_shm=shared,
            valid=len(valid),
            recovery_ns=first["t"] - start if first else None,
            shm_ns=shared["t"] - start if shared else None,
            delays_ns=[r["t"] - r["sent"] for r in valid[:20]],
            gaps_ns=[b["t"] - a["t"] for a, b in zip(valid, valid[1:])],
            socket_ids=[r["id"] for r in valid if not r["shm"]],
            before_first=[i for i in missing if not first or i < first["id"]],
            missing=[i for i in missing if first and i >= first["id"]],
        )
        stats["during_shutdown"] = [
            i for i in stats["before_first"] if sent[i] < peers[event["sub"]]["start"]
        ]
        if event["anchor"]:
            anchor = records("anchor", "rx")
            stats["anchor_missing"] = sorted(
                set(sent)
                - {
                    r["id"]
                    for r in anchor
                    if r["valid"] and sent.get(r["id"]) == r["sent"]
                }
            )
        summaries.append(stats)
    return summaries


def require_success(result):
    if result["errors"]:
        raise AssertionError(result["errors"])
    for p in result["peers"]:
        states = [r for r in p["rows"] if r["kind"] == "state"]
        if (
            len(states) < 2
            or len({r["zid"] for r in states}) != 1
            or any(r["closed"] for r in states)
            or not states[-1]["links"]
        ):
            raise AssertionError(states)
    previous = None
    for event, s in zip(result["events"], analyze(result)):
        if previous:
            if result["case"] == "publisher":
                same = (
                    event["sub"] == previous["sub"] and event["pub"] != previous["pub"]
                )
            else:
                same = (
                    event["pub"] == previous["pub"] and event["sub"] != previous["sub"]
                )
                if result["case"] == "join":
                    same = same and event["anchor"] == result["events"][0]["sub"]
            if not same:
                raise AssertionError("unexpected peer replacement")
        previous = event
        if (
            event.get("timeout")
            or not s["valid"]
            or any(
                s.get(k)
                for k in (
                    "stale",
                    "duplicates",
                    "corrupt",
                    "reordered",
                    "errors",
                    "anchor_missing",
                )
            )
        ):
            raise AssertionError((event, s))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("peer")
    parser.add_argument("output")
    parser.add_argument("revision")
    args = parser.parse_args()
    metadata = dict(
        board=platform.node(),
        arch=platform.machine(),
        revision=args.revision,
        sha256=hashlib.sha256(Path(args.peer).read_bytes()).hexdigest(),
        runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    )
    with open(args.output, "x") as out:
        for n in range(3):
            for size in (384000, 614400):
                for case in CASES:
                    load = os.getloadavg()
                    started = time.time_ns()
                    result = Trial(args.peer, size, case, shm=True).run(10, 20)
                    result.update(
                        round=n,
                        summary=analyze(result),
                        metadata=metadata,
                        load=load,
                        start_utc_ns=started,
                        finish_utc_ns=time.time_ns(),
                    )
                    print(n, size, case, len(result["errors"]), flush=True)
                    print(
                        json.dumps(result, separators=(",", ":")), file=out, flush=True
                    )
