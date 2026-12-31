import json
import unittest
from pathlib import Path

from viewer import Subscriber, Trail, pose, replay


class ViewerTest(unittest.TestCase):
    def test_demo(self):
        with Path(__file__).with_name("demo.csv").open() as file:
            rows = list(replay(file))
        trail = Trail()
        for row in rows[:7]:
            trail.add(*row)
        self.assertEqual(
            [(p.x, p.y) for p in trail.points if p.initialized],
            [(0, 0), (0.5, 0), (1, 0), (1, 0.5), (1, 1)],
        )
        self.assertAlmostEqual(trail.current.heading, 90, places=5)
        self.assertTrue(trail.stale(3))
        trail.add(*rows[7])
        self.assertIsNone(trail.points[-2])
        for row in rows[8:]:
            trail.add(*row)
        self.assertEqual(trail.restarts, 1)
        self.assertEqual(len(trail.points), 2)
        self.assertFalse(trail.current.initialized)

    def test_vertical_axis(self):
        self.assertIsNone(pose(0, 0, 0, 0, 0, 2**-0.5, 0, 2**-0.5, True).heading)

    def test_stream(self):
        trail = Trail()
        sub = Subscriber(trail)

        def send(now, seq, t, stream="a", **extra):
            msg = dict(
                version=1,
                stream_id=stream * 32,
                seq=seq,
                source="live",
                device_s=t,
                frame="openvins_local",
                child_frame="imu",
                position_m=[1, 2, 3],
                q_global_to_imu_jpl_xyzw=[0, 0, 0, 1],
                initialized=False,
                tracking="unknown",
            )
            sub.receive(now, json.dumps(msg | extra))

        send(0, 1, 1)
        send(0.1, 3, 1.1)
        self.assertIsNone(trail.points[-2])
        send(0.4, 3, 1.2)
        send(0.5, 4, 1)
        send(0.6, 5, 2, frame="wrong")
        send(0.7, 6, 3, position_m=[0, float("nan"), 0])
        self.assertTrue(trail.stale(0.8))
        send(0.9, 0, 5, "b")
        send(1, 7, 6)
        self.assertEqual(len(trail.points), 1)
        self.assertEqual(trail.current.t, 5)
        self.assertEqual(trail.restarts, 1)
