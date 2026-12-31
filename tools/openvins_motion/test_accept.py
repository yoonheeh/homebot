import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import accept

HERE = Path(__file__).resolve().parent


class Limits(unittest.TestCase):
    def test_edges(self):
        for value, u, limit, status in [
            (4, 1, 5, "pass"),
            (6, 1, 5, "inconclusive"),
            (6.1, 1, 5, "fail"),
            (1, 1, None, "inconclusive"),
        ]:
            self.assertEqual(accept.score(value, u, limit)["status"], status)

    def test_missing_inputs(self):
        self.assertRaises(ValueError, accept.dependency, None)
        for units in ([], ["ms", "mm", "rad", "deg/s", "px"]):
            with self.assertRaisesRegex(ValueError, "units"):
                accept.report(HERE, dict(units=units), None)


@unittest.skipUnless(os.getenv("OAK_AXES"), "set OAK_AXES to pinned #97 or #82 sources")
class Paired(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = Path(os.environ["OAK_AXES"]).resolve()
        self.axes = accept.dependency(self.path)
        self.cfg = json.loads((HERE / "example.json").read_text())
        self.cfg.update(frozen=True, fit_sha256=["1" * 64])
        self.cfg["limits"].update(
            still_s=1,
            gap_s=1.1,
            jump_m=1.5,
            time_s=0.01,
            elevation_deg=1,
            spread_m=0.02,
            spread_deg=1.5,
        )
        self.cfg["trials"] = [self.fixture(i) for i in range(3)]
        self.trial = self.cfg["trials"][0]

    def test_verified_imports(self):
        pins = accept.OAKD if (self.path / "axes.py").exists() else accept.LEGACY
        for name in pins:
            (self.root / name).write_bytes((self.path / name).read_bytes())
        for extra in ("numpy.py", "capture.py", "__init__.py"):
            (self.root / extra).write_text("raise AssertionError('unexpected import')")
        with patch.dict(sys.modules, {Path(name).stem: None for name in pins}):
            loaded = accept.dependency(self.root)
            self.assertTrue(callable(loaded.turns))
            self.assertTrue(callable(loaded.records))
        extra = "oak_axes.py" if pins is accept.OAKD else "axes.py"
        (self.root / extra).write_text("")
        with self.assertRaisesRegex(ValueError, "mixed"):
            accept.dependency(self.root)
        (self.root / extra).unlink()
        for name in pins:
            file = self.root / name
            file.write_text("raise AssertionError('unexpected import')")
            with self.assertRaisesRegex(ValueError, "unexpected calibration source"):
                accept.dependency(self.root)
            file.write_bytes((self.path / name).read_bytes())

    def fixture(self, i):
        # Optical forward along IMU +Y tilted 8 degrees down.
        R = self.axes.Rotation
        cam = R.from_euler("x", 98, degrees=True)
        header = (
            "450 450 320 200 "
            + " ".join(str(v) for row in cam.as_matrix() for v in [*row, 0])
            + "\n"
        )
        binary = self.root / f"{i}.bin"
        with binary.open("wb") as f:
            f.write((header * 2).encode())
            for j in range(2001):
                t = j / 200
                z = 90 if 5 <= t < 6 else -90 if 6 <= t < 7 else 0
                x = 20 if 9 <= t else 0
                f.write(
                    f"I {t} {math.radians(x)} 0 {math.radians(z)} 0 0 9.81\n".encode()
                )
                if j % 200 == 0 and t >= 2:
                    f.write(f"F {t}\n".encode())
                    f.write(bytes([i]) * 512000)
            f.write(b"E\n")
        poses = [accept.POSE]
        motion = [accept.FLOW]
        stops = {}
        for t in range(2, 11):
            y = int(5 <= t < 8)
            yaw = 90 if t == 6 else 0
            q = R.from_euler("zx", [yaw, 20 if t == 10 else 0], degrees=True).as_quat()
            poses.append(f"{t},0,{y},0," + ",".join(map(str, q)) + f",{int(t > 2)}")
            motion.append(f"{t},50,1,0,1,0.1")
            if t > 2:
                stops[accept.STOPS[t - 3]] = [t, y, 0, 0, yaw, 0.001, 0.1]
        for role in ("original", "candidate"):
            (self.root / f"{role}{i}.csv").write_text("\n".join(poses))
        (self.root / "flow.csv").write_text("\n".join(motion))
        turns = {
            k: [*cam.apply(v), 0.5]
            for k, v in dict(
                left=[0, 0, 90], right=[0, 0, -90], pitch=[20, 0, 0]
            ).items()
        }
        return dict(
            device="fixture",
            mount="rig",
            survey_id=str(i),
            independent_survey=True,
            held_out=True,
            clock_verified=True,
            time_bound_s=0.001,
            raw_sha256=accept.digest(binary),
            motion="flow.csv",
            original=dict(binary=binary.name, poses=f"original{i}.csv"),
            candidate=dict(binary=binary.name, poses=f"candidate{i}.csv"),
            bias_end_s=2.5,
            stationary=dict(still=True, rest=True),
            stops=stops,
            elevation_deg=dict(B=[-8, 0.1], C=[-8, 0.1]),
            turns_deg=dict(B=turns, C=turns),
        )

    def run_report(self, expected, axes=True):
        manifest = self.root / "input.json"
        manifest.write_text(json.dumps(self.cfg))
        cmd = [sys.executable, "-B", HERE / "accept.py", manifest]
        if axes:
            cmd.extend(["--axes", self.path])
        run = subprocess.run(cmd, capture_output=True, text=True)
        self.assertTrue(run.stdout, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["status"], expected, str(report)[:1200])
        self.assertEqual(
            run.returncode, {"pass": 0, "fail": 1, "inconclusive": 2}[expected]
        )
        return report

    def test_route(self):
        self.run_report("pass")
        self.run_report("inconclusive", False)

    def test_wrong_sign_and_missing_survey(self):
        self.trial["turns_deg"]["B"]["left"] = [0, 89, -12, 0.5]
        del self.trial["elevation_deg"]["C"]
        report = self.run_report("fail")
        checks = report["trials"][0]["candidate"]["checks"]
        self.assertEqual(checks["B_left_gyro_deg"]["status"], "fail")
        self.assertEqual(checks["C_elevation"]["status"], "inconclusive")

    def test_reuse(self):
        self.cfg["fit_sha256"] = [self.trial["raw_sha256"]]
        self.run_report("inconclusive")
        self.cfg["fit_sha256"] = ["1" * 64]
        self.cfg["trials"][1] = self.trial
        self.run_report("inconclusive")

    def test_unreliable_clock(self):
        self.trial["time_bound_s"] = 1
        self.run_report("inconclusive")

    def test_incomplete(self):
        del self.trial["stops"]["home"]
        self.run_report("inconclusive")

    def test_drift(self):
        p = self.root / "candidate0.csv"
        p.write_text(p.read_text().replace("4,0,0,0,", "4,0,0.03,0,"))
        self.run_report("fail")

    def test_spread_and_scale(self):
        p = self.root / "candidate0.csv"
        original = p.read_text()
        for y in (1.03, 1.1):
            p.write_text(original.replace("5,0,1,0,", f"5,0,{y},0,"))
            r = self.run_report("fail")
            self.assertEqual(r["checks"]["forward_m"]["status"], "fail")
            self.assertEqual(
                r["trials"][0]["candidate"]["checks"]["forward_m"]["status"],
                "pass" if y == 1.03 else "fail",
            )

    def test_missing_limit(self):
        self.cfg["limits"]["home_m"] = None
        r = self.run_report("inconclusive")
        self.assertEqual(
            r["trials"][0]["candidate"]["checks"]["forward_m"]["status"], "pass"
        )

    def test_lost_pose(self):
        p = self.root / "candidate0.csv"
        p.write_text(
            "\n".join(
                row for row in p.read_text().splitlines() if not row.startswith("6,")
            )
        )
        self.run_report("inconclusive")

    def test_baseline(self):
        p = self.root / "candidate0.csv"
        p.write_text(
            "\n".join(
                row[:-1] + "0" if row.startswith("3,") else row
                for row in p.read_text().splitlines()
            )
        )
        self.run_report("inconclusive")

    def test_imu_gap(self):
        p = self.root / "0.bin"
        p.write_bytes(
            b"\n".join(
                line
                for line in p.read_bytes().split(b"\n")
                if not line.startswith((b"I 4.015 ", b"I 4.02 "))
            )
        )
        self.trial["raw_sha256"] = accept.digest(p)
        self.run_report("inconclusive")

    def test_jump_and_return(self):
        p = self.root / "candidate0.csv"
        p.write_text(p.read_text().replace("8,0,0,0,", "8,0,3,0,"))
        r = self.run_report("fail")
        checks = r["trials"][0]["candidate"]["checks"]
        for key in ("jump_m", "home_m"):
            self.assertEqual(checks[key]["status"], "fail")

    def test_unmeasured_run(self):
        self.trial["stops"] = {}
        self.trial["independent_survey"] = False
        self.cfg["trials"] = [self.trial]
        self.run_report("inconclusive")
