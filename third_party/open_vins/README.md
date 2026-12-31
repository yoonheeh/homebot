# OpenVINS in Homebot

Add `"@open_vins//:ov_msckf"` to a C++ target's `deps`. Include
`<opencv2/geometry.hpp>` before the OpenVINS headers, as in
[smoke_test.cpp](smoke_test.cpp). OpenCV 5 declares the camera undistortion
functions there. Its umbrella header omits them.

From the Homebot root with Bazel 9.4.0, run the host check and build for Firefly.

```sh
bazel run //third_party/open_vins:smoke_test
bazel build --config=arm64 -c opt //third_party/open_vins:smoke_test
```

Copy `bazel-bin/third_party/open_vins/smoke_test` to a temporary directory
on Firefly and run `./smoke_test` there. Both runs should print
`OpenVINS smoke test passed` and exit zero. The test constructs an estimator
with one synthetic camera, checks the IMU state exists and reads back the
camera calibration. It needs no sensors and does not measure odometry accuracy.

## Build choices

[open_vins.BUILD.bazel](open_vins.BUILD.bazel) builds the upstream C++ sources
directly. ROS and ArUco are disabled. Keep `use_aruco` false in the options.
Homebot pins OpenCV 5.0.0, Eigen 5.0.1, Boost 1.89 and Ceres 2.2 in
[MODULE.bazel](../../MODULE.bazel).

- `ceres-solver.patch` loads the C++ rules from rules_cc for Bazel 9.
- `opencv.patch` adds a target with the headers included by opencv.hpp
  and no desktop GUI or video capture backends. Existing OpenCV targets
  keep their original dependencies.

## Update the revision

1. Set `OPEN_VINS_COMMIT` in `MODULE.bazel` to the full upstream commit.
   Download the archive and replace the corresponding `sha256` using
   `curl -fsSL "https://codeload.github.com/rpng/open_vins/tar.gz/$OPEN_VINS_COMMIT" | shasum -a 256`
   with the same revision set in your shell.
2. Compare the source lists in upstream `ov_msckf/cmake/ROS1.cmake` with the
   Bazel targets. Check for new executable entry points and ROS files.
3. Repeat both builds and the Firefly run. Check existing ARM64 targets with
   `bazel build --config=arm64 //...` and commit the updated lockfile.

## Run the simulation locally

From the Homebot root, give Bazel an absolute output directory. The binary runs
from Bazel's runfiles directory and loads the pinned OpenVINS data there.

```sh
USE_BAZEL_VERSION=9.4.0 bazel run -c opt //third_party/open_vins:simulation -- /private/tmp/ov53-results
```

The binary takes four arguments when invoked directly. Pass the path to
`config/rpng_sim/estimator_config.yaml` (keep the two Kalibr YAML files next to
it), the paths to `tum_corridor1_512_16_okvis.txt` and `udel_arl_short.txt`,
and the output directory. Each run replaces the CSV named after its trajectory.

Both runs use the upstream configuration with all three seeds set to zero,
400 Hz IMU data and 10 Hz stereo observations. The binary overrides the ROS
trajectory path and disables threading as in upstream `run_simulation.cpp`.
It initializes from ground truth and supplies simulated feature observations
directly. This skips sensor startup, image tracking and Zenoh.

The estimator receives each camera frame when the next frame arrives, so the
last frame stays buffered. For each processed frame the CSV records the camera
timestamp plus the simulator's true camera-to-IMU offset, both positions in
meters, and three errors. Position and velocity errors are Euclidean distances.
Orientation error is the shortest angle between the two orientations. The
terminal reports the root mean square of each error across all processed frames.

### Check for accuracy regressions

Routine pre-push and CI checks skip this slow simulation. Run it explicitly
when changing OpenVINS or its simulation inputs.

Run the optimized test with Python 3.9 or newer on the host. It writes fresh
CSVs in Bazel's test directory and needs no Rerun installation.

```sh
USE_BAZEL_VERSION=9.4.0 bazel test -c opt --test_output=errors //third_party/open_vins:simulation_test
```

The test compares each RMSE with the first optimized Apple Silicon run.
The limits allow a provisional 25% increase for differences between builds.
Use these limits for the Mac build. The Firefly measurements below show why
they do not transfer directly to another C++ standard library.

| Trajectory | Samples | Position (m) | Orientation (degrees) | Velocity (m/s) |
| --- | ---: | ---: | ---: | ---: |
| TUM corridor | 2,921 | 0.03856032 | 0.07262841 | 0.00685493 |
| UDEL ARL | 8,798 | 0.07172595 | 0.62384002 | 0.01653262 |

The table gives measured values before applying the margin. The test also
checks the exact sample counts, 100 ms spacing within one microsecond,
finite values and agreement between the recorded positions and their reported
distance. It exercises the failure cases with deliberately incorrect samples.
If a dependency update changes the results, inspect the CSVs and configuration
before changing the baselines in `simulation_test.py`.

### Inspect the results on the Mac

With Rerun installed via `uv tool install rerun-sdk==0.47.0`, use its own Python
environment to save one recording per CSV. This step runs after the simulation
and is optional.

```sh
~/.local/share/uv/tools/rerun-sdk/bin/python third_party/open_vins/plot_simulation.py /private/tmp/ov53-results/*.csv
rerun /private/tmp/ov53-results/tum_corridor1_512_16_okvis.rrd
rerun /private/tmp/ov53-results/udel_arl_short.rrd
```

Green shows ground truth and orange shows the estimate. Scrub the elapsed time
to compare the points on both paths with the position and orientation errors.

## Firefly ITX-3588J measurements (#53)

Build with `bazel build --config=arm64 -c opt //third_party/open_vins:simulation`.
With an exclusive board reservation, copy the binary and the five runfiles
listed in `SIMULATION_DATA` to one temporary directory on Firefly. From there run

```sh
./simulation ./estimator_config.yaml ./tum_corridor1_512_16_okvis.txt ./udel_arl_short.txt ./results
```

One run took 433.752 s elapsed, 431.007 s user CPU and 0.680 s system CPU.
Peak resident memory was 50,004 KiB (48.8 MiB). Python measured elapsed time
with `time.monotonic()` around the process and CPU and memory with
`resource.getrusage(resource.RUSAGE_CHILDREN)`. This includes simulation and
CSV output. It excludes image tracking, live sensors and Rerun.

| Trajectory | Samples | Position RMSE (m) | Orientation RMSE (degrees) | Velocity RMSE (m/s) |
| --- | ---: | ---: | ---: | ---: |
| TUM corridor | 2,921 | 0.056500 | 0.180704 | 0.008138 |
| UDEL ARL | 8,798 | 0.048655 | 0.467970 | 0.012877 |

UDEL met all Mac limits. TUM exceeded the position and orientation limits.
All timestamps matched and ground-truth positions agreed within 1e-14 m.
The first TUM gyroscope x reading differed (0.163789 rad/s on Mac, 0.166572
on Firefly). With seed zero, the first two standard normal draws from
`std::mt19937` and `std::normal_distribution<double>` were 0.302805 and
1.122795 on Mac and reversed on Firefly. To isolate estimator differences,
replay the same recorded IMU and camera observations on both builds.

## Replay EuRoC MH_01_easy on the Mac

Use the easy Machine Hall recording for the first real-image check. It gives
OpenVINS a relatively gentle sequence for initialization and tracking. Results
apply to this recording only. The runner uses no ROS, board or reference poses.

Download the raw ZIP from the [EuRoC dataset](https://projects.asl.ethz.ch/datasets/euroc-mav/).
The [Machine Hall mirror](https://huggingface.co/datasets/GlowBond/EuRoC_MAV_Dataset/tree/main)
also contains it at `machine_hall/MH_01_easy/MH_01_easy.zip` inside
`machine_hall.zip`. The inner ZIP used here has SHA-256
`5f4ecbc563e7bf04950efab76fc3b14e126d4c91a1dd1134c33124fe18a4bfc6`.
Keep the recording and output outside Git.

```sh
mkdir -p "$HOME/Datasets/EuRoC/MH_01_easy"
unzip -n "$HOME/Downloads/MH_01_easy.zip" -d "$HOME/Datasets/EuRoC/MH_01_easy"
mav="$HOME/Datasets/EuRoC/MH_01_easy/mav0"
out=/private/tmp/ov62-results
USE_BAZEL_VERSION=9.4.0 bazel run -c opt //third_party/open_vins:euroc -- "$mav" "$out"
uv run --no-project --python 3.12 --with numpy==2.2.6 --with scipy==1.18.1 \
  python third_party/open_vins/euroc_test.py "$mav" "$out"
```

Run from the repository root with absolute paths. Bazel supplies the pinned
`config/euroc_mav/estimator_config.yaml` and both Kalibr files. For direct
execution, pass that YAML path before the two directories. Each run replaces
`poses.csv`. The separate Python check writes `aligned.csv`. No ordinary Bazel
test downloads or reads the recording.

- The two 752 × 480 grayscale cameras share 20 Hz timestamps. The Kalibr
  camera intrinsics, distortion and camera-to-IMU transforms come from the
  EuRoC calibration. The 200 Hz IMU supplies angular velocity in rad/s and
  acceleration in m/s². Use OpenVINS's EuRoC noise and online calibration settings.
- Pair images by exact integer nanosecond timestamps. Subtract the first
  camera timestamp before converting times to seconds. Feed IMU readings
  through the next frame so OpenVINS can interpolate at the exposure.
  Process images synchronously and let OpenVINS initialize itself.
- Count a pose only when the initialized estimator's state timestamp equals
  the current camera timestamp. This measures fresh state output. It does
  not prove that every frame contributed a visual correction.
- Score the IMU position and attitude at camera time plus OpenVINS's current
  camera-to-IMU offset. Within the reference interval, interpolate positions
  linearly and use quaternion SLERP for attitudes. Fit one least-squares yaw
  and translation to all matched positions. Apply that yaw to attitudes too.
  Preserve gravity and metric scale. Report root mean square position distance
  and shortest rotation angle. This measures whole-trajectory agreement after
  alignment, including any accumulated drift.

For optional Rerun playback, reuse the simulation plotter.

```sh
uv run --no-project --python 3.12 --with rerun-sdk==0.47.0 \
  python third_party/open_vins/plot_simulation.py "$out/aligned.csv"
uvx --from rerun-sdk==0.47.0 rerun "$out/aligned.rrd"
```

### Mac results and regression limits

Three optimized runs produced byte-identical `poses.csv` files. The pinned
configuration uses static initialization. Early movement and the wait for
acceleration after a quiet interval delayed the first pose until frame 899
(counting from one). The first 898 pairs have no pose.

| Measurement | All three runs | Required by euroc_test.py |
| --- | ---: | ---: |
| Time from first image to first initialized output | 44.90 s | ≤ 45.00 s |
| Fresh poses from initialization through the end | 2,784 / 2,784 | 100% |
| Poses within reference times | 2,762 / 2,784 | ≥ 99% |
| Position RMSE | 0.090954 m | ≤ 0.11 m |
| Orientation RMSE | 1.241588° | ≤ 1.5° |

Allow two frames of startup variation and roughly 20% above measured errors.
These are regression limits for this Mac replay. They do not predict startup
time or accuracy on the robot. The reference ends before the final 22 poses.
Those poses count toward coverage and are excluded from the error calculation.

The check requires 3,682 pairs, 36,820 IMU readings and 36,382 reference rows.
Intervals must be within 1 µs of 50 ms for cameras and 5 ms for IMU and
reference rows. This allows the observed sub-microsecond rounding while
detecting a skipped sample. The check also compares every camera timestamp
and cumulative IMU count against the recorded streams.

## Live stereo and IMU on Firefly

Build the ROS-free estimator and exercise its input reader on the host.

```sh
bazel test -c opt //third_party/open_vins:live_test //third_party/open_vins:simulation_test
bazel build --config=arm64 -c opt //third_party/open_vins:live
```

With permission and an exclusive Firefly reservation, copy
`bazel-bin/third_party/open_vins/live` and `third_party/open_vins/oak_live.py`
into the same temporary directory on the board. From there run

```sh
/home/firefly/.local/bin/uv run --no-project --with depthai==3.13.0 --with opencv-python-headless python oak_live.py --seconds 60 --output poses.csv
```

Use a new output filename for each run. The executable overwrites the CSV.
Keep the camera still facing a textured scene until the first pose appears.
Then slowly rotate it by hand and return it to the original position to
check the orientation response. The script opens the device directly and
cannot share it with the manual control streamer. It sends no motor commands.

- DepthAI requests 640×400 grayscale CAM_B and CAM_C frames at 15 Hz.
  Both use device time at mid-exposure. If they differ by more than 1 ms,
  the older image is discarded. The left timestamp identifies the pair.
- The BMI270 supplies raw angular velocity in rad/s and acceleration in
  m/s² at a requested 200 Hz. Both reports must have the same device time.
  Capture passes samples through the first one after each exposure. The
  reader rejects reversed timestamps and frames outside IMU coverage.
- OpenCV applies the full EEPROM distortion model to each image without
  rotating it. The estimator receives pinhole intrinsics with zero distortion
  and each IMU-to-camera rotation and translation (converted from cm to m).
  Raw readings preserve the sensor axes. Using already rotated readings
  would apply the rotation twice. The estimator assumes zero time offset,
  identity IMU scale and OpenVINS default noise values.
- The local pipe starts with one line per camera containing fx, fy, cx, cy
  and the first three rows of its transform. Each `I` line gives device
  seconds, gyro xyz and acceleration xyz. Each `F` line gives device seconds
  followed by two 256000-byte images, left then right. `E` ends the run.
- The CSV contains fresh IMU positions in the local world frame in meters
  and global-to-IMU JPL quaternions in xyzw order. OpenVINS can initialize
  at rest and advance the state using zero-velocity updates. The final
  `initialized` column reports `VioManager::initialized()`, which requires
  the first full visual update. Stationary poses alone cannot prove tracking
  during motion. Fewer than two fresh poses causes a nonzero exit.
- Rates use the first and last received timestamps. Missing sequence
  numbers measure losses between received samples, including possible
  queue overflow. They cannot identify the cause or count unseen samples
  at startup or shutdown. Maximum timestamp gaps are reported separately.

### Check movement independently of the pose estimate

For an attended test, add `--motion motion.csv --seconds 600 --stop-file done`
to the capture command. Use fresh filenames. Run `touch done` from another
terminal in the same directory after the movement ends. Capture stops at
ten minutes even if the file never appears.

Keep the camera still initially and confirm the timestamps in both CSVs
advance. With a fixed textured scene, rotate the camera slightly by hand,
then hold still again. Match rows by `device_s`. Compare the change in
orientation and the `initialized` flag with these independent measurements.

- `dx_px` and `dy_px` give the median horizontal and vertical displacement
  of tracked points between consecutive left images. Positive means right
  and down. Fewer than ten matches produce zero usable tracks and NaN shifts.
  `distance_px` gives the median distance each point moved, so opposing
  displacements do not cancel. Moving objects can affect these measurements.
  The script retains no images on disk.
- `peak_gyro_rad_s` is the largest gyro magnitude in the batch sent since
  the preceding frame, including the first reading after this exposure.
  Compare with the starting stationary readings. A peak establishes neither
  the direction nor the total angle of a turn.

The host `live_test` feeds three seconds of stationary stereo images and
IMU samples, then a one-second 0.2 radian rotation about the optical axis.
It requires a full visual update and an estimated rotation within 0.02
radians of the input. This exercises the reader and estimator independently
of the physical device.

### Firefly measurements on 2026-12-30

The attached OAK-D-LITE reported a BMI270 and USB HIGH speed. Its EEPROM
gave a roughly 75 mm stereo baseline. The IMU-to-CAM_B translation matched
the design value (6, −2, −6.439) mm. Treat it as nominal geometry.
The first 200 stationary readings averaged (−0.601, 9.434, 1.483) m/s²,
with magnitude 9.569 m/s², about 0.24 m/s² below the estimator's gravity
setting. The measured mean gyro was (0.00088, 0.00250, −0.00425) rad/s.
These measurements do not establish a calibrated bias or time offset.

| 60 s stationary run | Samples | Rate | Sequence gaps | Longest interval |
| --- | ---: | ---: | ---: | ---: |
| CAM_B | 899 | 15.002 Hz | 0 | 66.666 ms |
| CAM_C | 899 | 15.002 Hz | 0 | 66.668 ms |
| Accelerometer | 12092 | 201.673 Hz | 0 | 5.213 ms |
| Gyroscope | 12092 | 201.673 Hz | 0 | 5.213 ms |

All 899 pairs passed, with at most 18 µs skew. The first fresh pose
arrived at frame 50. Across 850 poses the largest change from the first
was 0.88 mm and 0.024°. The visual update flag stayed zero while stationary.

A second 60 s run intended to capture a turn produced 870 fresh poses
from 899 pairs. Peak angular speed was 0.0112 rad/s, within the stationary
run's peak of 0.0114 rad/s. No pose had the visual update flag set.
The capture does not establish whether the chassis turned outside that
interval. Rotation response and tracking in motion remain unverified.

With `--motion` enabled, a subsequent 136 s capture delivered 2042 stereo
pairs and 27464 samples per IMU stream without sequence gaps. All 2007
poses matched motion rows by device timestamp. Across those rows, median
point travel was 0.036 pixels per frame and never exceeded 0.059 pixels.
The gyro peaked at 0.0109 rad/s. This provides a stationary baseline.
No physical rotation was confirmed. Calibration is tracked in
[#82](https://github.com/yoonheeh/homebot/issues/82).

## Calibrate an OAK-D Lite offline

Install `uv` for the Python commands and Bazel for native replay.
Follow this procedure to create **`rotation.json`**, a candidate IMU-to-camera
rotation for one OAK-D Lite, and test it on a second recording. The estimator
reads the corrected stream during replay. The normal `oak_live.py` command
continues to use the camera's EEPROM. Nothing here flashes the camera.

- Already have a profile? Start at [Replay a recording](#replay-a-recording).
- To correct sensor bias and scale, use [Fit a stationary profile](#fit-a-stationary-profile).
  That produces a separate file. It cannot estimate camera alignment.
- For the measured results and fitting algorithm, see the
  [tilt experiment](oak_axes_evidence.md#what-we-tested-on-the-tilt-recording).

### Record two independent motions

Reserve the camera and disable the motors. Secure the camera in a fixture
that you can turn by hand. Keep the cable slack. Choose a well-lit, static
scene with texture at several distances in both camera views. Allow about
460 MB per minute. Use a new private directory for each device and setup.
Keep the device ID, firmware and mount measurements with your recordings.

From the repository root on the capture machine, run these commands in one
Bash session. Save the printed directory path.

```sh
cd third_party/open_vins
umask 077
run=$(mktemp -d "$HOME/oak-run.XXXXXXXX")
echo "$run"
oak_calibrate() {
  uv run --no-project --with depthai==3.13.0 --with opencv-python-headless \
    --with numpy python oak_calibration.py "$@"
}
oak_calibrate record "$run/fit.bin" 65 > "$run/fit.log"
```

1. Hold still for the first 12 seconds of capture to measure gyro bias.
2. Over the next 30 seconds, slowly pitch up and back, then turn left and
   back. Repeat in the opposite directions. Keep features visible throughout.
   Rotation about a single axis leaves part of the alignment undetermined.
3. Hold still until recording ends. Inspect `tail "$run/fit.log"` for sample
   rates, missing samples and rejected image pairs. Repeat in a fresh file
   if coverage is poor.
4. For validation, repeat the capture with different motions using the command
   below. Independently measure the initial camera elevation, signed angles
   and positions at each stop. Keep this recording out of the fit.

```sh
oak_calibrate record "$run/motion.bin" 65 > "$run/motion.log"
tail "$run/motion.log"
```

If you replay on another computer, copy the run directory there. For the
remaining commands start in `third_party/open_vins` and set `run` to its
absolute path on that computer.

### Generate the rotation profile

Find the times of the stationary and moving portions of `fit.bin`.
Use **device seconds** from column 1. The following commands print the
first and last samples and the peak angular speed in rad/s each second.

```sh
uv run --no-project --with numpy python oak_calibration.py extract "$run/fit.bin" > "$run/fit.csv"
head -1 "$run/fit.csv"
tail -1 "$run/fit.csv"
awk -F, '{s=int($1); w=sqrt($2^2+$3^2+$4^2); if(w>peak[s]) peak[s]=w}
  END {for (s in peak) print s,peak[s]}' "$run/fit.csv" | sort -n
```

Replace the example times below. Set `still_end` inside the initial quiet
period, then choose `start` just before the first turn and `end` just after
the last. Include both axes. The example assumes recording starts around
device second 3 and movement occurs between seconds 15 and 45.

```sh
still_end=12
start=14
end=46
uv run --no-project --with numpy --with scipy --with opencv-python-headless \
  python -B oak_rotation.py "$run/fit.bin" --still-end "$still_end" \
  --start "$start" --end "$end" > "$run/rotation.tmp" &&
  mv -n "$run/rotation.tmp" "$run/rotation.json"
```

Use a fresh run directory. If the command fails, discard the incomplete
temporary file and resolve the diagnostic on stderr before replaying.
The final JSON comes from stdout. Keep stderr separate. If a fit lacks
rotation about a second axis or enough tracked features, repeat the recording
with more varied turns or a better textured scene. Check the reported
RMS errors for both splits. Each split fits alternating intervals and
scores the others. If the errors disagree strongly or the fit makes
alignment worse, collect another run before using the profile.

The two 3×4 matrices in `T_cam_imu` map raw IMU points to CAM_B and CAM_C
in that order. The fit changes rotation and preserves the recorded translation
columns and relative stereo rotation. Gyro and accelerometer bias corrections
are zero, accelerometer scales are one and time offset is zero. Keep this
file separate from any six-position fit. Do not rotate the IMU samples again.

### Replay a recording

Use the same device and sensor configuration for both runs. From the
repository root on the replay machine, build the native executable. Set
`run` to the folder containing `motion.bin` and `rotation.json`. Choose
fresh output names if you need to retain a previous replay.

```sh
bazel build -c opt //third_party/open_vins:live
cd third_party/open_vins
run=/path/to/copied-run
live=../../bazel-bin/third_party/open_vins/live
"$live" "$run/baseline.csv" < "$run/motion.bin" > "$run/baseline.log" 2>&1
uv run --no-project --with numpy python oak_calibration.py replay \
  "$run/motion.bin" "$run/rotation.json" > "$run/candidate.bin" &&
  "$live" "$run/candidate.csv" < "$run/candidate.bin" > "$run/candidate.log" 2>&1
tail -n 1 "$run/baseline.log" "$run/candidate.log"
```

Check that both logs report frames and poses. Compare timestamps and the
`initialized` column in both CSVs. Check the candidate against
[measured turns](#check-camera-elevation-and-turn-direction-before-driving)
and [independent reference poses](#compare-the-same-held-out-motion).
A smaller fitting residual alone cannot establish pose accuracy.

### Inspect the recorded calibration

Run `head -n 2 "$run/motion.bin"` to see the two camera headers. Each
contains `fx fy cx cy` followed by a row-major 3×4 IMU-to-camera transform.
[oak_live.py](oak_live.py) reads the user EEPROM with `dev.readCalibration()`.
For each camera it reads the 640×400 intrinsics, undistorts the images and
converts the translation from `getImuToCameraExtrinsics(socket, False)`
from centimetres to metres. Keep the capture log for distortion coefficients.
The comparison tool labels this baseline `factory`. To verify the separate
factory copy, compare against `device.readFactoryCalibration()` when available.
See the [Luxonis EEPROM example](https://docs.luxonis.com/software-v3/depthai/examples/calibration/calibration_dump).

### Fit a stationary profile

Use the capture setup and `oak_calibrate` shell function from
[Record two independent motions](#record-two-independent-motions).
You can skip the motion recordings for this step.

Point the raw IMU's positive X axis up. Hold the fixture still, then run
the following block. Check the log for missing samples, long gaps or
rejected pairs. Check that the last three CSV columns are approximately
+9.81, 0, 0 m/s². Each row contains device seconds, gyro XYZ in rad/s
and acceleration XYZ in m/s².

```sh
face=px
oak_calibrate record "$run/$face.bin" 30 > "$run/$face.log"
oak_calibrate extract "$run/$face.bin" > "$run/$face.csv"
tail "$run/$face.log"
head "$run/$face.csv"
```

Repeat the block after each change of orientation. Set `face` to `nx`,
`py`, `ny`, `pz` and `nz` for −X, +Y, −Y, +Z and −Z pointing up.
Verify the dominant acceleration axis and sign each time. Finally use
`face=tilted` for a stationary oblique orientation. Reserve it for validation.
Use a fresh filename for a retry. Recording refuses existing files, but
shell redirection can overwrite logs and CSVs.

Save and check the stationary profile with the same shell function.

```sh
oak_calibrate fit "$run/px.csv" "$run/nx.csv" "$run/py.csv" \
  "$run/ny.csv" "$run/pz.csv" "$run/nz.csv" > "$run/profile.json"
oak_calibrate validate "$run/tilted.csv" "$run/profile.json"
```

Keep `profile.json`. The three arrays are `gyro_bias`, `accel_bias` and
`accel_scale`. The fit uses opposite-face midpoints for accelerometer bias,
half-spans for scale and the mean of the six gyro means for gyro bias.
Use `--gravity` on `fit` to override 9.81 m/s². The fit assumes orthogonal axes.

Compare the printed gyro magnitude with zero and acceleration magnitude
with local gravity. Repeat on additional oblique samples. Reject a profile
if the improvement is smaller than the variation across repeated measurements.

To inspect noise, record a separate long stationary sequence as
`long-still.bin` and budget about 28 GB/hour.

```sh
oak_calibrate extract "$run/long-still.bin" > "$run/long-still.csv"
oak_calibrate allan "$run/long-still.csv" > "$run/deviation.csv"
```

Repeat on independent segments. The Allan CSV gives averaging seconds τ
and six overlapping deviations σ in input order. On log-log axes estimate
white noise density as σ√τ over a slope −½ interval and bias random walk
as σ√(3/τ) over a slope +½ interval. Report per-axis ranges and intervals.
If a slope is absent, collect more data or leave that coefficient unknown.
Replay keeps OpenVINS noise settings fixed.

### Estimate geometry and timing

Use the capture shell function above and a stationary profile.
Record a measured, fixed AprilGrid in both cameras while moving the camera
by hand through varied rotations and translations on all axes. Cover the
image corners and vary depth. Save a second sequence for validation.

```sh
oak_calibrate record "$run/grid.bin" 65 > "$run/grid.log"
oak_calibrate replay "$run/grid.bin" "$run/profile.json" > "$run/corrected-grid.bin" &&
  oak_calibrate target "$run/corrected-grid.bin" "$run/grid"
```

Use only the stationary corrections for this export. The resulting
`cam0/` (CAM_B), `cam1/` (CAM_C) PNGs and `imu0.csv` use nanoseconds.
Both images share the left exposure midpoint because the live stream
retains only that timestamp. Check capture skew against required precision.
Use Kalibr's dataset bag creator with this directory, then its stereo and
camera-IMU calibration tools with the measured grid dimensions, 200 Hz IMU
rate and measured noise coefficients. Use 640×400 pinhole images with
zero distortion and the printed intrinsics because capture already remaps
them. Keep those intrinsics fixed for the camera-IMU fit. Compare stereo
baseline and both transforms against the recorded matrices. Check
reprojection errors on the reserved sequence and repeat the time fit.
Discard inconsistent fits or fits with poorly constrained translation.

Add optional keys to a copy of the JSON profile for motion replay:

- `T_cam_imu` holds two 3×4 arrays in CAM_B, CAM_C order. Each maps a native
  IMU point to camera coordinates as R times point plus translation in metres.
  Use the first three rows of each homogeneous matrix. This replaces both
  recorded transforms. Never rotate raw measurements separately.
- `imu_minus_camera_s` is the IMU timestamp minus camera timestamp for the
  same event, limited to ±0.1 s. Replay subtracts it from IMU times and skips
  frames outside IMU coverage. Omission preserves original timing.

### Compare the same held-out motion

Use the independent motion recording from the replay steps. Track a rigidly attached marker with
an independent synchronized camera. Convert marker poses to IMU poses using
the measured rigid transform. Supply a header and rows of device seconds,
XYZ metres and unit XYZW Hamilton quaternions rotating IMU to world in
`$run/reference.csv`. Check reference gaps and synchronization independently.

```sh
uv run --no-project --with numpy --with scipy python oak_compare.py \
  "$run/reference.csv" "$run/baseline.csv" "$run/candidate.csv"
```

The comparison uses exact common pose times inside reference coverage,
linear position interpolation and spherical rotation interpolation. It
expresses each trajectory relative to its first common pose without fitting
scale. Check the initialized column for visual updates and inspect missing
poses separately. Require lower position and angular RMS errors beyond
reference uncertainty without losing tracking. Set uncertainty limits from
repeat reference measurements before fitting. A stationary run alone
cannot establish that the correction improves odometry.

### Check camera elevation and turn direction before driving

The camera looks along optical +Z, with +X right and +Y down. Measure the
actual mounting pitch. Use a negative elevation for a downward tilt. A resting
accelerometer measures specific force pointing up. Rotate its mean once
with the IMU-to-camera matrix in the recording. The elevation is the angle
of that vector above the camera XY plane. Camera roll cannot change it.

`oak_axes.py` also computes up from the first pose. OpenVINS writes a
global-to-IMU JPL quaternion. SciPy reads the same XYZW values as an
IMU-to-global Hamilton rotation, so apply its inverse to global +Z.
Agreement between the two elevations checks conventions only. OpenVINS
uses the same accelerometer at startup.

1. Before collecting data, obtain board permission and a reservation. Keep
   motors disabled. Verify device identity, firmware and mounting. Measure
   each optical axis relative to horizontal with a level target. Set the
   degree tolerance from repeated independent measurements before fitting.
2. Verify native axes with the six orientations above. If comparing RAW
   and UNCALIBRATED reports, pair samples by device time and check the
   reported alignment against the [DepthAI IMU conventions](https://docs.luxonis.com/software-v3/depthai/depthai-components/nodes/imu).
   Use RAW for replay. Resolve discrepancies with measured camera-IMU
   rotations and time offsets from the grid procedure. A level view alone
   cannot determine the full rotation.
3. Record a separate bench sequence. Start at rest until poses appear,
   then turn the fixture by hand about two nonparallel axes, one at a
   time. Pause at each endpoint. Independently measure the camera turns
   against the fixed target. Replay the recording and use the matching
   binary stream and pose CSV together. For a corrected replay supply the
   corrected binary too.
4. Run the check for each camera and each turn. Use device seconds for
   the end of the initial rest and copy exact turn endpoint times from
   the CSV. Omit `--turn` for elevation alone. The last three values are
   a **rotation vector** in the starting camera axes, in degrees. Its
   direction is the right-hand axis and its length is the angle. Use the
   camera motion, inverting target motion as needed. For an upright
   camera a left turn is about −Y and pitching up is about +X.

Example with synthetic times, a 35° left turn and a 1° tolerance:

```sh
uv run --no-project --with numpy --with scipy python -B oak_axes.py "$run/candidate.bin" "$run/candidate.csv" \
  --camera B --still-end 8 --elevation 0 --tolerance 1 --turn 10 12 0 -35 0
```

The command subtracts the initial gyro mean and integrates angular rates.
It checks the resulting rotation and the relative pose rotation against
the same measured turn. Use turns clearly separated from 0° and 180°.
An out-of-tolerance result exits nonzero. Stop and resolve failures before
driving. Passing does not establish translation accuracy or visual tracking.
Check the visual update flag and retain the independent translation,
90° turn and return checks.

Run the offline checks from `third_party/open_vins` without a camera.

```sh
uv run --no-project --with numpy --with scipy --with opencv-python-headless \
  python -B -m unittest oak_rotation_test oak_axes_test oak_calibration_test
```

See the [offline regression results](oak_axes_evidence.md) for the measured
elevation discrepancy and synthetic fixtures.
