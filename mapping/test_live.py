import json
import queue
import socket
import time
import unittest
from pathlib import Path

import numpy as np
import zenoh

from mapping import live
from mapping.example import scene
from mapping.grid import read_poses, replay

A, B, C = ("a" * 32, "b" * 32, "c" * 32)


def pair(t, stream=A, *, x=0.125, y=0, pixels=(2,), seq=None, pose=None, depth=None):
    common = {
        "version": 1,
        "stream_id": stream,
        "seq": int(t) if seq is None else seq,
        "device_s": float(t),
    }
    p = dict(
        common,
        frame="openvins_local",
        child_frame="imu",
        source="replay",
        tracking="unknown",
        initialized=True,
        position_m=[x, y, 0.5],
        q_global_to_imu_jpl_xyzw=[0, 0, 0, 1],
    )
    d = dict(
        common,
        width=len(pixels),
        height=1,
        intrinsics=[4, 4, len(pixels) // 2, 0],
        imu_to_camera=scene()["imu_to_camera"].tolist(),
    )
    p.update(pose or {})
    d.update(depth or {})
    return [
        (live.POSE, json.dumps(p).encode()),
        (
            live.DEPTH,
            json.dumps(d).encode() + b"\n" + np.array(pixels, "<f4").tobytes(),
        ),
    ]


def decode(payload):
    head, body = payload.split(b"\n", 1)
    h = json.loads(head)
    cells = np.frombuffer(body, np.uint8).reshape(h["height"], h["width"])
    np.testing.assert_array_less(cells, 3)
    origin = np.rint(np.array(h["origin_xy_m"]) / h["resolution_m"]).astype(int)
    return h, tuple(
        {tuple(cell) for cell in np.argwhere(cells.T == v) + origin} for v in (2, 1)
    )


def feed(mapper, messages, now=0):
    return [
        decode(out)
        for key, raw in messages
        if (out := mapper.receive(key, raw, now)) is not None
    ]


class LiveTest(unittest.TestCase):
    def test_received_wall(self):
        config = zenoh.Config()
        config.insert_json5("scouting/multicast/enabled", "false")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            endpoint = f"tcp/127.0.0.1:{sock.getsockname()[1]}"
        config.insert_json5("listen/endpoints", json.dumps([endpoint]))
        poses = read_poses(Path(__file__).with_name("poses.csv"))
        with zenoh.open(config) as peer:
            received = queue.Queue()
            with (
                peer.declare_subscriber(
                    live.GRID, lambda sample: received.put(bytes(sample.payload))
                ),
                zenoh.open(live.config(endpoint)) as client,
                live.subscribe(client, live.Mapper(0, 0.25)),
            ):
                for key in (live.POSE, live.DEPTH):
                    deadline = time.monotonic() + 5
                    pub = peer.declare_publisher(key)
                    while not pub.matching_status.matching:
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.02)
                for masked, stream in enumerate((A, B)):
                    data = scene()
                    if masked:
                        data["depth_m"][:, :, -1] = np.nan
                    for i, t in enumerate((4, 5)):
                        for key, raw in pair(
                            t, stream, y=i, pixels=data["depth_m"][i, 0]
                        ):
                            peer.put(key, raw)
                        h, cells = decode(received.get(timeout=5))
                        self.assertEqual(
                            (
                                h["version"],
                                h["stream_id"],
                                h["seq"],
                                h["device_s"],
                                h["resolution_m"],
                            ),
                            (1, stream, int(t), t, 0.25),
                        )
                        self.assertEqual(
                            cells,
                            replay(
                                data,
                                {k: v for k, v in poses.items() if k <= t},
                                0.25,
                                0,
                            )[:2],
                        )
                        self.assertEqual((8, 8) in cells[0], not masked)
                        if not masked:
                            self.assertEqual(len(cells[0]), (9, 13)[i])

    def test_bounds(self):
        mapper = live.Mapper(0)
        history = set()
        for t, (ix, iy) in enumerate(
            [
                (0, 1),
                (-100, 0),
                (99, 0),
                (0, -100),
                (0, 99),
                (-101, 0),
                (100, 0),
                (0, -101),
                (0, 100),
                (-500, 0),
                (500, 0),
                (0, -500),
                (0, 500),
                (1, 1),
            ]
        ):
            result = feed(
                mapper,
                pair(t, x=ix * 0.1 + 0.05, y=iy * 0.1 + 0.05 - 0.225, pixels=(0.1,)),
            )
            if -100 <= ix < 100 and -100 <= iy < 100:
                history.add((ix, iy))
                self.assertTrue(result)
            for h, (hits, free) in result:
                self.assertEqual(
                    (h["width"], h["height"], h["origin_xy_m"]), (200, 200, [-10, -10])
                )
                self.assertEqual(hits, history)
            self.assertEqual(mapper.cells.nbytes, 40000)

    def test_faults_and_recovery(self):
        p, d = pair(5, x=3)
        cases = [
            [p],
            [d],
            [],
            [p, pair(np.nextafter(5.0, 6.0), x=3)[1]],
            pair(4, x=3),
            pair(3, x=3),
            [(live.POSE, b"{"), (live.DEPTH, b"oops")],
            [p, pair(5, x=3, seq=3)[1]],
            [p, pair(6)[1]],
            [d, pair(6)[0]],
        ]
        for change in (
            {"initialized": False},
            {"initialized": 1},
            {"position_m": [np.nan, 0, 0]},
            {"q_global_to_imu_jpl_xyzw": [1] * 4},
        ):
            cases.append(pair(5, x=3, pose=change))
        for change in (
            {"units": "mm"},
            {"encoding": "disparity"},
            {"intrinsics": None},
            {"imu_to_camera": [[0] * 4] * 3},
            {"width": 10**9},
            {"width": True},
        ):
            cases.append(pair(5, x=3, depth=change))
        for message in pair(5, seq=10**100):
            cases.append([message])
        for invalid in (0, -1, np.nan, np.inf):
            cases.append(pair(5, x=3, pixels=(invalid,)))
        for i, case in enumerate(cases):
            with self.subTest(i=i):
                m = live.Mapper(0)
                feed(m, pair(4))
                before = m.cells.copy()
                self.assertFalse(feed(m, case))
                np.testing.assert_array_equal(m.cells, before)
                clean = live.Mapper(0)
                feed(clean, pair(4))
                self.check_recovery(m, clean, 8)
        mixed, clean = live.Mapper(0), live.Mapper(0)
        for mapper in (mixed, clean):
            self.assertTrue(feed(mapper, pair(4)))
        result = feed(mixed, pair(5, x=3, pixels=(0, np.nan, 2, -1, np.inf)))
        self.assertTrue(result)
        self.assertEqual(result, feed(clean, pair(5, x=3)))
        self.check_recovery(mixed, clean, 6)

    def check_recovery(self, mapper, clean, t):
        previous = mapper.cells.copy()
        fresh = feed(mapper, pair(t, x=-3)[::-1], 2)
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0][0]["device_s"], t)
        self.assertIn((-30, 21), fresh[0][1][0])
        self.assertIn((1, 21), fresh[0][1][0])
        self.assertFalse(np.array_equal(previous, mapper.cells))
        self.assertEqual(fresh, feed(clean, pair(t, x=-3), 2))

    def test_discovery_settings(self):
        default = live.config(None)
        self.assertEqual(
            default.get_json("listen/endpoints"),
            zenoh.Config().get_json("listen/endpoints"),
        )
        self.assertEqual(default.get_json("connect/endpoints"), "[]")
        client = live.config("tcp/127.0.0.1:7447")
        self.assertEqual(client.get_json("mode"), '"client"')
        self.assertEqual(client.get_json("scouting/multicast/enabled"), "false")

    def test_delay_and_capacity(self):
        for order in (1, -1):
            for delay in (0.999, 1.001):
                m = live.Mapper(0)
                feed(m, pair(4))
                first, last = pair(5, x=3)[::order]
                feed(m, [first])
                self.assertEqual(bool(feed(m, [last], delay)), delay < 1)
                clean = live.Mapper(0)
                feed(clean, pair(4))
                if delay < 1:
                    feed(clean, pair(5, x=3))
                self.check_recovery(m, clean, 6)
            m = live.Mapper(0)
            clean = live.Mapper(0)
            for mapper in (m, clean):
                self.assertTrue(feed(mapper, pair(4)))
            for i in range(5, 105):
                feed(m, [pair(i)[::order][0]])
                self.assertLessEqual(len(m.pending), 16)
            self.assertFalse(feed(m, [pair(5)[::order][1]]))
            np.testing.assert_array_equal(m.cells, clean.cells)
            self.check_recovery(m, clean, 106)

    def test_restart(self):
        m = live.Mapper(0)
        old = []
        for i, stream in enumerate((A, B, C)):
            first, last = pair(4, stream, x=i, pixels=(i + 1,))
            feed(m, [first])
            self.assertFalse(feed(m, old))
            result = feed(m, [last])
            self.assertTrue(result)
            self.assertEqual(result, feed(live.Mapper(0), [first, last]))
            self.assertFalse(feed(m, old))
            self.assertTrue(feed(m, pair(5, stream, x=-i - 1)))
            feed(m, [pair(6, stream)[0], pair(7, stream)[1]])
            old.extend(pair(4, stream) + pair(8, stream) + pair(9, stream))

    def test_cross_run_and_interleaved_times(self):
        m = live.Mapper(0)
        feed(m, pair(4))
        a, b = pair(5), pair(5, B, x=3)
        self.assertFalse(feed(m, [a[0], b[1], a[0]]))
        self.assertEqual(feed(m, [b[0]]), feed(live.Mapper(0), b))
        for order in (1, -1):
            m = live.Mapper(0)
            first, second = pair(4)[::order], pair(5, x=3)[::order]
            results = feed(m, [first[0], second[0], first[1], second[1]])
            self.assertEqual(results, feed(live.Mapper(0), pair(4) + pair(5, x=3)))

    def test_large_image_and_missing_geometry(self):
        p, d = pair(4)
        header, body = d[1].split(b"\n", 1)
        h = json.loads(header)
        for key in ("intrinsics", "imu_to_camera"):
            invalid = h.copy()
            del invalid[key]
            m = live.Mapper(0)
            self.assertFalse(
                feed(m, [p, (live.DEPTH, json.dumps(invalid).encode() + b"\n" + body)])
            )
            self.assertEqual(feed(m, [d]), feed(live.Mapper(0), [p, d]))
        h.update(width=640, height=400, intrinsics=[400, 400, 320, 200])
        image = np.full((400, 640), 2, "<f4")
        msg = (live.DEPTH, json.dumps(h).encode() + b"\n" + image.tobytes())
        self.assertLessEqual(live.parse(*msg)[3]["depth_m"].size, 2048)
        self.assertTrue(feed(live.Mapper(0), [p, msg]))
        h.update(width=630, height=13)
        raw = json.dumps(h).encode() + b"\n" + image[:13, :630].tobytes()
        self.assertLessEqual(live.parse(live.DEPTH, raw)[3]["depth_m"].size, 2048)

    def test_mapper_restart_uses_depth_sequence(self):
        previous = feed(live.Mapper(0), pair(4, seq=80))[0]
        pose, depth = pair(5, x=2, seq=85)
        pose = pair(5, x=2, seq=400)[0]
        next_pose = pair(6, x=3, seq=401)[0]
        next_depth = pair(6, x=3, seq=86)[1]
        current, following = feed(live.Mapper(0), [depth, next_depth, pose, next_pose])
        self.assertEqual(
            [h["seq"] for h, _ in (previous, current, following)], [80, 85, 86]
        )
        self.assertTrue(previous[1][0].isdisjoint(current[1][0]))

    def test_invalid_new_run_does_not_retire_current_run(self):
        m = live.Mapper(0)
        feed(m, pair(4))
        self.assertFalse(feed(m, [pair(5, B, pixels=(0,))[1]]))
        self.assertFalse(
            feed(m, pair(5, C, pose={"device_s": 10**25}, depth={"device_s": 10**25}))
        )
        clean = live.Mapper(0)
        feed(clean, pair(4))
        self.assertEqual(feed(m, pair(6, x=2)), feed(clean, pair(6, x=2)))

    def test_unmatched_restart_preserves_cells(self):
        for order in (1, -1):
            for complete in (False, True):
                m = live.Mapper(0)
                feed(m, pair(4))
                cells = m.cells.copy()
                first, last = pair(4, B, x=2)[::order]
                self.assertFalse(feed(m, [first], 0.1))
                self.assertFalse(feed(m, pair(5), 0.5))
                self.assertEqual(m.stream, A)
                np.testing.assert_array_equal(m.cells, cells)
                if complete:
                    result = feed(m, [last], 0.9)
                    self.assertTrue(result)
                    self.assertEqual(result, feed(live.Mapper(0), [first, last]))
                    self.assertFalse(feed(m, pair(6), 2))
                else:
                    clean = live.Mapper(0)
                    feed(clean, pair(4))
                    self.check_recovery(m, clean, 6)
                    self.assertFalse(feed(m, [last], 2.1))
                    np.testing.assert_array_equal(m.cells, clean.cells)

    def test_ineligible_restart_preserves_cells(self):
        m = live.Mapper(0)
        feed(m, pair(4))
        before = m.cells.copy()
        self.assertFalse(feed(m, pair(5, B, pose={"position_m": [0, 0, 3]})))
        np.testing.assert_array_equal(before, m.cells)
        self.assertTrue(feed(m, pair(6)))

    def test_dense_wall_confirmation_and_clearing(self):
        def frame(t, depths, stream=A):
            return pair(
                t,
                stream,
                pixels=depths,
                depth={"width": 1, "height": 5, "intrinsics": [10, 10, 0, 2]},
            )

        m = live.Mapper(0)
        wall = (1,) * 5
        near = (1, 11)
        far = (1, 21)
        hits, free = feed(m, frame(1, wall))[0][1]
        self.assertFalse(hits)
        self.assertNotIn(near, free)
        self.assertIn((1, 10), free)
        self.assertEqual(feed(m, frame(2, wall))[0][1][0], {near})
        self.assertEqual(feed(m, frame(3, (2,) * 5))[0][1][0], {near})
        hits, free = feed(m, frame(4, (2,) * 5))[0][1]
        self.assertEqual(hits, {far})
        self.assertIn(near, free)
        self.assertFalse(feed(m, frame(5, wall, B))[0][1][0])
        self.assertEqual(feed(m, frame(6, wall, B))[0][1][0], {near})

    def test_dense_floor_and_repeated_speckle(self):
        m = live.Mapper(0)
        for t in range(6):
            # Center pixel is an isolated obstacle. Bottom pixel is 6 cm
            # above or below the supplied floor. Neither supports a wall.
            pixels = (np.nan, np.nan, 1, np.nan, 2.2 if t % 2 else 2.8)
            result = feed(
                m,
                pair(
                    t,
                    pixels=pixels,
                    depth={"width": 1, "height": 5, "intrinsics": [10, 10, 0, 2]},
                ),
            )
            self.assertTrue(result)
            self.assertFalse(result[0][1][0])

    def test_dense_wall_survives_scattered_ranges(self):
        m = live.Mapper(0)
        for t in range(12):
            image = np.full((7, 9), np.nan)
            image[:, 4] = 2
            image[3, :4] = 1 + t * 0.2
            image[3, 5:] = 3 - t * 0.1
            # The lowest row projects 25 cm below the floor.
            image[6, :] = 2.5
            result = feed(
                m,
                pair(
                    t,
                    pixels=image,
                    depth={"width": 9, "height": 7, "intrinsics": [10, 10, 4, 3]},
                ),
            )
            self.assertEqual(len(result), 1)
            hits, free = result[0][1]
            self.assertEqual(hits, {(1, 21)} if t else set())
            self.assertTrue(all(x == 1 for x, y in free))
            self.assertEqual(m.previous.nbytes, m.cells.nbytes)

    def test_camera_height_pause_and_recovery(self):
        m = live.Mapper(-0.293)

        def frame(t, z, distance=1):
            return pair(
                t,
                pose={"position_m": [0.125, 0, z]},
                pixels=(distance,) * 5,
                depth={"width": 1, "height": 5, "intrinsics": [10, 10, 0, 2]},
            )

        first = feed(m, frame(1, 0))
        self.assertTrue(first)
        self.assertFalse(first[0][1][0])
        before = m.cells.copy()
        with self.assertLogs(live.logger, level="WARNING") as logs:
            for t, now in [(2, 0.1), (3, 0.2), (4, 5.2)]:
                self.assertFalse(feed(m, frame(t, -0.332), now))
                np.testing.assert_array_equal(m.cells, before)
            self.assertEqual(len(logs.records), 2)
            for value in ("-0.332", "-0.293", "-0.243", "0.707"):
                self.assertIn(value, logs.output[0])
            resumed = feed(m, frame(5, 0), 5.3)
            self.assertEqual(resumed[0][0]["device_s"], 5)
            self.assertFalse(resumed[0][1][0])
            self.assertEqual(len(logs.records), 3)
            self.assertIn("resumed", logs.output[-1])
            self.assertIn("0.000", logs.output[-1])
            self.assertTrue(feed(m, frame(6, 0), 5.4)[0][1][0])
        # A clear ray before invalid height must not combine with one after it.
        self.assertIn((1, 11), feed(m, frame(7, 0, 2), 6)[0][1][0])
        self.assertFalse(feed(m, frame(8, -0.332, 2), 6.1))
        self.assertIn((1, 11), feed(m, frame(9, 0, 2), 6.2)[0][1][0])
        self.assertNotIn((1, 11), feed(m, frame(10, 0, 2), 6.3)[0][1][0])

    def test_missing_depth_breaks_confirmation(self):
        m = live.Mapper(0)
        for t, now in ((1, 0), (3, 0.1), (4, 2), (5, 2.1)):
            result = feed(
                m,
                pair(
                    t,
                    pixels=(1,) * 5,
                    depth={"width": 1, "height": 5, "intrinsics": [10, 10, 0, 2]},
                ),
                now,
            )
            self.assertEqual(bool(result[0][1][0]), t == 5)

    def test_height_uses_camera_center_and_waits_for_usable_data(self):
        m = live.Mapper(-0.293)
        transform = scene()["imu_to_camera"].astype(float)
        transform[1, 3] = 0.3
        with self.assertLogs(live.logger, level="WARNING") as logs:
            self.assertFalse(
                feed(m, pair(1, depth={"imu_to_camera": transform.tolist()}))
            )
            self.assertIn("0.800", logs.output[0])
            # Camera height recovered, but the only return is below the floor.
            self.assertFalse(feed(m, pair(2, depth={"intrinsics": [4, 4, 0, -2]})))
            self.assertFalse(any("resumed" in line for line in logs.output))
            self.assertTrue(feed(m, pair(3)))
            self.assertIn("resumed", logs.output[-1])

    def test_ordered_restart_rejects_unseen_run(self):
        for order in (1, -1):
            m = live.Mapper(0)
            current = ordered_pair(4, B, 2)
            first = feed(m, current[::order])
            self.assertEqual(first[0][0]["generation"], 2)
            before = m.cells.copy()
            first_half, second_half = ordered_pair(9, B, 2)[::order]
            self.assertFalse(feed(m, [first_half]))
            for stale in (
                ordered_pair(4, A, 1),
                ordered_pair(8, A, 1),
                ordered_pair(10, A, 1),
                ordered_pair(9, A, 2),
                ordered_pair(9, B, 3),
                pair(9, C),
            ):
                self.assertFalse(feed(m, stale[::order]))
                np.testing.assert_array_equal(m.cells, before)
            self.assertEqual(feed(m, [second_half])[0][0]["device_s"], 9)
            newest = ordered_pair(1, C, 3)
            self.assertEqual(feed(m, newest[::order]), feed(live.Mapper(0), newest))
            self.assertFalse(feed(m, ordered_pair(12, B, 2)))
            self.assertTrue(feed(m, ordered_pair(2, C, 3)))

    def test_partial_generation_expires_and_can_be_superseded(self):
        for order in (1, -1):
            m = live.Mapper(0)
            feed(m, ordered_pair(1, A, 1))
            for t in range(2, 6):
                self.assertFalse(feed(m, [ordered_pair(t, B, 100)[::order][0]], t / 6))
            self.assertTrue(feed(m, ordered_pair(6, A, 1), 1.5))
            self.assertFalse(feed(m, [ordered_pair(7, B, 2)[::order][0]], 2))
            self.assertTrue(feed(m, ordered_pair(1, C, 3), 2.1))

    def test_rejected_candidate_preserves_active_dense_evidence(self):
        def wall(t, stream, generation, z=0.5):
            return pair(
                t,
                stream,
                pixels=(1,) * 5,
                pose={"generation": generation, "position_m": [0.125, 0, z]},
                depth={
                    "generation": generation,
                    "width": 1,
                    "height": 5,
                    "intrinsics": [10, 10, 0, 2],
                },
            )

        m = live.Mapper(0)
        self.assertFalse(feed(m, wall(1, A, 1))[0][1][0])
        with self.assertNoLogs(live.logger, level="WARNING"):
            self.assertFalse(feed(m, wall(1, B, 2, -1)))
            self.assertTrue(feed(m, wall(2, A, 1))[0][1][0])
        with self.assertLogs(live.logger, level="WARNING") as logs:
            self.assertFalse(feed(m, wall(3, A, 1, -1)))
            self.assertFalse(feed(m, wall(2, B, 2, -1)))
            self.assertTrue(feed(m, wall(4, A, 1)))
        self.assertIn("paused", logs.output[0])
        self.assertIn("resumed", logs.output[1])

    def test_active_and_candidate_same_exposure(self):
        for order in (1, -1):
            m = live.Mapper(0)
            feed(m, ordered_pair(1, B, 2))
            active = ordered_pair(2, B, 2)[::order]
            future = ordered_pair(2, C, 3)[::-order]
            self.assertFalse(feed(m, [active[0], future[0]]))
            self.assertEqual(feed(m, [active[1]])[0][0]["generation"], 2)
            self.assertEqual(feed(m, [future[1]])[0][0]["generation"], 3)
            self.assertFalse(feed(m, ordered_pair(3, B, 2)))

    def test_generation_validation_and_legacy_upgrade(self):
        for bad in (None, False, True, -1, 0, 1.0, "1", 2**63):
            m = live.Mapper(0)
            self.assertFalse(feed(m, ordered_pair(1, A, bad)))
            self.assertTrue(feed(m, ordered_pair(1, A, 1)))
        for order in (1, -1):
            m = live.Mapper(0)
            legacy = feed(m, pair(1))
            self.assertNotIn("generation", legacy[0][0])
            valid = ordered_pair(2, B, 2**63 - 1)[::order]
            self.assertFalse(
                feed(
                    m,
                    [
                        valid[0],
                        pair(2, B)[::order][1],
                        ordered_pair(2, B, 2)[::order][1],
                    ],
                )
            )
            self.assertEqual(feed(m, [valid[1]])[0][0]["generation"], 2**63 - 1)
            self.assertFalse(feed(m, pair(3, B) + pair(3, C)))
            self.assertTrue(feed(m, ordered_pair(3, B, 2**63 - 1)))

    def test_confirm_run_before_first_grid_and_switch(self):
        for order in (1, -1):
            self.check_confirmed_switch(order)

    def check_confirmed_switch(self, order):
        calls = []
        allowed = (B, 2)

        def confirm(stream, generation):
            calls.append((stream, generation))
            return (stream, generation) == allowed

        m = live.Mapper(0, confirm_run=confirm)
        self.assertFalse(feed(m, pair(1, A)))
        self.assertFalse(feed(m, ordered_pair(2, A, 1)[::order][:1]))
        self.assertFalse(calls)
        self.assertFalse(feed(m, ordered_pair(2, A, 1)[::order][1:]))
        self.assertEqual(calls, [(A, 1)])
        self.assertIsNone(m.stream)
        self.assertFalse(m.cells.any())
        active = ordered_pair(3, B, 2)[::order]
        self.assertEqual(feed(m, active), feed(live.Mapper(0), active))
        self.assertEqual(calls[-1], (B, 2))
        before = m.cells.copy()
        previous = m.previous.copy()
        first, last = ordered_pair(4, B, 2)[::order]
        self.assertFalse(feed(m, [first]))
        self.assertFalse(feed(m, ordered_pair(5, C, 3)[::order]))
        self.assertEqual(m.stream, B)
        self.assertEqual(m.generation, 2)
        self.assertFalse(m.retired)
        np.testing.assert_array_equal(m.cells, before)
        np.testing.assert_array_equal(m.previous, previous)
        self.assertTrue(feed(m, [last]))
        self.assertFalse(feed(m, ordered_pair(9, A, 1)))
        self.assertEqual(calls, [(A, 1), (B, 2), (C, 3)])
        allowed = (C, 3)
        self.assertTrue(feed(m, ordered_pair(5, C, 3)[::order]))
        self.assertEqual(m.stream, C)
        self.assertEqual(calls[-1], (C, 3))

    def test_confirmation_unavailable_and_invalid_input(self):
        calls = []

        def confirm(stream, generation):
            calls.append((stream, generation))
            if len(calls) == 1:
                raise TimeoutError()
            return len(calls) > 2

        m = live.Mapper(0, confirm_run=confirm)
        for invalid in ({"initialized": False}, {"position_m": [0, 0, -1]}):
            self.assertFalse(
                feed(
                    m,
                    pair(
                        1, A, pose={"generation": 1, **invalid}, depth={"generation": 1}
                    ),
                )
            )
        self.assertFalse(calls)
        for t in (2, 3):
            self.assertFalse(feed(m, ordered_pair(t, A, 1)))
            self.assertIsNone(m.stream)
            self.assertFalse(m.cells.any())
        self.assertTrue(feed(m, ordered_pair(4, A, 1)))
        self.assertEqual(len(calls), 3)


def ordered_pair(t, stream, generation):
    extra = {"generation": generation}
    return pair(t, stream, pose=extra, depth=extra)
