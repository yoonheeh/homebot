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
            for key in ("stream_id", "device_s", "seq"):
                self.assertEqual(p[key], d[key])
            self.assertEqual(len(body), d["width"] * d["height"] * 4)
            path = sessions.setdefault(p["stream_id"], [])
            self.assertEqual(p["seq"], len(path))
            path.append(p)
        self.assertEqual(len(sessions), 2)
        self.assertGreater(max(delays), 0.5)
        for path in sessions.values():
            self.assertGreater(path[-1]["position_m"][0], path[0]["position_m"][0])
            self.assertGreater(path[-1]["q_global_to_imu_jpl_xyzw"][2], 0)

    def test_commands(self):
        with patch.object(manual_mapping, "supervise", return_value=0) as run:
            with patch.object(manual_mapping, "local_router") as router:
                manual_mapping.main([])
            commands = run.call_args.args[0]
            endpoint = router.call_args.args[0]
            self.assertTrue(endpoint.startswith("tcp/127.0.0.1:"))
            for command in commands:
                self.assertEqual(command[-2:], ["--connect", endpoint])
            self.assertEqual(
                [c[1] for c in commands],
                ["-m", "apps/pose_viewer/viewer.py", "scripts/mapping_replay.py"],
            )
            self.assertEqual(commands[1][-4:-2], ["--rerun", "--depth"])
            self.assertNotIn("--trail", commands[1])
            manual_mapping.main(["desktop", "--floor-m", "-0.4", "--matplotlib"])
            self.assertNotIn("--rerun", run.call_args.args[0][1])
            self.assertEqual(run.call_args.args[0][0][-1], "-0.4")
            self.assertEqual(len(run.call_args.args[0]), 2)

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
