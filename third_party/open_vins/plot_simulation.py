"""Save a Rerun recording next to each OpenVINS simulation CSV."""

import argparse
from pathlib import Path

import numpy as np
import rerun as rr
import rerun.blueprint as rrb


def record(path: Path) -> None:
    samples = np.genfromtxt(path, delimiter=",", names=True, ndmin=1)
    seconds = samples["imu_s"] - samples["imu_s"][0]
    timeline = [rr.TimeColumn("elapsed", duration=seconds)]
    rr.init("openvins", recording_id=path.stem)
    rr.save(path.with_suffix(".rrd"))
    rr.send_blueprint(
        rrb.Horizontal(
            rrb.Spatial3DView(origin="/trajectory", name=path.stem),
            rrb.Vertical(
                rrb.TimeSeriesView(origin="/position_m", name="Position error (m)"),
                rrb.TimeSeriesView(origin="/orientation_deg", name="Orientation error (°)"),
            ),
        )
    )
    rr.log("trajectory", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    for name, prefix, color in (
        ("truth", "true", [44, 190, 140]),
        ("estimate", "est", [255, 135, 45]),
    ):
        xyz = np.column_stack([samples[f"{prefix}_{axis}"] for axis in "xyz"])
        entity = f"trajectory/{name}"
        rr.log(entity, rr.LineStrips3D([xyz], colors=[color]), static=True)
        rr.log(f"{entity}/current", rr.Points3D.from_fields(colors=[color]), static=True)
        rr.send_columns(
            f"{entity}/current", indexes=timeline, columns=rr.Points3D.columns(positions=xyz)
        )
    for metric in ("position_m", "orientation_deg"):
        rr.send_columns(metric, indexes=timeline, columns=rr.Scalars.columns(scalars=samples[metric]))
    rr.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="+", type=Path)
    for csv in parser.parse_args().csv:
        record(csv)
