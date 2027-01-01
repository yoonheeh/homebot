"""Hardware-free tests for the optional stereo publisher."""

import io
import json
import runpy
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import cv2
import metric_depth as depth
import numpy as np
import pose_stream

with patch.dict(sys.modules, depthai=MagicMock()):
    import oak_live

    if Path(__file__).with_name("capture.py").is_file():
        from capture import Profile, capture
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from infrastructure.tools.calibration.oakd.capture import Profile, capture

K = np.array([[400.0, 0, 320], [0, 400, 200], [0, 0, 1]])
D = np.zeros(5)
T = np.column_stack((np.eye(3), [0.01, 0.02, 0.03]))
LR = np.column_stack((np.eye(3), [-0.08, 0.0, 0.0]))


class DepthTest(unittest.TestCase):
    def test_unrelated_and_unresolved(self):
        stereo = depth.Stereo([(K, D, T)] * 2, LR)
        rng = np.random.default_rng(14)
        left, right = rng.integers(256, size=(2, 400, 640), dtype=np.uint8)
        for other in (right, np.roll(left, -1, axis=1)):
            z = stereo.compute(left, other)
            self.assertLess(np.isfinite(z).mean(), 0.001)

    def test_missing_texture_and_occlusion(self):
        stereo = depth.Stereo([(K, D, T)] * 2, LR)
        left = np.random.default_rng(42).integers(256, size=(400, 640), dtype=np.uint8)
        right = np.roll(left, -16, axis=1)
        right[90:310, 180:440] = 128
        for both in (False, True):
            if both:
                left[90:310, 196:456] = 128
            z = stereo.compute(left, right)
            self.assertTrue(np.isnan(z[120:280, 250:400]).all())
            self.assertGreater((np.abs(z[:, 480:600] - 2) < 0.1).mean(), 0.95)

    def test_thin_streak_on_repeating_texture(self):
        stereo = depth.Stereo([(K, D, T)] * 2, LR)
        # Both offsets match the stripes, but only the plane has local support.
        tile = np.random.default_rng(9).integers(256, size=(400, 12), dtype=np.uint8)
        left = np.tile(tile, (1, 54))[:, :640]
        disparity = np.full(left.shape, 16 * 16, dtype=np.int16)
        disparity[200, 100:500] = 4 * 16
        stereo.matcher = Mock()
        stereo.matcher.compute.return_value = disparity
        z = stereo.compute(left, np.roll(left, -16, axis=1))
        self.assertTrue(np.isnan(z[200, 100:500]).all())
        np.testing.assert_allclose(z[199, 100:500], 2)

    def test_noisy_textured_plane(self):
        stereo = depth.Stereo([(K, D, T)] * 2, LR)
        rng = np.random.default_rng(30)
        left = rng.integers(256, size=(400, 640), dtype=np.uint8)
        left = cv2.GaussianBlur(left, (7, 7), 1.5)
        for shift in (4, 16):
            right = np.roll(left, -shift, axis=1) * 1.1 + rng.normal(0, 4, left.shape)
            z = stereo.compute(left, np.clip(right, 0, 255).astype(np.uint8))
            self.assertGreater(
                (np.abs(z[:, 110:620] * shift / 32 - 1) < 0.1).mean(), 0.9
            )

    def test_ranges(self):
        stereo = depth.Stereo([(K, D, T)] * 2, LR)
        left = np.random.default_rng(1).integers(256, size=(400, 640), dtype=np.uint8)
        for shift in (16, 32):
            z = stereo.compute(left, np.roll(left, -shift, axis=1))
            self.assertTrue(np.isnan(z[:, 0]).all())
            self.assertAlmostEqual(
                np.nanmedian(z[:, 150:550]), 32 / shift, delta=0.05 * 32 / shift
            )
        self.assertTrue(np.isnan(stereo.compute(left, left)).all())

    def test_geometry(self):
        lr = LR.copy()
        lr[:, :3] = cv2.Rodrigues(np.array([0.02, 0.03, 0.01]))[0]
        lr[1, 3] = 0.004
        stereo = depth.Stereo([(K, D, T)] * 2, lr)
        point = np.array([0.3, 0.2, 2.0, 1.0])
        pixels = []
        for maps, xyz in zip(stereo.maps, [T @ point, lr @ np.r_[T @ point, 1]]):
            uv = K @ xyz
            x, y = maps
            row, col = np.unravel_index(
                np.argmin((x - uv[0] / uv[2]) ** 2 + (y - uv[1] / uv[2]) ** 2), x.shape
            )
            pixels.append((col, row))
        self.assertLessEqual(abs(pixels[0][1] - pixels[1][1]), 1)
        fx, fy, cx, cy = stereo.intrinsics
        x, y, z = stereo.transform @ point
        np.testing.assert_allclose(
            [fx * x / z + cx, fy * y / z + cy], pixels[0], atol=0.6
        )

    def test_fixture(self):
        for run in ("a" * 32, "b" * 32):
            pose, data = depth.fixture(run, 3, 1.234567)
            header, body = data.split(b"\n", 1)
            h = json.loads(header)
            self.assertNotIn(b" ", header)
            for key in ("seq", "stream_id", "device_s"):
                self.assertEqual(h[key], pose[key])
            self.assertEqual(
                (h["stream_id"], h["seq"], h["device_s"]), (run, 3, 1.234567)
            )
            z = np.frombuffer(body, "<f4").reshape(h["height"], h["width"])
            self.assertAlmostEqual(float(np.nanmedian(z)), 1.94, places=6)
            self.assertTrue(np.isnan(z[0, 0]))
            pub = Mock()
            pose_stream.publish(
                pub, ["1.234567,0,0,0,0,0,0,1,1,0,0,0,0,0,0"], "live", run
            )
            self.assertEqual(json.loads(pub.put.call_args.args[0])["stream_id"], run)

    def test_flags(self):
        with (
            patch.dict(sys.modules, depthai=MagicMock()),
            patch("sys.argv", ["oak_live.py", "--metric-depth"]),
            patch("sys.stderr", io.StringIO()),
            self.assertRaises(SystemExit) as error,
        ):
            runpy.run_path(oak_live.__file__, run_name="__main__")
        self.assertEqual(error.exception.code, 2)
        with (
            patch.dict(sys.modules, depthai=MagicMock()),
            patch("sys.argv", ["oak_live.py", "--zenoh", "--metric-depth"]),
            patch.object(pose_stream, "next_generation", return_value=42),
            patch("subprocess.Popen") as process,
            patch.object(depth, "capture_with_depth") as capture,
            self.assertRaises(SystemExit),
        ):
            runpy.run_path(oak_live.__file__, run_name="__main__")
        command = process.call_args.args[0]
        run = command[command.index("--stream-id") + 1]
        self.assertRegex(run, "^[0-9a-f]{32}$")
        self.assertEqual(run, capture.call_args.args[1])
        self.assertEqual(command[command.index("--generation") + 1], "42")
        self.assertEqual(capture.call_args.kwargs["generation"], 42)
        pose, raw = depth.fixture(run, 1, 1, generation=42)
        self.assertEqual(pose["generation"], 42)
        self.assertEqual(json.loads(raw.split(b"\n", 1)[0])["generation"], 42)

    def run_capture(self, worker, profile=None, dataset=None):
        pipeline = Mock()
        dev = pipeline.getDefaultDevice.return_value
        dev.readFactoryCalibrationRaw.return_value = b"factory"
        dev.getDeviceName.return_value = "OAK-D-LITE"
        dev.getConnectedIMU.return_value = "BMI270"
        cal = dev.readCalibration.return_value
        cal.getCameraIntrinsics.return_value = K.tolist()
        cal.getDistortionCoefficients.return_value = D.tolist()
        cal.getImuToCameraExtrinsics.return_value = np.column_stack(
            (np.eye(3), [1.0, 2.0, 3.0])
        ).tolist()
        cal.getCameraExtrinsics.return_value = np.column_stack(
            (np.eye(3), [-8.0, 0.0, 0.0])
        ).tolist()

        def frame(ms):
            f = Mock()
            f.getSequenceNum.return_value = ms
            f.getTimestampDevice.return_value = timedelta(milliseconds=ms)
            f.getTimestamp.return_value = timedelta(milliseconds=ms + 1000)
            f.getCvFrame.return_value = np.full((400, 640), ms, np.uint8)
            return f

        left, right, imu = Mock(), Mock(), Mock()
        for cam, stamps in [(left, [10, 20, 80, 140]), (right, [20, 80, 140])]:
            cam.build.return_value.requestOutput.return_value.createOutputQueue.return_value.tryGet.side_effect = list(
                map(frame, stamps)
            )
        pipeline.create.side_effect = [left, right, imu]
        packets = []
        for ms in (5, 25, 40, 85, 105, 145):
            sensor = Mock(sequence=ms, x=ms / 100, y=2.0, z=3.0)
            sensor.getTimestampDevice.return_value = timedelta(milliseconds=ms)
            gyro = Mock(sequence=ms, x=0.1, y=-0.2, z=0.3)
            gyro.getTimestampDevice.return_value = timedelta(milliseconds=ms)
            packets.append(Mock(acceleroMeter=sensor, gyroscope=gyro))
        imu.out.createOutputQueue.return_value.tryGetAll.side_effect = [
            [Mock(packets=packets)],
            [],
            [],
            [],
        ]
        stop = Mock()
        stop.exists.side_effect = [False] * 4 + [True]
        pipe = io.BytesIO()
        with patch("builtins.print"):
            capture(
                pipeline,
                pipe,
                10,
                stop_file=stop,
                depth=worker,
                profile=profile,
                dataset=dataset,
            )
        self.assertEqual(pipeline.create.call_count, 3)
        return pipe.getvalue()

    def test_capture(self):
        worker = Mock()
        self.assertEqual(self.run_capture(None), self.run_capture(worker))
        self.assertEqual(worker.offer.call_count, 3)
        stamp, images = worker.offer.call_args_list[0].args
        self.assertEqual(stamp, 0.02)
        for image in images:
            self.assertTrue((image == 20).all())
        cameras, lr = worker.configure.call_args.args
        np.testing.assert_allclose(lr, LR)
        np.testing.assert_allclose(cameras[0][2], T)

    def test_original_before_remap(self):
        if Path(__file__).with_name("calibration.py").is_file():
            import dataset
        else:
            from infrastructure.tools.calibration.oakd import dataset
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(globals(), D=np.array([0.15, 0, 0, 0, 0])),
        ):
            root = Path(directory) / "run"
            expected = self.run_capture(None)
            with dataset.Writer(root) as writer:
                actual = self.run_capture(None, dataset=writer)
            exported = io.BytesIO()
            dataset.export(root, exported)
            self.assertTrue(actual == expected == exported.getvalue())
            self.assertNotIn(bytes([20]) * 512000, actual)
            self.assertIn(bytes([20]) * 512000, (root / "samples").read_bytes())

    def test_profile_replay(self):
        if Path(__file__).with_name("calibration.py").is_file():
            import calibration
            import dataset
        else:
            from infrastructure.tools.calibration.oakd import calibration, dataset

        raw = self.run_capture(None)
        rotation = cv2.Rodrigues(np.array([0.1, 0.2, -0.1]))[0]
        left = np.column_stack((rotation, [0.02, 0.03, 0.04]))
        right = left.copy()
        right[0, 3] -= 0.06
        base = {
            "gyro_bias": [0] * 3,
            "accel_bias": [0] * 3,
            "accel_scale": [1] * 3,
            "T_cam_imu": [left.tolist(), right.tolist()],
        }
        for offset, stamps in [
            (0, [0.02, 0.08, 0.14]),
            (0.02, [0.02, 0.08]),
            (-0.02, [0.08, 0.14]),
            (-0.015, [0.08, 0.14]),  # first corrected IMU equals first frame
        ]:
            with (
                self.subTest(offset=offset),
                tempfile.TemporaryDirectory() as directory,
            ):
                data = dict(base, imu_minus_camera_s=offset)
                if offset:
                    data.update(
                        gyro_bias=[0.01, 0.02, 0.03],
                        accel_bias=[0.4, 0.5, 0.6],
                        accel_scale=[1.1, 0.9, 1.2],
                    )
                path = Path(directory) / "profile.json"
                path.write_text(json.dumps(data))
                expected = io.BytesIO()
                calibration.replay(io.BytesIO(raw), expected, data)
                worker = Mock()

                root = Path(directory) / "run"
                with dataset.Writer(root) as writer:
                    actual = self.run_capture(worker, Profile(path), writer)
                exported = io.BytesIO()
                dataset.export(root, exported)
                self.assertTrue(exported.getvalue() == actual)
                info = dataset.validate(root)
                self.assertEqual(info["rejected_images"], 1)
                self.assertGreater(info["streams"]["left"]["lost"], 0)
                items = list(dataset.events(root, info))
                pairs = [(f, b) for k, f, b in items if k == "pair"]
                self.assertEqual(len(pairs), 3)
                for (fields, pixels), ms in zip(pairs, [20, 80, 140]):
                    self.assertEqual(fields[:4], [ms / 1000, ms, ms / 1000, ms])
                    self.assertEqual(fields[-1], (1000 + ms) / 1000)
                    self.assertTrue(pixels == bytes([ms]) * calibration.PAIR)
                self.assertEqual(
                    items[0][1], [0.005, 5, 0.005, 5, 0.1, -0.2, 0.3, 0.05, 2.0, 3.0]
                )
                samples = root / "samples"
                saved = samples.read_bytes()
                for broken in [
                    saved[:-100],
                    saved.replace(bytes([80]) * 100, bytes(100), 1),
                ]:
                    samples.write_bytes(broken)
                    with self.assertRaises(ValueError):
                        dataset.validate(root)
                samples.unlink()
                with self.assertRaises(FileNotFoundError):
                    dataset.validate(root)
                self.assertTrue(
                    actual == expected.getvalue(), "live stream differs from replay"
                )
                self.assertEqual(
                    [c.args[0] for c in worker.offer.call_args_list], stamps
                )
                stereo = depth.Stereo(*worker.configure.call_args.args)
                np.testing.assert_allclose(stereo.transform, left, atol=1e-8)
                self.assertAlmostEqual(stereo.scale, 400 * 0.06)
                image = np.random.default_rng(2).integers(
                    256, size=(400, 640), dtype=np.uint8
                )
                z = stereo.compute(image, np.roll(image, -12, axis=1))
                self.assertAlmostEqual(float(np.nanmedian(z)), 2, delta=0.05)

    def test_standalone_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(shutil.copy(oak_live.__file__, directory))
            shutil.copy(capture.__code__.co_filename, directory)
            path = script.with_name("stationary.json")
            path.write_text(
                json.dumps(
                    {
                        "gyro_bias": [0] * 3,
                        "accel_bias": [0] * 3,
                        "accel_scale": [1] * 3,
                    }
                )
            )
            with (
                patch.dict(sys.modules, depthai=MagicMock()),
                patch.object(sys, "path", [directory, *sys.path]),
                patch(
                    "sys.argv",
                    [
                        str(script),
                        "--calibration",
                        str(path),
                        "--zenoh",
                        "--metric-depth",
                    ],
                ),
                patch("subprocess.Popen"),
                patch.object(pose_stream, "next_generation", return_value=42),
                patch.object(depth, "capture_with_depth") as launch,
                self.assertRaises(SystemExit),
            ):
                runpy.run_path(str(script), run_name="__main__")
            configured = launch.call_args.args[0]
            self.assertEqual(configured.func.__module__, "capture")
            worker = Mock()
            self.assertEqual(
                self.run_capture(worker, configured.keywords["profile"]),
                self.run_capture(None),
            )
            np.testing.assert_allclose(worker.configure.call_args.args[1], LR)

    def test_invalid_profile_before_capture(self):
        base = {"gyro_bias": [0] * 3, "accel_bias": [0] * 3, "accel_scale": [1] * 3}
        reflection = T.copy()
        reflection[0, 0] = -1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            for contents in [
                None,
                "{",
                "{}",
                *[
                    json.dumps(dict(base, **change))
                    for change in [
                        {"gyro_bias": [0]},
                        {"accel_bias": [0, 0, float("nan")]},
                        {"accel_scale": [0, 1, 1]},
                        {"imu_minus_camera_s": 0.101},
                        {"T_cam_imu": [T.tolist()]},
                        {"T_cam_imu": [T.tolist()] * 2},
                        {"T_cam_imu": [reflection.tolist(), LR.tolist()]},
                    ]
                ],
            ]:
                if contents is not None:
                    path.write_text(contents)
                with (
                    patch.dict(sys.modules, depthai=MagicMock()),
                    patch("sys.argv", ["oak_live.py", "--calibration", str(path)]),
                    patch("sys.stderr", io.StringIO()) as errors,
                    patch("subprocess.Popen") as process,
                    self.assertRaises(SystemExit) as error,
                ):
                    runpy.run_path(oak_live.__file__, run_name="__main__")
                self.assertEqual(error.exception.code, 2)
                self.assertIn("Invalid calibration", errors.getvalue())
                process.assert_not_called()

    def test_stalled(self):
        started, release = threading.Event(), threading.Event()

        def stall(data):
            started.set()
            self.assertTrue(release.wait(3))

        pub = Mock()
        pub.put.side_effect = stall
        with depth.ThreadPoolExecutor(max_workers=1) as pool:
            worker = depth.Worker(pub, "a" * 32, pool)
            worker.dataset = Mock()
            worker.configure([(K, D, T)] * 2, LR)
            images = [np.zeros((400, 640), np.uint8)] * 2
            worker.offer(0.001, images)
            try:
                self.assertTrue(started.wait(2))
                for i in range(1, 100):
                    worker.offer(i, images)
                self.assertEqual(worker.seq, 1)
            finally:
                release.set()
            worker.pending.result()
            worker.dataset.event.assert_any_call("depth", 99, "busy")
            worker.dataset.event.assert_any_call("depth", 0.001, "published", 0)
            worker.offer(0.1, images)
            worker.dataset.event.assert_called_with("depth", 0.1, "throttled")
            pub.put.assert_called_once()
            header, body = pub.put.call_args.args[0].split(b"\n", 1)
            self.assertEqual(json.loads(header)["device_s"], 0.001)
            self.assertTrue(np.isnan(np.frombuffer(body, "<f4")).all())


if __name__ == "__main__":
    unittest.main()
