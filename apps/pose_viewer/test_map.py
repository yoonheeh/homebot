import json
import unittest
from unittest.mock import Mock

from viewer import Subscriber, Trail


def sample(seq, stream="a", **extra):
    return dict(version=1, stream_id=stream * 32, seq=seq, device_s=seq / 10) | extra


def message(seq, stream="a", **extra):
    return json.dumps(
        sample(
            seq,
            stream,
            source="replay",
            frame="openvins_local",
            child_frame="imu",
            position_m=[seq / 10, 0, 0],
            initialized=True,
            q_global_to_imu_jpl_xyzw=[0, 0, 0, 1],
        )
        | extra
    ).encode()


def grid(seq, stream="a", body=b"\0\1\2\1\1\2", **extra):
    header = (
        sample(seq, stream, width=3, height=2, resolution_m=0.5, origin_xy_m=[-1, -0.5])
        | extra
    )
    return json.dumps(header).encode() + b"\n" + body


class MapTest(unittest.TestCase):
    def setUp(self):
        self.sub = Subscriber(Trail(), mapping=True)

    def test_order_and_restart(self):
        s = self.sub
        s.receive_grid(0, grid(1))
        s.receive(0.1, message(1))
        s.receive(0.2, message(2))
        self.assertEqual(s.grid.t, 0.1)
        self.assertEqual(s.trail.current.t, 0.2)
        s.receive_grid(0.3, grid(2, device_s=0.200001))
        self.assertEqual(s.grid.t, 0.1)
        s.receive_grid(0.4, grid(2))
        s.receive_grid(0.5, grid(1))
        self.assertEqual(s.grid.t, 0.2)
        s.receive(0.6, message(3, initialized=False))
        s.receive_grid(0.7, grid(2))
        self.assertIsNone(s.grid)
        s.receive(0.8, message(1, "b"))
        s.receive_grid(0.9, grid(1, "b"))
        s.receive(1, message(4))
        s.receive_grid(1, grid(4))
        self.assertEqual(s.grid.t, 0.1)
        self.assertEqual(len(s.trail.points), 1)

    def test_extreme_inputs_keep_last_view(self):
        s = self.sub
        s.receive(0, message(1))
        s.receive_grid(0, grid(1))
        s.receive(0.1, message(2))
        s.receive_grid(0.1, grid(2, resolution_m=1e307, origin_xy_m=[1.4e308, 0]))
        s.receive(0.2, message(3, position_m=[1e308, 0, 0]))
        self.assertEqual(s.grid.t, 0.1)
        self.assertEqual(s.trail.current.t, 0.2)

    def test_unseen_old_run_after_subscriber_restart(self):
        s = self.sub
        s.receive_grid(0, grid(1, "b", generation=2))
        s.receive(0, message(1, "b", generation=2))
        self.assertEqual(s.grid.generation, 2)
        for extra in (
            {},
            *({"generation": value} for value in (None, 0, -1, 1, 2, 3.0, True, 2**63)),
        ):
            s.receive(1, message(8, "a", **extra))
            s.receive_grid(1, grid(8, "a", **extra))
        s.receive(1, message(8, "b", generation=3))
        s.receive(1, message(8, "b", generation=2, zero_velocity_update=1))
        s.receive_grid(1, grid(3, "b", generation=1))
        s.receive(2, message(3, "b", generation=2))
        self.assertEqual(s.trail.last, 2)
        self.assertEqual(s.grid.seq, 1)
        self.assertEqual(s.trail.restarts, 0)
        s.receive(3, message(1, "c", generation=3))
        s.receive_grid(3, grid(1, "c", generation=3))
        self.assertEqual(s.grid.generation, 3)
        self.assertEqual(s.trail.restarts, 1)

    def test_confirm_only_on_first_pose_and_transitions(self):
        confirm = Mock(side_effect=[False, True, False, True])
        sub = Subscriber(Trail(), mapping=True, confirm_run=confirm)
        sub.receive_grid(0, grid(1, generation=1))
        sub.receive(0, message(1, generation=1))
        self.assertIsNone(sub.stream)
        self.assertIsNone(sub.grid)
        sub.receive_grid(1, grid(1, "b", generation=2))
        sub.receive(1, message(1, "b", generation=2))
        sub.receive(2, message(2, "b", generation=2))
        sub.receive(3, message(3, generation=1))
        self.assertEqual(sub.grid.generation, 2)
        self.assertEqual(confirm.call_count, 2)
        sub.receive(4, message(1, "c", generation=3))
        self.assertEqual(sub.grid.generation, 2)
        sub.receive(5, message(2, "c", generation=3))
        self.assertEqual(sub.stream, "c" * 32)
        self.assertIsNone(sub.grid)
        self.assertEqual(confirm.call_count, 4)

    def test_capacity_and_sequence(self):
        s = self.sub
        s.receive(0, message(1))
        s.receive(0.1, message(2**64, device_s=0.2))
        s.receive(0.2, message(2))
        s.receive_grid(0.3, grid(2**64, device_s=0.2))
        self.assertIsNone(s.grid)
        s.receive_grid(0.4, grid(2))
        self.assertEqual(s.grid.seq, 2)
        for i in range(1024):
            s.receive(1, message(1, stream_id=f"{i:032x}"))
        s.receive(2, message(2, "b"))
        s.receive(3, message(3))
        self.assertEqual(s.stream, f"{1023:032x}")


class CompatibilityTest(unittest.TestCase):
    def test_pose_only_inputs(self):
        s = Subscriber(Trail())
        s.receive(0, message(1, version=1.0, position_m=[2e9, 0, 0], extra="x" * 20000))
        self.assertEqual(s.trail.current.x, 2e9)


class InvalidTest(unittest.TestCase):
    def test_invalid(self):
        self.sub = Subscriber(Trail(), mapping=True)
        self.sub.receive(0, message(1))
        for raw in [
            b"x",
            grid(1, width=True),
            grid(1, width=10**20),
            grid(1, body=b""),
            grid(1, body=b"\3" * 6),
            grid(1, resolution_m=0),
            grid(1, origin_xy_m=[0, float("inf")]),
        ]:
            self.sub.receive_grid(0, raw)
            self.assertIsNone(self.sub.grid)


def scene():
    from viewer import draw
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 8), layout="constrained")
    sub = Subscriber(Trail(), mapping=True)
    for i, (x, y) in enumerate(
        [(-0.25, 0.25), (0.25, 0.25), (0.25, 0.75), (0.25, 0.75)]
    ):
        q = [0, 0, 2**-0.5, 2**-0.5] if i else [0, 0, 0, 1]
        sub.receive(
            i / 10, message(i, position_m=[x, y, 0], q_global_to_imu_jpl_xyzw=q)
        )
        w, h, x0, y0 = (7, 6, -2, -1) if i == 3 else (4, 3, -1, -0.5)
        cells = bytearray([1] * (w * h))
        for cx, cy, value in [(-0.75, 0.75, 2), (0.75, -0.25, 0), (-1.75, -0.75, 2)]:
            if cx > x0:
                cells[int((cy - y0) * 2) * w + int((cx - x0) * 2)] = value
        sub.receive_grid(
            i / 10, grid(i, width=w, height=h, origin_xy_m=[x0, y0], body=bytes(cells))
        )
        draw(ax, sub.trail, i / 10, "Zenoh replay", sub.grid)
        fig.canvas.draw()
        yield fig, ax
    plt.close(fig)


class DisplayTest(unittest.TestCase):
    def test_large_unknown_border(self):
        from viewer import draw
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots()
        s = Subscriber(Trail(), mapping=True)
        s.receive(0, message(0))
        cells = bytearray(200 * 200)
        for row in range(95, 110):
            cells[row * 200 + 90 : row * 200 + 110] = bytes([1] * 19 + [2])
        s.receive_grid(
            0,
            grid(
                0,
                width=200,
                height=200,
                resolution_m=0.1,
                origin_xy_m=[-10, -10],
                body=bytes(cells),
            ),
        )
        draw(ax, s.trail, 0, "Replay", s.grid)
        fig.canvas.draw()
        self.assertEqual(tuple(ax.images[0].get_extent()), (-10, 10, -10, 10))
        self.assertAlmostEqual(ax.get_xlim()[0], -1.3)
        self.assertAlmostEqual(ax.get_xlim()[1], 1.3)
        plt.close(fig)

    def test_growth(self):
        for i, (_, ax) in enumerate(scene()):
            image = ax.images[0]
            self.assertEqual(image.origin, "lower")
            self.assertEqual(
                tuple(image.get_extent()),
                (-2, 1.5, -1, 2) if i == 3 else (-1, 1, -0.5, 1),
            )
            self.assertEqual(ax.get_aspect(), 1)
            self.assertEqual(
                image.get_array()[3, 2] if i == 3 else image.get_array()[2, 0], 2
            )
            x, y = ax.lines[-1].get_xydata()[0]
            u, v = ax.texts[0].xy
            self.assertAlmostEqual(x if i else y, u if i else v)
            self.assertGreater(v - y if i else u - x, 0)
            if i >= 2:
                self.assertEqual(
                    ax.lines[1].get_xydata()[:3].tolist(),
                    [[-0.25, 0.25], [0.25, 0.25], [0.25, 0.75]],
                )

    def test_mount(self):
        s = Subscriber(Trail(), [0, 0, 1, 0, 1, 0])
        s.receive(0, message(0, q_global_to_imu_jpl_xyzw=[0, 2**-0.5, 0, 2**-0.5]))
        self.assertAlmostEqual(s.trail.current.x, 1)
        self.assertAlmostEqual(s.trail.current.heading, 90)

    def test_restart_orders(self):
        from viewer import draw
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots()
        for grid_first in [True, False]:
            s = Subscriber(Trail(), mapping=True)

            def show(t):
                draw(ax, s.trail, t, "Replay", s.grid)
                fig.canvas.draw()
                return ax.get_title()

            s.receive(0, message(0, initialized=False))
            s.receive_grid(0, grid(0))
            self.assertIn("No full", show(0))
            s.receive(0.1, message(1))
            self.assertIn("Visual initialization", show(0.1))
            self.assertEqual(show(0.7).count("STALE"), 2)
            s.receive(0.8, message(2))
            self.assertIn("Grid STALE", show(0.8))
            s.receive_grid(0.9, grid(1))
            s.receive_grid(1.4, grid(2))
            self.assertIn("Grid Fresh", show(1.4))
            self.assertIn("STALE", show(1.4))
            s.receive(1.5, message(3, initialized=False))
            self.assertIn("No full", show(1.5))
            self.assertFalse(ax.images)
            s.receive(1.6, message(4))
            s.receive_grid(1.6, grid(4))
            b = grid(1, "b", body=b"\1" * 6)
            if grid_first:
                s.receive_grid(1.7, b)
                show(1.7)
                self.assertEqual(s.grid.stream, "a" * 32)
            s.receive(1.8, message(1, "b", position_m=[4, 5, 0]))
            self.assertIn("Resets 2", show(1.8))
            self.assertEqual(len(ax.images), int(grid_first))
            if not grid_first:
                s.receive_grid(1.9, b)
            s.receive(2, message(9))
            s.receive_grid(2, grid(9))
            self.assertNotIn("STALE", show(2))
            self.assertTrue((ax.images[0].get_array() == 1).all())
            self.assertEqual(ax.lines[-1].get_xydata().tolist(), [[4, 5]])
        plt.close(fig)


if __name__ == "__main__":
    import sys
    from pathlib import Path

    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    for i, (fig, ax) in enumerate(scene()):
        path = output / f"map-{i}.png"
        fig.savefig(path)
        print(
            path,
            ax.images[0].get_extent(),
            ax.lines[1].get_xydata().tolist(),
            ax.texts[0].xy,
        )


class OrientationTest(unittest.TestCase):
    def test_full_orientation(self):
        import numpy as np

        s = Subscriber(Trail(), mapping=True)
        for i, (q, axes) in enumerate(
            [
                ([0, 0, 0, 1], np.eye(3)),
                ([0.5, 0.5, 0.5, 0.5], [[0, 1, 0], [0, 0, 1], [1, 0, 0]]),
                ([0, 2**-0.5, 0, 2**-0.5], [[0, 0, -1], [0, 1, 0], [1, 0, 0]]),
                ([2**-0.5, 0, 0, 2**-0.5], [[1, 0, 0], [0, 0, 1], [0, -1, 0]]),
            ]
        ):
            s.receive(i, message(i, q_global_to_imu_jpl_xyzw=q))
            self.assertEqual(s.trail.current.quaternion, tuple(q))
            np.testing.assert_allclose(s.trail.current.axes, axes, atol=1e-10)
        mounted = Subscriber(Trail(), [0, 0, 1, 0, 1, 0], True)
        mounted.receive(0, message(1, q_global_to_imu_jpl_xyzw=[0.5] * 4))
        self.assertEqual(mounted.trail.current.axes, ((0, 0, 1),))


class CalibrationTest(unittest.TestCase):
    def test_camera_forward(self):
        from viewer import camera_forward

        matrix = [[0, 0, 1, 0.11], [1, 0, 0, 0], [0, 1, 0, 0.23]]
        profile = {"T_cam_imu": [matrix, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]]}
        mount = camera_forward(profile)
        s = Subscriber(Trail(), mount, True)
        s.receive(
            0,
            message(
                0,
                position_m=[1, 2, 3],
                q_global_to_imu_jpl_xyzw=[0, 0, 2**-0.5, 2**-0.5],
            ),
        )
        p = s.trail.current
        self.assertEqual((p.x, p.y, p.z), (1, 2, 3))
        self.assertAlmostEqual(p.axes[0][0], -1)
        self.assertAlmostEqual(abs(p.heading), 180)
        for bad in [
            {},
            {"T_cam_imu": [matrix]},
            {"T_cam_imu": [matrix, [[0] * 4] * 3]},
        ]:
            with self.assertRaises(ValueError):
                camera_forward(bad)
