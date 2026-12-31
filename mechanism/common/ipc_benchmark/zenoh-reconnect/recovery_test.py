#!/usr/bin/env python3
import os
import signal
import sys
import unittest
from pathlib import Path

from run import Trial, analyze, require_success

PEER = str(Path(sys.argv.pop(1)).resolve())


class Recovery(unittest.TestCase):
    def test_live(self):
        for size in (384000, 614400):
            for case in ("stop", "kill", "publisher", "join"):
                with self.subTest(size=size, case=case):
                    trial = Trial(PEER, size, case)
                    result = trial.run(1, 3)
                    require_success(result)
                    self.assertEqual(len(result["events"]), 2)
                    self.assertTrue(all(p.poll() is not None for p in trial.children))

    def test_rejections(self):
        result = Trial(PEER, 384000, "stop").run(1, 3)
        require_success(result)
        rows = result["peers"][-1]["rows"]
        frame = next(r for r in rows if r["kind"] == "rx")
        for bad in (frame, dict(frame, gen=0), dict(frame, length=1)):
            rows.append(bad)
            with self.assertRaises(AssertionError):
                require_success(result)
            rows.pop()
        original = list(rows)
        rows[:] = [r for r in rows if r["kind"] != "rx"]
        with self.assertRaises(AssertionError):
            require_success(result)
        rows[:] = original
        result["errors"].append("shutdown timeout")
        with self.assertRaises(AssertionError):
            require_success(result)

    def test_corrupt(self):
        result = Trial(PEER, 384000, "stop", fault="corrupt").run(0, 1)
        self.assertGreater(analyze(result)[0]["corrupt"], 0)
        with self.assertRaises(AssertionError):
            require_success(result)

    def test_hung_peer(self):
        trial = Trial(PEER, 384000, "kill")
        with self.assertRaises(TimeoutError):
            with trial:
                p = trial.start("sub", True)
                os.kill(p.pid, signal.SIGSTOP)
                trial.wait(lambda: False, 0.1)
        self.assertEqual(p.returncode, -signal.SIGKILL)
        self.assertTrue(trial.errors)
        self.assertFalse(trial.directory.exists())

    def test_early_failure(self):
        trial = Trial(PEER, 614400, "publisher")
        with self.assertRaises(FileNotFoundError):
            with trial:
                p = trial.start("sub", True)
                trial.peer = "/nonexistent/homebot-peer"
                trial.start("pub", False)
        self.assertIsNotNone(p.returncode)
        self.assertFalse(trial.directory.exists())


if __name__ == "__main__":
    unittest.main()
