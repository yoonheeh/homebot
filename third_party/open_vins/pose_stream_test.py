#!/usr/bin/env python3
"""Check the wire format and subscriber without installing Zenoh."""

import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from pose_stream import Monitor, pose, publish


class PoseTest(unittest.TestCase):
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
