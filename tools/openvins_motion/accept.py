"""Score paired OpenVINS replays against independent measurements."""

import argparse
import builtins
import csv
import json
import math
import sys
from hashlib import sha256
from pathlib import Path
from types import ModuleType

import analyze

# Each reviewed set includes all local imports used during offline analysis.
LEGACY = {
    "oak_axes.py": "5b429b09713f8fbc179b027b6675aa90bcb404ed33f3eadfb3bd657adda589d9",
    "oak_calibration.py": "1d2d875e13427dbad9846b833c4986507c6491383c522532030f4a49c181ef14",
    "oak_compare.py": "a9c7f25f2006dce1da6ec96f3afb05a85580f392fcefe2d9b19057336e82964d",
}
OAKD = {
    "axes.py": "4d7d3ea5bded0713bbf9bdc9a59ab2780115219542d27a70c464ea362a24a5f7",
    "calibration.py": "ded75a89e584ee589d4c6b3aebbe15838549ea0362cfddd43abd1c92760da2e4",
}
STOPS = ("start", "still", "forward", "left", "right", "home", "rest", "pitch")
TURNS = {"left": "forward", "right": "left", "pitch": "rest"}
POSE = "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized"
FLOW = "device_s,tracks,dx_px,dy_px,distance_px,peak_gyro_rad_s"
INVALID = (
    csv.Error,
    StopIteration,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    OSError,
    ArithmeticError,
    AttributeError,
)


def digest(path):
    h = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(x):
    require(type(x) in (int, float) and math.isfinite(x), "expected finite number")
    return x


def bound(x):
    require(number(x) >= 0, "negative bound")
    return x


def dependency(path):
    require(path, "supply #97 8667486 or #82 a267ee5 sources")
    present = {name for name in OAKD.keys() | LEGACY.keys() if (path / name).exists()}
    require(
        present in (OAKD.keys(), LEGACY.keys()), "missing or mixed calibration sources"
    )
    pins, entry = (OAKD, "axes") if present == OAKD.keys() else (LEGACY, "oak_axes")
    sources = {}
    for filename, expected in pins.items():
        data = (path / filename).read_bytes()
        require(
            sha256(data).hexdigest() == expected,
            f"unexpected calibration source: {filename}",
        )
        sources[Path(filename).stem] = data

    # Keep the supplied directory off sys.path. Import only the verified bytes,
    # ignoring cached modules, bytecode and unrelated files beside the sources.
    modules = {}

    def local_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in sources:
            return modules[name]
        return builtins.__import__(name, globals, locals, fromlist, level)

    for name in [n for n in sources if n != entry] + [entry]:
        module = ModuleType(name)
        module.__builtins__ = dict(vars(builtins), __import__=local_import)
        exec(
            compile(sources[name], str(path / (name + ".py")), "exec"), module.__dict__
        )
        modules[name] = module
    return modules[entry]


def unknown(reason):
    return dict(status="inconclusive", reason=str(reason))


def score(error, uncertainty, limit):
    low = max(0, bound(error) - bound(uncertainty))
    high = error + uncertainty
    result = dict(error=error, uncertainty=uncertainty, range=[low, high], limit=limit)
    if limit is None:
        return dict(result, **unknown("missing limit"))
    bound(limit)
    if high <= limit:
        return dict(result, status="pass", reason="upper bound within limit")
    if low > limit:
        return dict(result, status="fail", reason="lower bound exceeds limit")
    return dict(result, **unknown("uncertainty overlaps limit"))


def verdict(checks):
    states = {c["status"] for c in checks.values()}
    if "fail" in states:
        return "fail"
    return "pass" if states == {"pass"} else "inconclusive"


def recording(path, axes, frames, bias_end):
    np = axes.np
    images = sha256()
    samples = []
    timestamps = []
    with path.open("rb") as stream:
        headers = axes.cameras(stream, {})
        for t, sample, pair in axes.records(stream):
            if sample is None:
                timestamps.append(t)
                images.update(pair)
            else:
                samples.append([t, *sample])
    require(timestamps == list(frames), "binary and motion frame times differ")
    imu = np.array(samples)
    require(
        len(imu) > 0
        and imu[0, 0] <= timestamps[0]
        and imu[-1, 0] >= timestamps[-1]
        and np.max(np.diff(imu[:, 0])) <= 0.01,
        "IMU coverage",
    )
    still = imu[imu[:, 0] <= bias_end]
    axes.check_stationary(still, "gyro bias")
    cameras = {}
    for name, header in zip("BC", headers):
        r = header[4:].reshape(3, 4)[:, :3]
        require(
            np.allclose(r.T @ r, np.eye(3), atol=1e-4) and np.linalg.det(r) > 0,
            "invalid rotation",
        )
        cameras[name] = axes.Rotation.from_matrix(r)
    return cameras, imu, still[:, 1:].mean(axis=0), images.hexdigest()


def survey(row):
    t, x, y, z, yaw, m, deg = map(number, row)
    require(m > 0 and deg > 0, "missing positive survey uncertainty")
    return t, [x, y, z, yaw, m, deg]


def axes_checks(checks, axes, data, poses, trial, times, limits):
    cameras, imu, mean, _ = data
    np = axes.np
    rotation = axes.Rotation
    for name, camera in cameras.items():
        try:
            expected, u = map(number, trial["elevation_deg"][name])
            require(
                -90 < expected < 90 and u > 0, "need surveyed elevation and uncertainty"
            )
            first = rotation.from_quat(next(iter(poses.values()))[3:7])
            for kind, value in zip(
                ("accel", "pose"), axes.elevations(camera, mean[3:], first)
            ):
                checks[f"{name}_{kind}_elevation_deg"] = score(
                    abs(float(value) - expected), u, limits.get("elevation_deg")
                )
        except INVALID as exc:
            checks[name + "_elevation"] = unknown(exc)
        vectors = {}
        for end, start in TURNS.items():
            key = f"{name}_{end}"
            try:
                x, y, z, u = map(number, trial["turns_deg"][name][end])
                v = np.array([x, y, z])
                target = "pitch" if end == "pitch" else "yaw"
                size = float(np.linalg.norm(v))
                require(
                    0 < u < size < 180 - u
                    and abs(size - number(limits[target + "_target_deg"])) <= u,
                    "turn target not established",
                )
                vectors[end] = v / size
                segment = np.array([[times[k], *poses[times[k]]] for k in (start, end)])
                reference = rotation.from_rotvec(v, degrees=True)
                for kind, r in zip(
                    ("gyro", "pose"), axes.turns(camera, segment, imu, mean[:3])
                ):
                    error = math.degrees((reference.inv() * r).magnitude())
                    checks[f"{key}_{kind}_deg"] = dict(
                        score(error, u, limits.get(target + "_deg")),
                        rotvec_deg=r.as_rotvec(degrees=True).tolist(),
                    )
            except INVALID as exc:
                checks[key] = unknown(exc)
        try:
            require(
                vectors["left"] @ vectors["right"] < -0.9
                and abs(vectors["pitch"] @ vectors["left"]) < 0.9,
                "need opposite yaw and independent pitch axes",
            )
        except INVALID as exc:
            checks[name + "_axes"] = unknown(exc)


def replay(root, trial, role, limits, axes, dependency_error):
    checks = {}
    result = dict(checks=checks)
    motion = analyze.read(root / trial["motion"], FLOW)
    poses = analyze.read(root / trial[role]["poses"], POSE)
    require(poses and motion, "empty recording")
    bias_end = number(trial["bias_end_s"])
    times = {}
    refs = {}
    for name in STOPS:
        try:
            row = trial["stops"][name]
            t = number(row[0])
            require(
                t in motion and t > max(times.values(), default=bias_end),
                "ambiguous stop time",
            )
            times[name] = t
            _, refs[name] = survey(row)
        except INVALID as exc:
            checks[name + "_reference"] = unknown(exc)
    if "start" not in refs or any(refs["start"][:4]):
        checks["origin"] = unknown("need measured zero origin")
        return result
    start = times["start"]
    if not (
        next(iter(poses)) <= bias_end < start
        and start in poses
        and poses[start][-1] == 1
    ):
        checks["baseline"] = unknown("need separate initialized baseline")
        return result
    axis = None
    try:
        require(axes, dependency_error)
        data = recording(root / trial[role]["binary"], axes, motion, bias_end)
        result["images_sha256"] = data[-1]
        axis = data[0]["B"].inv().apply([0, 0, 1])
        axes_checks(checks, axes, data, poses, trial, times, limits)
    except INVALID as exc:
        checks["axes"] = unknown(exc)
    if axis is None:
        # Only a separately documented forward direction can support fallback replay.
        axis = trial[role].get("forward_imu")
        if axis is None:
            return result
    stops = {times[k]: v for k, v in refs.items()}
    if len(stops) < 2:
        checks["route"] = unknown("insufficient measured stops")
        return result
    rows = analyze.analyze(poses, motion, stops, axis)
    result["route"] = dict(zip(refs, rows))
    last = max(times.values())
    track = [(t, p) for t, p in poses.items() if start <= t <= last]
    require(len(track) >= 2, "insufficient poses")
    checks["coverage"] = (
        dict(status="pass")
        if all(p[-1] for _, p in track)
        and len(track) == sum(start <= t <= last for t in motion)
        else unknown("missing or uninitialized pose")
    )
    checks["gap_s"] = score(
        max(r["max_frame_interval_s"] for r in rows), 0, limits.get("gap_s")
    )
    checks["jump_m"] = (
        score(
            max(math.dist(a[:3], b[:3]) for (_, a), (_, b) in zip(track, track[1:])),
            0,
            limits.get("jump_m"),
        )
        if checks["coverage"]["status"] == "pass"
        else unknown("incomplete track")
    )
    for key, prev in (("still", "start"), ("rest", "home")):
        try:
            a, b = times[prev], times[key]
            require(
                b - a >= number(limits["still_s"]) > 0
                and trial["stationary"][key] is True,
                "unconfirmed stationary duration",
            )
            require(
                math.dist(refs[key][:3], refs[prev][:3])
                <= refs[key][4] + refs[prev][4],
                "inconsistent stationary survey",
            )
            require(
                b in poses
                and all(t in poses and poses[t][-1] for t in motion if a <= t <= b),
                "incomplete hold",
            )
            drift = max(math.dist(poses[a][:3], p[:3]) for t, p in track if a <= t <= b)
            checks[key + "_m"] = score(drift, refs[key][4], limits.get("still_m"))
        except INVALID as exc:
            checks[key + "_m"] = unknown(exc)
    estimates = {k: r["estimate"] for k, r in zip(refs, rows)}
    for key in ("forward", "home", "left", "right"):
        try:
            p = estimates[key]
            ref = refs[key]
            if key in ("forward", "home"):
                target = number(limits["distance_m"]) if key == "forward" else 0
                require(
                    math.dist(ref[:3], [target, 0, 0]) <= ref[4],
                    "survey does not establish target",
                )
                checks[key + "_m"] = score(p["error_m"], ref[4], limits.get(key + "_m"))
            else:
                prev = TURNS[key]
                angle = ref[3] - refs[prev][3]
                u = ref[5] + refs[prev][5]
                sign = 1 if key == "left" else -1
                require(
                    abs(angle - sign * number(limits["yaw_target_deg"])) <= u,
                    "signed yaw not established",
                )
                delta = p["heading_deg"] - estimates[prev]["heading_deg"] - angle
                checks[key + "_deg"] = score(
                    abs(math.remainder(delta, 360)), u, limits.get("yaw_deg")
                )
        except INVALID as exc:
            checks[key] = unknown(exc)
    for key, prev in (("forward", "still"), *TURNS.items(), ("home", "right")):
        try:
            frames = [v for t, v in motion.items() if times[prev] < t <= times[key]]
            require(any(v[0] >= 10 for v in frames), "no usable flow")
        except INVALID as exc:
            checks[key + "_flow"] = unknown(exc)
    return result


def paired(root, trial, config, axes, reason):
    limits = config["limits"]
    result = {k: trial.get(k) for k in ("device", "mount", "survey_id", "time_bound_s")}
    for role in ("original", "candidate"):
        try:
            result[role] = replay(root, trial, role, limits, axes, reason)
        except INVALID as exc:
            result[role] = dict(checks={"replay": unknown(exc)})
    before, after = result["original"], result["candidate"]
    checks = after["checks"]
    try:
        require(
            trial["independent_survey"] is True and trial["held_out"] is True,
            "diagnostic only",
        )
        require(
            trial["clock_verified"] is True
            and 0 < bound(trial["time_bound_s"]) <= bound(limits["time_s"]),
            "unreliable time",
        )
        require(
            all(
                isinstance(trial[k], str) and trial[k].strip()
                for k in ("device", "mount", "survey_id")
            ),
            "missing provenance",
        )
        require(
            (root / trial["original"]["poses"]).resolve()
            != (root / trial["candidate"]["poses"]).resolve(),
            "need separate replays",
        )
        raw = digest(root / trial["original"]["binary"])
        result["raw_sha256"] = raw
        require(
            raw == trial["raw_sha256"]
            and raw not in config["fit_sha256"]
            and digest(root / trial["candidate"]["binary"]) not in config["fit_sha256"],
            "unverified or reused recording",
        )
        require(before["images_sha256"] == after["images_sha256"], "unpaired frames")
        if any(c["status"] == "inconclusive" for c in before["checks"].values()):
            checks["original_comparison"] = unknown("incomplete original comparison")
        result["delta"] = {
            k: c["error"] - before["checks"][k]["error"]
            for k, c in checks.items()
            if "error" in c and "error" in before["checks"].get(k, {})
        }
    except INVALID as exc:
        checks["pair"] = unknown(exc)
        result["diagnostic_only"] = True
    return result


def report(root, config, path):
    require(config["units"] == ["device_s", "m", "deg", "rad/s", "px"], "invalid units")
    require(
        config["frozen"] is True
        and config["original_id"]
        and config["candidate_id"]
        and config["original_id"] != config["candidate_id"],
        "freeze limits and calibration IDs",
    )
    require(
        config["fit_sha256"]
        and all(
            isinstance(s, str) and len(s) == 64 and set(s) <= set("0123456789abcdef")
            for s in config["fit_sha256"]
        ),
        "missing fit digests",
    )
    trials = config["trials"]
    require(isinstance(trials, list), "expected trial list")
    limits = {k: v for k, v in config["limits"].items() if v is not None}
    config = dict(config, limits=limits)
    for value in limits.values():
        require(number(value) > 0, "limits must be positive")
    axes, reason = None, None
    try:
        axes = dependency(path)
    except INVALID + (ImportError,) as exc:
        reason = str(exc)
    results = [paired(root, t, config, axes, reason) for t in trials]
    checks = {}
    for key in ("raw_sha256", "images_sha256", "survey_id"):
        ids = [
            r.get(key)
            if key == "raw_sha256"
            else r["candidate"].get(key)
            if key == "images_sha256"
            else t.get(key)
            for r, t in zip(results, trials)
        ]
        if len(set(ids)) != len(ids) or None in ids:
            checks[key] = unknown("duplicate or missing trial evidence")
    valid = []
    for i, r in enumerate(results):
        if not r.get("diagnostic_only"):
            valid.append(r["candidate"]["checks"])
        checks[str(i)] = dict(
            status="inconclusive"
            if r.get("diagnostic_only")
            else verdict(r["candidate"]["checks"])
        )
    if len(valid) < 3 or len({(t.get("device"), t.get("mount")) for t in trials}) != 1:
        checks["repeats"] = unknown(
            "need three distinct paired trials on same device and mount"
        )
    if len(valid) < 2:
        return dict(
            status=verdict(checks),
            checks=checks,
            trials=results,
            limits=limits,
            axes_error=reason,
        )
    for key in (
        "forward_m",
        "home_m",
        "still_m",
        "rest_m",
        "left_deg",
        "right_deg",
        *(
            f"{camera}_{turn}_{source}_deg"
            for camera in "BC"
            for turn in TURNS
            for source in ("pose", "gyro")
        ),
    ):
        try:
            values = [v[key] for v in valid]
            spread = max(v["error"] for v in values) - min(v["error"] for v in values)
            worst = max(v["error"] for v in values)
            u = sum(sorted((v["uncertainty"] for v in values), reverse=True)[:2])
            checks[key] = dict(
                score(spread, u, limits.get("spread_" + key.split("_")[-1])),
                worst_error=worst,
            )
        except INVALID as exc:
            checks[key] = unknown(exc)
    return dict(
        status=verdict(checks),
        checks=checks,
        trials=results,
        limits=limits,
        axes_error=reason,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--axes", type=Path)
    args = parser.parse_args()
    try:
        result = report(
            args.manifest.parent, json.loads(args.manifest.read_text()), args.axes
        )
        result["manifest_sha256"] = digest(args.manifest)
        output = json.dumps(result, indent=2, allow_nan=False)
    except INVALID as exc:
        result = unknown(exc)
        output = json.dumps(result)
    print(output)
    return {"pass": 0, "fail": 1, "inconclusive": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
