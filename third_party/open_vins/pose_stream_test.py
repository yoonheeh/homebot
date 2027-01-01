#!/usr/bin/env python3
"""Check the wire format and subscriber without installing Zenoh."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from pose_stream import Monitor, next_generation, pose, publish


class PoseTest(unittest.TestCase):
    def test_persistent_generation(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict("os.environ", XDG_STATE_HOME=directory),
        ):
            with ThreadPoolExecutor(max_workers=4) as pool:
                values = list(pool.map(lambda _: next_generation(), range(8)))
            self.assertEqual(sorted(values), list(range(1, 9)))
            self.assertEqual(next_generation(), 9)
            counter = Path(directory) / "homebot/openvins-generation"
            for bad in ("", "Corrupt", "0", str(2**63 - 1)):
                counter.write_text(bad)
                with self.assertRaises(ValueError):
                    next_generation()
                self.assertEqual(counter.read_text(), bad)

    def test_zenoh_status_and_order(self):
        row = "1,1,2,3,0,0,0,1,0,1,2,3,4,5,6".split(",")
        m = Monitor(0)
        p = pose(row + ["1"], "b", 0, "live", 2)
        self.assertTrue(p["zero_velocity_update"])
        self.assertEqual(p["orientation_variance_rad2"], [4, 5, 6])
        self.assertEqual(m.accept(p, 1), "fresh")
        for generation in (None, True, -1, 1, 2, 3.0, 2**63):
            self.assertIsNone(m.accept(pose(row, "a", 0, "live", generation), 2))
        self.assertEqual(m.accept(pose(row, "c", 0, "live", 3), 3), "restart")
        with self.assertRaises(ValueError):
            pose(row + ["2"], "a", 0, "live")

    def test_replay(self):
        publisher = Mock()
        with Path(__file__).with_name("poses_example.csv").open() as file:
            publish(publisher, file, "replay")
        messages = [json.loads(call.args[0]) for call in publisher.put.call_args_list]
        self.assertEqual([m["seq"] for m in messages], list(range(4)))
        self.assertEqual(len({m["stream_id"] for m in messages}), 1)
        self.assertIsNone(messages[0]["position_variance_m2"])
        self.assertFalse(messages[0]["initialized"])
        self.assertTrue(messages[-1]["initialized"])
        self.assertEqual(messages[-1]["tracking"], "unknown")

    def test_live(self):
        row = "1,1,2,3,0,0,0,1,0,1,2,3,4,5,6".split(",")
        message = pose(row, "a", 0, "live")
        self.assertEqual(message["position_variance_m2"], [1, 2, 3])
        self.assertEqual(message["orientation_variance_rad2"], [4, 5, 6])
        row[1] = "nan"
        with self.assertRaises(ValueError):
            pose(row, "a", 1, "live")

    def test_monitor(self):
        m = Monitor(0)
        first = pose("10,0,0,0,0,0,0,1,0".split(","), "a", 2, "replay")
        self.assertIsNone(m.accept(dict(first, position_m=[]), 0.5))
        self.assertEqual(m.accept(first, 1), "fresh")
        self.assertIsNone(m.accept(dict(first, seq=3), 1.5))
        self.assertIsNone(m.accept(dict(first, device_s=11), 1.6))
        self.assertTrue(m.expired(2, 1))
        self.assertFalse(m.expired(3, 1))
        second = dict(first, stream_id="b", seq=0, device_s=1)
        self.assertEqual(m.accept(second, 4), "restart")
        self.assertIsNone(m.accept(first, 5))
        self.assertTrue(m.expired(5, 1))


if __name__ == "__main__":
    unittest.main()
