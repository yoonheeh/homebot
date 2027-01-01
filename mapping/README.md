# Map a short stereo recording

Run from the repository root. The example moves the IMU one meter toward a
wall at local y = 2.125 m. Both exposures should put the wall in row y = 8.
The closer view fills gaps in the center. Compare with [wall.txt](wall.txt).

```sh
uv run --no-project --with numpy python -m mapping.example /tmp/wall.npz
uv run --no-project --with numpy python -m mapping.grid /tmp/wall.npz mapping/poses.csv /tmp/wall.txt --floor-m 0 --resolution 0.25
diff mapping/wall.txt /tmp/wall.txt
uv run --no-project --with numpy python -m unittest mapping.test_grid
```

The command prints the top left (x, y) cell and meters per cell. Columns
increase with local X and rows run down toward negative Y. Divide coordinates
by resolution and round down to get cell indices. The example starts at
(-9, 9). A hit is `#`, an observed free cell is `.` and unknown is `?`.
The output includes one unknown cell of padding around the observations.

## Supply recordings

Use one run per invocation. Pass the [OpenVINS CSV](../third_party/open_vins/live.cpp)
unchanged, with the header shown in [poses.csv](poses.csv). Save these arrays
with numpy.savez as in [example.py](example.py).

| Key | Shape | Meaning |
| --- | --- | --- |
| device_s | N | Float64 left exposure seconds on the device clock, as in #88 |
| depth_m | N × H × W | Floating point optical Z in meters for rectified pixels |
| intrinsics | 4 | fx, fy, cx, cy in pixels for this crop and resolution |
| imu_to_camera | 3 × 4 | Rotation and translation in meters from IMU to rectified depth camera |

The existing [streamer](../mechanism/perception/stream/depth_streamer.h)
sends disparity. Preserve those bytes for #43 viewers. A recorder in the
same camera pipeline must separately save aligned metric depth and the
original exposure times. Convert millimeters to meters and mask invalid
codes with NaN before replay. No second camera process is needed.
Use the calibration for the depth reference camera. Convert EEPROM centimeters
to meters as in [oak_live.py](../third_party/open_vins/oak_live.py), then
apply the rectification rotation to both rotation and translation. Confirm
the alignment, mounting and time offset before using physical data.

For pixel (u,v), camera coordinates are ((u-cx)Z/fx, (v-cy)Z/fy, Z)
with right, down and forward axes. For IMU-to-camera [R,t], compute
Rᵀ(camera − t). Rotate this point into the local world with the transpose
of the global-to-IMU JPL xyzw rotation and add the CSV IMU position.
The ray starts at the camera center obtained by transforming (0,0,0).
Supply the flat floor's local Z in meters, with positive Z up.

## Limits

Only exact device time matches with initialized=1 contribute. The count
includes matches even if all pixels are rejected. Initialization cannot
establish continued tracking. Stationary runs without full visual updates
can yield no usable hits, in which case the command fails before writing.
Physical tracking in motion and map accuracy remain unverified.

This example accepts finite Z in (0, 5] m and requires both camera and hit
to lie 5 cm to 1 m above the floor. Floor and ceiling returns leave cells
unknown. Bresenham rays mark intermediate cells free. Hits always win,
so moving obstacles leave marks. A clear ray at one height cannot establish
chassis clearance. Use for offline inspection only. Keep recordings short
and local because depth and the rectangular text map must fit in memory.

## Confirm the publisher before starting a live grid

With the matching publisher and `infrastructure/zenoh/openvins_run.py` installed, run the following from the checkout root. Replace 0 with the measured floor height in the OpenVINS local frame.

```sh
uv run --no-project --with numpy --with eclipse-zenoh==1.10.2 python -m mapping.live --floor-m 0 --confirm-run
```

Add `--connect tcp/127.0.0.1:7447` to use an explicit Zenoh endpoint.
Pose and depth must carry the same stream ID, exposure time and positive
publisher generation. The publisher increments a persistent counter for
each run. The grid echoes that generation and the depth sequence number.

Before the first usable pair or a switch to a newer run, the mapper
asks the current publisher to confirm the stream ID and generation.
A missing or conflicting reply leaves the existing map intact and produces
no grid for that pair. Later pairs can retry. Updates for the accepted run
do not query again. Confirmation does not establish tracking quality.

Omit `--confirm-run` for offline fixtures without a publisher. In this
mode, a cold mapper can accept a delayed pair before the current run.
Legacy pairs without a generation cannot establish restart order.
