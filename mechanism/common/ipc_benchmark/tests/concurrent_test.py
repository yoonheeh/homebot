import copy
import json
import os
import time
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).absolute().parents[1]))
import analyze_concurrent as a
import run_concurrent as run

BINARY = str(Path(sys.argv.pop()).resolve())


class Concurrent(unittest.TestCase):
    def test_schedule(self):
        matrix = run.schedule()
        self.assertEqual(len(matrix), 12)
        for mode, transports in {
            "zmq": ["zeromq"] * 3,
            "unix": ["zenoh_uds"] * 3,
            "tcp": ["zenoh_tcp", "zenoh_shm", "zenoh_shm"],
            "mixed": ["zenoh_uds", "zenoh_shm", "zenoh_shm"],
        }.items():
            self.assertEqual(matrix.count(mode), 3)
            commands = run.commands(BINARY, mode, 300)
            self.assertEqual(
                [c[c.index("--transport") + 1] for c in commands], transports
            )
            self.assertEqual(
                [int(c[c.index("--count") + 1]) for c in commands], [15000, 4500, 3000]
            )
            ports = [c[c.index("--port") + 1] for c in commands if "--port" in c]
            self.assertEqual(
                len(set(ports)),
                transports.count("zenoh_shm") + transports.count("zenoh_tcp"),
            )

    def test_live_pairs(self):
        with tempfile.TemporaryDirectory() as d:
            trial = run.trial(BINARY, "zmq", Path(d), 1)
            result = a.analyze(trial, 1)
            self.assertEqual(len(result["streams"]), 3)
            for stream in trial["streams"]:
                self.assertTrue(stream["receive"])
                self.assertFalse(
                    Path(stream["endpoint"].removeprefix("ipc://")).exists()
                )
            for mutate in ("endpoint", "timestamp", "count", "overlap", "missing_pair"):
                bad = copy.deepcopy(trial)
                w, r, _ = bad["streams"]
                if mutate == "endpoint":
                    w["endpoint"] = r["endpoint"]
                elif mutate == "timestamp":
                    w["receive"][0][1] += 1
                elif mutate == "count":
                    w["send"].pop()
                elif mutate == "overlap":
                    w["send"] = [x + 10**10 for x in w["send"]]
                    w["cutoff"] += 10**10
                    for receipt in w["receive"]:
                        receipt[1] += 10**10
                        receipt[2] += 10**10
                else:
                    bad["streams"].pop()
                with self.assertRaises(ValueError):
                    a.analyze(bad, 1)

    def test_tail_and_partial_runs(self):
        send = [i * 100 for i in range(100)]
        recv = [[i, t, t + i + 1, False] for i, t in enumerate(send)]
        m = a.metrics("wheel", send, recv, 20000, 41, "ipc", False)["all"]
        self.assertEqual(
            [m[k + "_ns"] for k in ("p50", "p95", "p99", "max")], [50, 95, 99, 100]
        )
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            a.report(Path(d))

    def test_burst(self):
        self.assertEqual(a.missed_periods([0, 100000000, 200000000], 0, 10), [])
        self.assertEqual(a.missed_periods([0, 200000000, 200000001], 0, 10), [1])

    def test_incomplete_trace(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "wheel").mkdir()
            with subprocess.Popen(run.commands(BINARY, "zmq", 1)[0], cwd=d) as process:
                ready = [root / "wheel" / name for name in ("ready", "receiver-ready")]
                while not all(f.exists() for f in ready):
                    self.assertIsNone(process.poll())
                    time.sleep(0.01)
                (root / "start").write_text("1")
                self.assertNotEqual(process.wait(timeout=15), 0)
            for path in ready:
                record = json.loads(path.read_text())
                with self.assertRaises(ProcessLookupError):
                    os.kill(record["pid"], 0)
                socket = Path(record["endpoint"].removeprefix("ipc://"))
                self.assertFalse(socket.parent.exists())
            self.assertTrue(list(root.glob("wheel/partial-*.json")))
            self.assertFalse((root / "trial.json").exists())

        self.assertFalse(root.exists())

    def test_failure(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                run.trial("/usr/bin/false", "zmq", Path(d), 1)
            self.assertFalse((Path(d) / "start").exists())

    def test_receipts(self):
        send = [10, 20, 30, 40, 50]
        recv = [
            [1, 20, 31, False],
            [0, 10, 32, True],
            [1, 20, 33, True],
            [3, 40, 60, False],
            [4, 50, 80, True],
        ]
        s = a.metrics("rgb", send, recv, 70, 384000, "tcp", True)
        self.assertEqual(s["fallback"], [1, 3])
        self.assertEqual(s["duplicates"], [1])
        self.assertEqual(s["late"], [4])
        self.assertEqual(s["reordered"], [0])
        self.assertEqual(s["all"]["missing"], [2, 4])
        self.assertTrue(s["all"]["loss_alert"])
        self.assertTrue(s["steady"]["loss_alert"])
        self.assertFalse(s["cold"]["loss_alert"])
        self.assertEqual(s["all"]["loss_fraction"], 0.4)
        self.assertEqual(s["all"]["peak"], 3)
        self.assertEqual(s["all"]["end"], 2)
        self.assertEqual(s["all"]["p50_ns"], 20)
        self.assertEqual(s["all"]["p99_ns"], 22)
        self.assertEqual(s["all"]["jitter_ns"], 6.5)
        self.assertEqual(s["steady"]["missing"], [2, 4])
        with self.assertRaises(ValueError):
            a.metrics("rgb", send, recv, 70, 384000, "tcp", False)

    def test_negotiation_without_shared_delivery(self):
        m = a.metrics(
            "rgb", [1, 2], [[0, 1, 3, False], [1, 2, 4, False]], 10, 384000, "tcp", True
        )
        self.assertTrue(m["no_shm_delivery"])
        self.assertTrue(m["block_shm"])
        self.assertEqual(m["fallback"], [0, 1])

    def test_boundaries(self):
        for offset in [-1, 0, 1]:
            for limit, key in [(2000000, "p99_alert"), (5000000, "max_alert")]:
                s = a.metrics(
                    "wheel",
                    [10],
                    [[0, 10, 10 + limit + offset, False]],
                    20000000,
                    41,
                    "ipc",
                    False,
                )
                self.assertEqual(s["all"][key], offset >= 0)
            for n in [1, 2]:
                send = [i * 20000000 for i in range(4)]
                recv = [
                    [
                        i,
                        t,
                        t + (10000000 + offset if i == 1 or (n == 2 and i == 2) else 5),
                        i > 0,
                    ]
                    for i, t in enumerate(send)
                ]
                s = a.metrics("depth", send, recv, 10**9, 614400, "tcp", True)
                self.assertEqual(len(s["spikes"]), n if offset > 0 else 0)
                self.assertEqual(
                    s["steady"]["max_ns"], 10000000 + offset if n == 2 else 5
                )
                self.assertEqual(s["block_shm"], offset > 0)


if __name__ == "__main__":
    unittest.main()
