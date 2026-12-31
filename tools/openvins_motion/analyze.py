"""Compare OpenVINS and left-image measurements at surveyed stops."""

import argparse
import csv
import json
import math
from statistics import median


def read(path, header):
    rows = {}
    with open(path, newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != header.split(","):
            raise ValueError(f"{path}: expected {header}")
        last = -math.inf
        for line, row in enumerate(reader, 2):
            if len(row) != len(header.split(",")):
                raise ValueError(f"{path}:{line}: wrong column count")
            t, *values = map(float, row)
            if not math.isfinite(t) or t <= last:
                raise ValueError(f"{path}:{line}: expected increasing device seconds")
            rows[t] = values
            last = t
    return rows


def heading(q, axis):
    # Transpose the global-to-IMU JPL matrix to express the surveyed
    # body direction in global coordinates. Only horizontal components matter.
    x, y, z, w = q
    a, b, c = axis
    east = (
        (1 - 2 * (y * y + z * z)) * a
        + 2 * (x * y - z * w) * b
        + 2 * (x * z + y * w) * c
    )
    north = (
        2 * (x * y + z * w) * a
        + (1 - 2 * (x * x + z * z)) * b
        + 2 * (y * z - x * w) * c
    )
    if math.hypot(east, north) < 0.1:
        raise ValueError("survey axis nearly vertical")
    return math.atan2(north, east)


def summary(values):
    return dict(median=median(values), peak=max(values)) if values else None


def analyze(poses, motion, stops, axis):
    if (
        len(stops) < 2
        or not set(stops) <= motion.keys()
        or not set(poses) <= motion.keys()
    ):
        raise ValueError(
            "need two or more stops and exact device_s matches in motion CSV"
        )
    if not math.isclose(math.hypot(*axis), 1, abs_tol=1e-6):
        raise ValueError("expected unit IMU direction")
    for p in poses.values():
        if (
            not all(map(math.isfinite, p))
            or abs(math.hypot(*p[3:7]) - 1) > 1e-5
            or p[-1] not in (0, 1)
        ):
            raise ValueError("invalid pose")
    for n, dx, dy, d, g in motion.values():
        if (
            not n.is_integer()
            or n < 0
            or not 0 <= g < math.inf
            or (
                n >= 10
                and not (0 <= d < math.inf and math.isfinite(dx) and math.isfinite(dy))
            )
        ):
            raise ValueError("invalid motion")
    first = next(iter(stops))
    if first not in poses:
        raise ValueError("missing starting pose")
    origin = poses[first]
    yaw = heading(origin[3:7], axis)
    cos, sin = math.cos(yaw), math.sin(yaw)
    report = []
    start = first
    for end, ref in stops.items():
        x, y, z, angle, m_bound, deg_bound = ref
        if (
            not all(map(math.isfinite, ref))
            or min(m_bound, deg_bound) < 0
            or (end == first and any(ref[:4]))
        ):
            raise ValueError(
                "expected finite relative measurements from zero and nonnegative bounds"
            )
        times = [t for t in motion if start < t <= end]
        fresh = [t for t in times if t in poses]
        flow = [motion[t][3] for t in times if motion[t][0] >= 10]
        item = dict(
            device_s=end,
            reference=ref,
            frames=len(times),
            missing_poses=len(times) - len(fresh),
            initialized_rows=sum(int(poses[t][-1]) for t in fresh),
            max_frame_interval_s=max(
                (b - a for a, b in zip([start] + times, times)), default=0
            ),
            max_pose_gap_s=max(
                (b - a for a, b in zip([start] + fresh, fresh + [end])), default=0
            ),
            usable_flow_frames=len(flow),
            distance_px=summary(flow),
            peak_gyro_rad_s=summary([motion[t][-1] for t in times]),
            estimate=None,
        )
        if end in poses:
            p = poses[end]
            u, v, h = [p[i] - origin[i] for i in range(3)]
            pos = [cos * u + sin * v, cos * v - sin * u, h]
            deg = math.degrees(heading(p[3:7], axis) - yaw)
            error = math.dist(pos, [x, y, z])
            diff = math.remainder(deg - angle, 360)
            item["estimate"] = dict(
                position_m=pos,
                heading_deg=math.remainder(deg, 360),
                initialized=bool(p[-1]),
                error_m=error,
                error_deg=diff,
                error_range_m=[max(0, error - m_bound), error + m_bound],
                abs_error_range_deg=[
                    max(0, abs(diff) - deg_bound),
                    min(180, abs(diff) + deg_bound),
                ],
            )
        report.append(item)
        start = end
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("poses", "motion", "stops"):
        parser.add_argument(name)
    parser.add_argument("--axis", nargs=3, type=float, required=True)
    args = parser.parse_args()
    try:
        result = analyze(
            read(args.poses, "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized"),
            read(
                args.motion, "device_s,tracks,dx_px,dy_px,distance_px,peak_gyro_rad_s"
            ),
            read(args.stops, "device_s,x_m,y_m,z_m,heading_deg,bound_m,bound_deg"),
            args.axis,
        )
        print(json.dumps(result, indent=2, allow_nan=False))
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
