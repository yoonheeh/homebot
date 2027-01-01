# Watch a local map while driving manually

Use a checkout containing the live depth (#99), grid (#100), viewer (#101)
and launcher (#102) changes. Run commands from the checkout root.
The launcher never starts manual control, opens the motor port or arms the robot.

## Desktop replay

Replay starts a private Zenoh router on a temporary loopback port.
All three processes connect only to that router with discovery disabled. Rerun shows the map, current position, heading and metric depth by default.
Append `--trail` to replay or desktop mode to draw the path behind the current position.

```sh
uv run --no-project --with eclipse-zenoh==1.10.2 --with numpy --with rerun-sdk==0.47.0 python scripts/manual_mapping.py
```

The launcher starts the real mapper and viewer, then publishes synthetic
IMU poses and depth images at 10 Hz. It simulates a camera moving along a
wall at Y = 2 m. Watch the observed area grow, the position move toward +X
and the IMU +X heading turn by about 23 degrees. After ten seconds the
publisher pauses for two seconds. Expect stale data, then a fresh pose and
map from the origin. After the second pause the launcher stops publishing and mapping.
Press Ctrl+C in the launcher terminal to stop early. Close the Rerun
window separately. Replay skips the OAK and estimator.

To record without a GUI, append `--save-rrd demo.rrd` to the replay or
desktop command. Choose a new path for each run. Open the recording with
`uv run --no-project --with rerun-sdk==0.47.0 rerun demo.rrd`.

For a 2D map with the path always visible and no depth panel, replace `--with rerun-sdk==0.47.0`
with `--with matplotlib` and append `--matplotlib` to the launcher command.

Run `python3 -B scripts/test_manual_mapping.py` for hardware-free checks of the
commands, replay messages and child shutdown.

## Check the complete replay without a display

From the combined checkout, run the following command with the packages
already cached by uv. Omit `--offline` on a connected machine for initial setup.

```sh
uv run --offline --no-project --python 3.12 --with eclipse-zenoh==1.10.2 --with numpy --with rerun-sdk==0.47.0 --with datafusion==54.1.0 --with psutil python scripts/check_mapping_replay.py
```

The check launches `manual_mapping.py replay --trail --inject-delayed --save-rrd`
with a temporary recording path. It uses only synthetic data and loopback sockets.
Pose and depth share a run number (`generation`) of 1, then 2. During run 2,
the check sends late pose, depth and grid messages from run 1 and from an
unseen ID with the same older number. The viewer must reset exactly once,
keep moving forward and keep growing the second map. Normal replay omits
the delayed messages.
After about 25 seconds it reads the recording through a temporary local
Rerun server. Both runs must show movement, a turn, a growing path and a
growing 2D map. Pose, depth and grid must go stale. The second run must
start near the origin with a small map and short path. The check fails if
the launcher takes over 90 seconds or leaves children running. It deletes
the recording on exit. Use the [viewer checks](../apps/pose_viewer/README.md)
to test the renderer separately.

## Supervised live run

Update the Firefly producer, desktop mapper and viewer together. Build
`live` from the same revision as `third_party/open_vins/pose_stream.py`
so the publisher reads the matching estimator output. Keep `oak_live.py`,
`metric_depth.py` and the shared OAK capture modules from that checkout.
On desktop use the corresponding `mapping/live.py`, `apps/pose_viewer/`
and `infrastructure/zenoh/openvins_run.py`.

Use one Firefly publisher and keep its state directory across restarts.
The producer increments `$XDG_STATE_HOME/homebot/openvins-generation`
(default `~/.local/state/homebot/openvins-generation`) for each run.
Pose and depth share the number and the mapper copies it into each grid.
Before accepting the first run or switching runs, the desktop mapper and
viewer each ask the publisher on `homebot/openvins/current/v1` for its
current generation and stream ID. The launcher passes `--confirm-run` to
both programs in desktop mode. This prevents a delayed message from an
old run from starting a map when the desktop has just connected.

If the desktop shows no poses or grid, check that a single updated Firefly
publisher is running and that Zenoh queries and replies can travel between
the two hosts. Synthetic replay uses its own isolated router and skips the
live check. Legacy replay fixtures without a generation still work on their own.

1. Obtain explicit approval and exclusive use of the Firefly and OAK before
   deployment. Follow [OpenVINS setup](../third_party/open_vins/README.md#live-stereo-and-imu-on-firefly)
   and put the arm64 `live` executable beside `third_party/open_vins/oak_live.py`
   in the board checkout. Stop any other OAK streamer. Ensure the two hosts
   can discover each other on a trusted network.
2. Measure the floor Z in the local estimator frame in metres. For example,
   if the IMU starts at Z = 0 and sits 0.4 m above level ground, use -0.4.
   On the desktop, substitute the measured value.

   ```sh
   uv run --no-project --with eclipse-zenoh==1.10.2 --with numpy --with rerun-sdk==0.47.0 python scripts/manual_mapping.py desktop --floor-m -0.4
   ```

   By default the arrow shows IMU +X. To show the direction the left camera
   faces (CAM_B optical +Z), append `--calibration ./rotation.json` to the
   desktop command. Supply a local copy of the same OAK profile used on
   Firefly. The viewer needs both `T_cam_imu` matrices. A bias-only profile
   works for capture but cannot supply this heading. The position stays at
   the IMU origin. Use this arrow as robot forward only if CAM_B faces forward.

3. On Firefly start one camera owner. The command prints the unique temporary
   CSV path. Keep the camera still facing a textured scene until poses arrive.

   ```sh
   uv run --no-project --with eclipse-zenoh==1.10.2 --with depthai==3.13.0 --with opencv-python-headless --with numpy python scripts/manual_mapping.py firefly --seconds 60
   ```

   To use a calibration file for the connected OAK, append
   `--calibration ./rotation.json` to the Firefly command.
   Replace the example with the actual file on the board. Relative paths
   start in the directory where you run the launcher. This option requires
   an `oak_live.py` that accepts `--calibration`. Omit it to keep the
   capture program’s default calibration. Firefly applies the profile to
   sensor measurements. The desktop option only changes the displayed
   heading. Each machine reads its own file. Replay rejects this option.

4. Only with separate motion approval, use an independent terminal for
   `bazel-bin/apps/manual_control/control --mode real` on the board after
   building and deploying [control](../apps/manual_control/BUILD.bazel).
   The operator must type `!` then Enter at the prompt. Use WASD only under
   supervision. Press X to quit and disarm. Stopping mapping does **not**
   stop the robot. Stop driving before checking stale data or restarting.
5. Let the capture duration expire. Check that the desktop reports stale data.
   Repeat capture and confirm the previous pose and map clear. Press Ctrl+C
   in the desktop terminal to stop mapping. Close Rerun separately.

Physical checks still required include camera timing and calibration, network
loss and latency, agreement with measured motion and obstacles, and independent
manual stop. Initialization alone cannot confirm tracking. Each run has a new local frame.
