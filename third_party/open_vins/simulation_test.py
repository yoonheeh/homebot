#!/usr/bin/env python3
"""Run the OpenVINS binary and independently check the recorded samples."""

import csv
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest

# Expected updates and measured Mac RMSE (meters, degrees, meters/second).
BASELINES = {
    "tum_corridor1_512_16_okvis": (2921, 0.03856032, 0.07262841, 0.00685493),
    "udel_arl_short": (8798, 0.07172595, 0.62384002, 0.01653262),
}
METRICS = ("position_m", "orientation_deg", "velocity_mps")


def check_samples(rows, baseline):
    expected_count, *reference = baseline
    sums = [0.0] * 3
    previous = None
    count = 0
    for count, row in enumerate(rows, 1):
        values = {key: float(value) for key, value in row.items()}
        if not all(map(math.isfinite, values.values())):
            raise ValueError(f"Nonfinite sample {count}")
        time = values["imu_s"]
        if previous is not None and abs(time - previous - 0.1) > 1e-6:
            raise ValueError(f"Unexpected timestamp at sample {count}: {previous} -> {time}")
        previous = time
        position = math.dist(
            [values[f"true_{axis}"] for axis in "xyz"],
            [values[f"est_{axis}"] for axis in "xyz"],
        )
        if not math.isclose(position, values["position_m"], abs_tol=1e-12):
            raise ValueError(f"Incorrect position error at sample {count}")
        for i, metric in enumerate(METRICS):
            sums[i] += values[metric] ** 2

    if count != expected_count:
        raise ValueError(f"Expected {expected_count} samples, got {count}")
    for metric, total, measured in zip(METRICS, sums, reference):
        error = math.sqrt(total / count)
        limit = 1.25 * measured
        if error > limit:
            raise ValueError(f"{metric} RMSE {error:.8g} exceeds {limit:.8g}")


class SimulationTest(unittest.TestCase):
    def test_trajectories(self):
        directory = Path(os.environ["TEST_TMPDIR"])
        subprocess.run([*command, directory], check=True)
        for name, baseline in BASELINES.items():
            with self.subTest(trajectory=name), (directory / f"{name}.csv").open() as csv_file:
                check_samples(csv.DictReader(csv_file), baseline)

    def test_rejects_bad_samples(self):
        row = dict.fromkeys("imu_s true_x true_y true_z est_x est_y est_z".split(), 0.0)
        row.update(dict.fromkeys(METRICS, 0.0))
        baseline = (1, *BASELINES["tum_corridor1_512_16_okvis"][1:])
        check_samples([row], baseline)
        with self.assertRaisesRegex(ValueError, "position_m RMSE"):
            check_samples([dict(row, est_x=1, position_m=1)], baseline)
        for metric in METRICS[1:]:
            with self.assertRaisesRegex(ValueError, f"{metric} RMSE"):
                check_samples([{**row, metric: 1}], baseline)
        with self.assertRaisesRegex(ValueError, "Nonfinite"):
            check_samples([dict(row, velocity_mps=math.nan)], baseline)
        with self.assertRaisesRegex(ValueError, "Expected 1 samples"):
            check_samples([], baseline)
        with self.assertRaisesRegex(ValueError, "Unexpected timestamp"):
            check_samples([row, dict(row, imu_s=0.2)], (2, *baseline[1:]))


if __name__ == "__main__":
    command = sys.argv[1:]
    unittest.main(argv=sys.argv[:1])
