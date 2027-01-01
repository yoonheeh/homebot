import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import manual_mapping
import mapping_replay


class CalibrationTest(unittest.TestCase):
    def test_firefly_paths(self):
        original = Path.cwd()
        self.addCleanup(os.chdir, original)
        for path in (None, "calibration files/device.json", "/tmp/device.json"):
            os.chdir(original)
            options = ["--calibration", path] if path else []
            with (
                self.subTest(path=path),
                patch("os.execv") as execute,
                patch("tempfile.mkdtemp", return_value="/tmp/mock"),
                patch("sys.stdout", new_callable=io.StringIO),
            ):
                manual_mapping.main(["firefly", *options])
                self.assertEqual(
                    Path.cwd(), manual_mapping.ROOT / "third_party/open_vins"
                )
                execute.assert_called_once()
                command = execute.call_args.args[1]
                self.assertNotIn("--confirm-run", command)
                self.assertEqual(
                    command[1:4], ["oak_live.py", "--zenoh", "--metric-depth"]
                )
                if path:
                    self.assertEqual(
                        command[-2:], ["--calibration", str(original / path)]
                    )
                else:
                    self.assertNotIn("--calibration", command)

    def test_desktop_forwards_only_to_viewer(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(manual_mapping, "supervise") as run,
        ):
            original = Path.cwd()
            try:
                os.chdir(tmp)
                path = Path("camera profile.json")
                path.write_text("{}")
                for flags in ([], ["--matplotlib"]):
                    manual_mapping.main(
                        [
                            "desktop",
                            "--floor-m",
                            "0",
                            "--calibration",
                            str(path),
                            *flags,
                        ]
                    )
                    mapper, viewer = run.call_args.args[0]
                    self.assertNotIn("--calibration", mapper)
                    self.assertEqual(
                        viewer[viewer.index("--calibration") + 1], str(path.absolute())
                    )
            finally:
                os.chdir(original)

    def test_missing_desktop_file(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(manual_mapping, "supervise") as run,
            patch("sys.stderr", new_callable=io.StringIO) as error,
        ):
            with self.assertRaises(SystemExit) as raised:
                manual_mapping.main(
                    [
                        "desktop",
                        "--floor-m",
                        "0",
                        "--calibration",
                        str(Path(tmp) / "missing.json"),
                    ]
                )
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("desktop calibration file", error.getvalue())
            run.assert_not_called()

    def test_rejects_replay(self):
        for mode in ([], ["replay"]):
            with (
                self.subTest(mode=mode),
                patch("sys.stderr", new_callable=io.StringIO) as error,
                patch.object(manual_mapping, "supervise") as run,
            ):
                with self.assertRaises(SystemExit) as raised:
                    manual_mapping.main([*mode, "--calibration", "device.json"])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn(
                    "--calibration cannot be used with replay", error.getvalue()
                )
                run.assert_not_called()


class ReplayTest(unittest.TestCase):
    def test_replay(self):
        messages = []
        delays = []
        mapping_replay.replay(
            lambda key, data: messages.append((key, data)), delays.append
        )
        sessions = {}
        for (pose_key, pose), (depth_key, depth) in zip(messages[::2], messages[1::2]):
            self.assertEqual(pose_key, "homebot/openvins/pose/v1")
            self.assertEqual(depth_key, "homebot/openvins/depth/v1")
            p = json.loads(pose)
            header, body = depth.split(b"\n", 1)
            d = json.loads(header)
            for key in ("stream_id", "device_s", "seq", "generation"):
                self.assertEqual(p[key], d[key])
            self.assertEqual(len(body), d["width"] * d["height"] * 4)
            path = sessions.setdefault(p["stream_id"], [])
            self.assertEqual(p["seq"], len(path))
            path.append(p)
        self.assertEqual(len(sessions), 2)
        self.assertGreater(max(delays), 0.5)
        for generation, path in enumerate(sessions.values(), 1):
            self.assertEqual(len(path), 100)
            self.assertTrue(
                all(
                    type(p["generation"]) is int and p["generation"] == generation
                    for p in path
                )
            )
            self.assertGreater(path[-1]["position_m"][0], path[0]["position_m"][0])
            self.assertGreater(path[-1]["q_global_to_imu_jpl_xyzw"][2], 0)

    def test_delayed_pairs(self):
        messages = []
        mapping_replay.replay(
            lambda key, data: messages.append((key, data)),
            lambda _: None,
            inject_delayed=True,
        )
        poses = [
            json.loads(raw)
            for key, raw in messages
            if key == "homebot/openvins/pose/v1"
        ]
        depths = [raw for key, raw in messages if key == "homebot/openvins/depth/v1"]
        grids = [raw for key, raw in messages if key == "homebot/openvins/grid/v1"]
        for pose, raw in zip(poses, depths, strict=True):
            depth = json.loads(raw.split(b"\n", 1)[0])
            for key in ("stream_id", "generation", "seq", "device_s"):
                self.assertEqual(pose[key], depth[key])
        current = poses[100]["stream_id"]
        delayed = [p for p in poses[100:] if p["generation"] == 1]
        self.assertEqual(len(delayed), 2)
        for pose, raw in zip(delayed, grids, strict=True):
            header, body = raw.split(b"\n", 1)
            grid = json.loads(header)
            self.assertEqual(len(body), grid["width"] * grid["height"])
            for key in ("stream_id", "generation", "seq", "device_s"):
                self.assertEqual(pose[key], grid[key])
        self.assertEqual(delayed[0]["stream_id"], poses[0]["stream_id"])
        self.assertNotIn(delayed[1]["stream_id"], (current, poses[0]["stream_id"]))
        self.assertEqual(
            [p["seq"] for p in poses if p["stream_id"] == current], list(range(100))
        )
        self.assertEqual(poses[-1]["stream_id"], current)

    def test_commands(self):
        with patch.object(manual_mapping, "supervise", return_value=0) as run:
            with patch.object(manual_mapping, "local_router") as router:
                manual_mapping.main([])
            commands = run.call_args.args[0]
            endpoint = router.call_args.args[0]
            self.assertTrue(endpoint.startswith("tcp/127.0.0.1:"))
            for command in commands:
                self.assertEqual(command[-2:], ["--connect", endpoint])
                self.assertNotIn("--confirm-run", command)
            self.assertEqual(
                [c[1] for c in commands],
                ["-m", "apps/pose_viewer/viewer.py", "scripts/mapping_replay.py"],
            )
            self.assertEqual(commands[1][-4:-2], ["--rerun", "--depth"])
            self.assertNotIn("--trail", commands[1])
            self.assertNotIn("--inject-delayed", commands[2])
            with patch.object(manual_mapping, "local_router"):
                manual_mapping.main(["replay", "--inject-delayed"])
            self.assertEqual(
                ["--inject-delayed" in cmd for cmd in run.call_args.args[0]],
                [False, False, True],
            )
            manual_mapping.main(["desktop", "--floor-m", "-0.4", "--matplotlib"])
            self.assertNotIn("--rerun", run.call_args.args[0][1])
            mapper = run.call_args.args[0][0]
            self.assertEqual(mapper[mapper.index("--floor-m") + 1], "-0.4")
            self.assertEqual(len(run.call_args.args[0]), 2)

    def test_desktop_confirms_run_in_both_children(self):
        with patch.object(manual_mapping, "supervise") as run:
            for flags in ([], ["--matplotlib"]):
                with self.subTest(flags=flags):
                    manual_mapping.main(["desktop", "--floor-m", "0", *flags])
                    mapper, viewer = run.call_args.args[0]
                    self.assertEqual(mapper.count("--confirm-run"), 1)
                    self.assertEqual(viewer.count("--confirm-run"), 1)

    def test_recording(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(manual_mapping, "supervise") as run,
        ):
            path = str(Path(tmp) / "demo.rrd")
            manual_mapping.main(["desktop", "--floor-m", "0", "--save-rrd", path])
            self.assertEqual(
                run.call_args.args[0][1][-4:],
                ["--rerun", "--depth", "--save-rrd", path],
            )

    def test_trail(self):
        with patch.object(manual_mapping, "supervise") as run:
            manual_mapping.main(["desktop", "--floor-m", "0", "--trail"])
            mapper, viewer = run.call_args.args[0]
            self.assertNotIn("--trail", mapper)
            self.assertIn("--trail", viewer)

    def test_cleanup(self):
        for interrupt in (False, True):
            with (
                self.subTest(interrupt=interrupt),
                tempfile.TemporaryDirectory() as tmp,
            ):
                marker = Path(tmp) / "pid"
                child = f"import os,time; open({str(marker)!r},'w').write(str(os.getpid())); time.sleep(30)"
                other = (
                    "import time; time.sleep(30)"
                    if interrupt
                    else "import time; time.sleep(.4); exit(7)"
                )
                code = f"import manual_mapping as m; exit(m.supervise([[{sys.executable!r}, '-c', c] for c in {[child, other]!r}]))"
                with subprocess.Popen(
                    [sys.executable, "-B", "-c", code], cwd=Path(__file__).parent
                ) as proc:
                    if interrupt:
                        for _ in range(100):
                            if marker.exists():
                                break
                            time.sleep(0.02)
                        proc.send_signal(signal.SIGINT)
                    self.assertEqual(proc.wait(timeout=6), 130 if interrupt else 7)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(marker.read_text()), 0)


if __name__ == "__main__":
    unittest.main()
