"""Native Rerun output for the matched Zenoh viewer."""

import json
from collections import deque
from itertools import groupby

import numpy as np
import rerun as rr
import rerun.blueprint as rrb

from viewer import _envelope, _number, TIMEOUT, HEADER_LIMIT, MAX_CELLS

DEPTH_KEY = "homebot/openvins/depth/v1"


def _age(name, now, last):
    if last is None:
        return f"{name}: waiting"
    age = now - last
    return f"{name}: {'STALE' if age >= TIMEOUT else 'fresh'} {age:.2f} s"


def _map(grid):
    # UV (0,0) samples the first row, which is the lowest local Y.
    x0, x1, y0, y1 = grid.extent
    cells = grid.cells
    if grid.bounds and grid.bounds != grid.extent:
        left, right, bottom, top = grid.bounds
        w = cells.shape[1]
        r = (x1 - x0) / w
        i = max(0, round((left - x0) / r) - 2)
        j = max(0, round((bottom - y0) / r) - 2)
        cells = cells[j : round((top - y0) / r) + 2, i : round((right - x0) / r) + 2]
        x0, y0 = x0 + i * r, y0 + j * r
        x1, y1 = x0 + cells.shape[1] * r, y0 + cells.shape[0] * r
    colors = np.array([[145, 163, 189], [250, 248, 239], [123, 42, 70]], dtype=np.uint8)
    rgb = colors[cells]
    mesh = rr.Mesh3D(
        vertex_positions=[[x0, y0, 0], [x1, y0, 0], [x1, y1, 0], [x0, y1, 0]],
        triangle_indices=[[0, 1, 2], [0, 2, 3]],
        vertex_texcoords=[[0, 0], [1, 0], [1, 1], [0, 1]],
        albedo_texture=rgb,
    )

    return mesh, rgb[::-1].copy(), (x0, y1, (x1 - x0) / cells.shape[1])


def _cloud(pixels, intrinsics):
    # Coordinates in the rectified camera, independent of the IMU mount.
    fx, fy, cx, cy = map(float, intrinsics)
    step = max(1, (max(pixels.shape) + 255) // 256)
    z = pixels[::step, ::step]
    row, col = np.nonzero(np.isfinite(z) & (z > 0))
    z = z[row, col]
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        xyz = np.column_stack(
            ((col * step - cx) * z / fx, (row * step - cy) * z / fy, z)
        ).astype(np.float32)
    return xyz[np.isfinite(xyz).all(axis=1)]


class NativeView:
    def __init__(self, frame, depth, path, trail=False, calibrated=False):
        self.calibrated = calibrated
        self.show_trail = trail
        self.frame = frame
        self.show_depth = depth
        self.pending = deque(maxlen=2)
        self.depth = None
        self.grid = None
        self.previous = None
        self.resets = 0
        side = [rrb.TextDocumentView(origin="/status", name="Live status")]
        if depth:
            side.append(
                rrb.Spatial2DView(
                    origin="/depth", name="Camera depth · 0–5 m", titlebar=True
                )
            )
            side.append(rrb.Spatial3DView(origin="/camera", name="Camera points (m)"))
        layout = rrb.Blueprint(
            rrb.Horizontal(
                rrb.Vertical(
                    rrb.Spatial3DView(
                        origin="/local",
                        name="OpenVINS pose (m)",
                        contents=["+ /local/**", "- /local/grid"],
                        eye_controls=rrb.EyeControls3D(
                            position=[2, -3, 2],
                            look_target=[0, 0, 0],
                            eye_up=[0, 0, 1],
                        ),
                    ),
                    rrb.Spatial2DView(origin="/map", name="Top down · +X right, +Y up"),
                ),
                rrb.Vertical(*side, row_shares=[3, 5, 3] if depth else None),
                column_shares=[3, 2] if depth else [3, 1],
            )
        )
        rr.init("homebot_live_map", strict=True)
        if path:
            rr.save(path, default_blueprint=layout)
        else:
            rr.spawn(default_blueprint=layout)
        rr.log("local", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
        rr.log(
            "local/axes",
            rr.Arrows3D(
                vectors=0.5 * np.eye(3),
                colors=[[158, 92, 92], [92, 158, 92], [92, 110, 158]],
                labels=["Local X", "Local Y", "Local Z"],
                radii=0.005,
            ),
            static=True,
        )
        if depth:
            rr.log("camera", rr.ViewCoordinates.RDF, static=True)

    def close(self):
        rr.disconnect()

    def receive_depth(self, now, data):
        try:
            split = data.index(b"\n", 0, HEADER_LIMIT + 1)
            m = json.loads(data[:split].decode())
            w, h = m["width"], m["height"]
            k = m["intrinsics"]
            transform = m["imu_to_camera"]
            if not (
                _envelope(m)
                and type(w) is type(h) is int
                and w > 0
                and h > 0
                and w * h <= MAX_CELLS
                and len(data) == split + 1 + 4 * w * h
                and isinstance(k, list)
                and len(k) == 4
                and all(map(_number, k))
                and min(k[:2]) > 0
                and max(map(abs, k)) <= 1e9
                and isinstance(transform, list)
                and len(transform) == 3
                and all(
                    isinstance(row, list) and len(row) == 4 and all(map(_number, row))
                    for row in transform
                )
            ):
                return
            pixels = np.frombuffer(data, dtype="<f4", offset=split + 1).reshape(h, w)
            self.pending.append((now, m, pixels))
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            return

    def update(self, sub, now):
        trail = sub.trail
        if self.resets != trail.restarts:
            rr.log("local", rr.Clear.recursive())
            rr.log("map", rr.Clear.recursive())
            rr.log("depth", rr.Clear.recursive())
            rr.log("camera/points", rr.Clear.flat())
            self.resets = trail.restarts
            self.grid = self.previous = self.depth = None
        if sub.grid is not self.grid:
            self.grid = sub.grid
            if self.grid:
                mesh, image, self.viewport = _map(self.grid)
                rr.log("local/grid", mesh)
                rr.log("map/cells", rr.Image(image))
        for _ in range(len(self.pending)):
            item = self.pending.popleft()
            _, m, pixels = item
            if not sub.accepts_run(m["stream_id"], m.get("generation")):
                continue
            if m["stream_id"] != sub.stream or m["device_s"] > trail.current.t:
                self.pending.append(item)
            elif m["device_s"] in sub.exposures and (
                self.depth is None
                or (
                    m["seq"] > self.depth[1]["seq"]
                    and m["device_s"] > self.depth[1]["device_s"]
                )
            ):
                self.depth = item
                rr.log(
                    "depth",
                    rr.DepthImage(
                        pixels,
                        meter=1,
                        depth_range=[0, 5],
                        magnification_filter=rr.components.MagnificationFilter.Nearest,
                    ),
                )
                points = _cloud(pixels, m["intrinsics"])
                rr.log(
                    "camera/points",
                    rr.Points3D(points, colors=[[76, 184, 213]])
                    if len(points)
                    else rr.Clear.flat(),
                )
        lines = [
            f"{self.frame} · {sub.source} · resets {self.resets}",
            _age("Pose", now, trail.last),
            _age("Grid", now, self.grid.received if self.grid else None),
        ]
        if self.show_depth:
            lines.append(_age("Depth", now, self.depth[0] if self.depth else None))
            if self.depth:
                height, width = self.depth[2].shape
                lines.append(f"Depth input: {width} × {height} pixels")
        if trail.last is None:
            lines.append("IMU and visual status unknown until first pose")
        else:
            p = trail.current
            heading = "undefined" if p.heading is None else f"{p.heading:.1f}°"
            lines.extend(
                [
                    "IMU initialized · first full visual update "
                    + ("complete" if p.initialized else "pending"),
                    "Last pose used zero-velocity update: "
                    + {True: "yes", False: "no", None: "unknown"}[
                        sub.zero_velocity_update
                    ],
                    "Tracking quality unknown",
                    f"XYZ (m): {p.x:.3f}, {p.y:.3f}, {p.z:.3f}",
                    f"Robot +X heading: {heading}"
                    if self.calibrated
                    else f"+X heading: {heading}",
                    "Axes: X red, Y green, Z blue"
                    if p.chassis_forward is None
                    else "IMU origin · CAM_B +Z forward"
                    if self.calibrated
                    else "Measured +X only",
                    f"Device: {p.t:.3f} s",
                ]
            )
            if self.grid:
                x0, y1, res = self.viewport
                point = [(p.x - x0) / res, (y1 - p.y) / res]
                stale = now - self.grid.received >= TIMEOUT
                color = [240, 103, 32] if stale else [0, 139, 139]
                label = f"{self.frame} · {'STALE grid' if stale else 'fresh grid'} · {res:g} m/cell"
                if self.calibrated:
                    lines.append(f"Grid scale: {res:g} m/cell")
                rr.log(
                    "map/current",
                    rr.Points2D(
                        [point],
                        colors=[color],
                        radii=rr.Radius.ui_points(5),
                        labels=[label],
                        show_labels=not self.calibrated,
                    ),
                )
                if p.heading is None:
                    rr.log("map/forward", rr.Clear.flat())
                else:
                    forward = np.asarray(p.axes[0][:2]) * [1, -1]
                    rr.log(
                        "map/forward",
                        rr.Arrows2D(
                            origins=[point],
                            vectors=[forward * (0.35 / res / np.linalg.norm(forward))],
                            colors=[color],
                        ),
                    )
            if p is not self.previous:
                self.previous = p
                self._pose(trail)
        lines.extend(
            [
                "",
                "Blue-gray: unknown",
                "Ivory: free",
                "Burgundy: occupied",
                "Grid plane: local Z = 0 m",
            ]
        )
        self.status = "\n".join(lines)
        rr.log("status", rr.TextDocument(self.status))

    def _pose(self, trail):
        p = trail.current
        pos = [p.x, p.y, p.z]
        color = [13, 164, 157] if p.initialized else [245, 155, 45]
        rr.log(
            "local/position",
            rr.Points3D(
                [pos],
                colors=[color],
                radii=0.045,
                labels=None if self.calibrated else [self.frame],
            ),
        )
        axes = p.axes
        rr.log(
            "local/heading",
            rr.Arrows3D(
                origins=[pos] * len(axes),
                vectors=0.35 * np.asarray(axes),
                colors=[[232, 55, 46], [36, 178, 72], [52, 110, 244]][: len(axes)],
                labels=None if self.calibrated else ["+X", "+Y", "+Z"][: len(axes)],
                radii=0.012,
            ),
        )
        if not self.show_trail:
            return
        strips = []
        for state, points in groupby(
            trail.points, key=lambda v: None if v is None else v.initialized
        ):
            if state is not None:
                strip = [[v.x, v.y, v.z] for v in points]
                if len(strip) > 1:
                    strips.append(strip)
        rr.log(
            "local/path",
            rr.LineStrips3D(strips, colors=[[13, 164, 157]], radii=0.014)
            if strips
            else rr.Clear.flat(),
        )
