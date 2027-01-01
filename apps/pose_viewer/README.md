# Watch the OpenVINS IMU trajectory

Run from this directory on a desktop with Python 3.12 and a graphical Matplotlib backend.

```sh
uv run --no-project --python 3.12 --with matplotlib viewer.py --csv demo.csv
uv run --no-project --python 3.12 --with matplotlib --with eclipse-zenoh viewer.py --zenoh
python3 -m unittest
```

Replace demo.csv with the pose CSV from [live.cpp](../../third_party/open_vins/live.cpp). Replay follows device time. The demo moves one metre along X, turns 90° and moves one metre along Y. During a 2.2 second gap the marker stays still and turns orange. The next point appears without a connecting line. When device time goes backwards the old path clears. Close the plot to exit.

Zenoh listens on `homebot/openvins/pose/v1` using discovery. To specify a peer, append `--connect tcp/localhost:7447` with the appropriate address. Use one #88 publisher per key. Start it again to see the reset count increase. A new stream ID clears the path. The viewer ignores retired streams and non-increasing timestamps or sequence numbers within a stream. Missing sequence numbers break the line.

For a [numbered publisher run](../../third_party/open_vins/POSES.md#order-publisher-restarts), a new stream needs a higher generation. The viewer ignores delayed older runs and unnumbered traffic once it has accepted a numbered run. Upgrade the mapper as well so grids carry the same generation as the pose and depth.

When watching live sensors, append `--confirm-run` to the Zenoh command to check the first pose of each new run against the publisher. This protects a newly opened viewer even when the first packet comes from an earlier run. Run in a checkout containing `infrastructure/zenoh/openvins_run.py`. The viewer waits for a single matching reply and retries on subsequent poses. Already accepted runs use the usual freshness checks. Omit this option for CSV replay and legacy senders.

Both axes use the same scale. The arrow shows the IMU +X axis projected onto local XY, counterclockwise from local +X. A vertical axis has no heading. Locating the chassis requires measured mounting geometry. The plot keeps up to 3,000 entries including gaps. Gray points precede visual initialization. Teal means OpenVINS has reported a full visual update at least once. Current tracking quality remains unknown.

After 0.5 seconds without an accepted pose the last estimate stays visible as stale. Live age measures time since local receipt and cannot detect transport delay. Replay age uses scheduled sample times. A gap of at least 0.5 seconds in arrival or device time breaks the line. A return to uninitialized state clears the path.

## Watch the local map grow

From the checkout root, run this alongside the pose and grid publishers.

```sh
uv run --no-project --python 3.12 --with matplotlib --with eclipse-zenoh==1.10.2 python apps/pose_viewer/viewer.py --zenoh --map
```

Append `--connect tcp/127.0.0.1:7447` for a specific listener. In map mode this uses a Zenoh client with multicast disabled. Without an endpoint the viewer uses discovery.

The IMU marker and trail use local metres. For chassis coordinates, measure the chassis origin and orientation relative to the IMU first. Append `--mount X Y Z FX FY FZ` with the origin in metres and the unit direction of chassis +X, both expressed in IMU axes. The viewer rotates both using the full IMU orientation before projecting onto XY. It never assumes a mount.

The viewer pairs each `homebot/openvins/grid/v1` snapshot with an exact pose stream ID and device time. It keeps the latest matched grid while poses advance. Grid and pose ages measure local receipt separately and turn stale after 0.5 s. A new pose stream or loss of initialization clears the old map. A grid arriving first waits for its pose. The viewer remembers 512 pose times, three pending grids and 1,024 retired streams. Older unmatched data may be lost. After 1,024 restarts, reopen the viewer to switch streams. Map mode accepts unsigned 64-bit sequence numbers and pose messages up to 16 KiB. Grid headers are limited to 4 KiB and bodies to 4096² cells. To keep plot calculations finite, coordinates must be within ±10⁹ m and cells at least 10⁻⁹ m wide.

Each snapshot starts with a UTF-8 JSON header and a newline, then one byte per cell (0 unknown, 1 free, 2 occupied). The first row starts at the lower-left outer corner `origin_xy_m`. Columns increase X and rows increase Y by `resolution_m`.

### Use the camera to measure forward

When the robot’s forward axis matches the CAM_B optical axis, append `--calibration PATH` to either Zenoh map viewer. Use the [OAK calibration JSON](../../infrastructure/tools/calibration/oakd/README.md) with two 3×4 `T_cam_imu` matrices in CAM_B, CAM_C order. The third rotation row of CAM_B gives optical +Z in IMU coordinates. The viewer rotates this direction into local coordinates before projecting onto XY.

The position and optional trail still refer to the IMU origin. The arrow shows robot +X. Rerun places the labels in the status panel so they stay clear of the arrow. To display a measured chassis origin instead, use `--mount` alone. The two options are mutually exclusive.

### Reproduce the turn and expansion without hardware

Run from the checkout root with Python 3.12, Matplotlib and eclipse-zenoh 1.10.2. For an isolated shell use `uv run --no-project --isolated --python 3.12 --with matplotlib --with eclipse-zenoh==1.10.2 /bin/zsh -f`.

```sh
MPLBACKEND=Agg python apps/pose_viewer/test_map.py /tmp/homebot-map
MPLBACKEND=Agg python apps/pose_viewer/replay_check.py
python -m unittest discover -s apps/pose_viewer
```

Open map-0.png through map-3.png in /tmp/homebot-map in order. The IMU moves right, turns along local +Y and moves up. The grid expands left and down as well as right and up. The occupied cell at (−0.75, 0.75) stays fixed. The second command checks the live viewer with a private TCP publisher on loopback.

![Final frame of the synthetic replay](map.png)

For grids wider or taller than 5 m the plot fits known cells and the trail with a margin. If every cell is unknown it fits the trail alone. Blue-gray marks unknown cells and white marks space outside the snapshot.

## Open the native Rerun viewer

From the checkout root on a desktop, start the publishers and run

```sh
uv run --no-project --python 3.12 --with rerun-sdk==0.47.0 --with eclipse-zenoh==1.10.2 python apps/pose_viewer/viewer.py --zenoh --map --rerun --depth
```

Omit `--depth` to skip the camera panels. Use the same `--connect` and measured `--mount` options as above. Press Ctrl-C in the terminal to stop the subscriber.

The 3D pose view starts above and to one side of the local origin. The muted 50 cm arrows mark the fixed local axes. The occupancy grid stays in the top-down panel so it cannot hide the pose above or below local Z = 0. Recordings still include the mesh at `/local/grid`.

Drag to orbit and scroll to zoom. Double-click empty space in the 3D view to reframe the scene. Use Reset blueprint to restore the supplied layout and starting angle if Rerun remembers an older view.

By default it shows only the latest estimated pose, without smoothing. The IMU marker has 35 cm axes (+X red, +Y green, +Z blue) rotated by the full OpenVINS quaternion. With `--mount`, the measured origin and forward direction determine only the chassis +X axis. Add `--trail` to include the XYZ trajectory in metres.

The separate top-down panel shows local +X to the right and +Y up. It labels the current position with the grid freshness and cell size. A stale grid turns the marker orange. The arrow shows the horizontal projection of +X and disappears when it is vertical. The plane does not measure floor height. For large grids the texture includes two cells of padding around known cells where available. The status panel reports initialization, heading, reset count and independent receipt ages.

The first pose confirms IMU initialization. The first full visual update can stay pending while the estimator applies zero-velocity updates. Completion only means the visual update routine has run. It cannot establish whether a feature corrected the estimate. The panel reports the last pose's zero-velocity decision separately. The decision is unknown during CSV replay, and a “no” does not prove motion.

With `--depth`, the viewer matches `homebot/openvins/depth/v1` to the pose stream and exposure time. The image uses a fixed 0–5 m color range so distant outliers do not hide nearby detail. Recorded depths and camera points retain their measured values. Use the maximize control in the Camera depth title bar to inspect the image. The status panel shows the incoming pixel dimensions. Enlarging uses the nearest pixel, so edges can look blocky. A smaller panel can hide detail when multiple depth pixels share a screen pixel. The separate cloud uses the camera intrinsics to project positive, finite samples into camera coordinates (+X right, +Y down, +Z forward). It samples at most 256 rows and columns. Points are not accumulated in the local map.

Append `--save-rrd /tmp/live.rrd` to record without opening a GUI. To test without publishers or a display, run

```sh
uv run --no-project --python 3.12 --with rerun-sdk==0.47.0 python apps/pose_viewer/rerun_check.py /tmp/homebot-viewer.rrd
rerun rrd verify /tmp/homebot-viewer.rrd
```
