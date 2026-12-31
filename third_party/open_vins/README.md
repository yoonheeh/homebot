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

The 9.569 m/s² observation above is insufficient to choose a correction.
Keep each profile with its camera serial number, temperature, recording logs
and mounting information. The commands below leave EEPROM, the default
`oak_live.py` path and the pose CSV unchanged. No measured profile ships here.

Work in this directory with Python 3.12 and NumPy. The comparison also needs
SciPy, target export needs OpenCV, and recording needs the same environment
as `oak_live.py`. Run offline tests with
`uv run --no-project --with numpy --with scipy python -B -m unittest oak_calibration_test oak_axes_test`.
Build the optimized host `live` binary for replay as shown below.

### Where the calibration comes from

[oak_live.py](oak_live.py) calls `dev.readCalibration()` once before capture.
This reads the device's user EEPROM calibration. We called this baseline
"factory" in the comparison tool. We did not verify that it matches the
separate factory copy. [Luxonis documents both EEPROM reads](https://docs.luxonis.com/software-v3/depthai/examples/calibration/calibration_dump).
Use `device.readFactoryCalibration()` for the factory copy if available.
Neither replay reads the device.

For CAM_B (left) and CAM_C (right), `camera()` requests 640×400 intrinsics,
distortion coefficients and `getImuToCameraExtrinsics(socket, False)`.
It converts the translation from centimetres to metres and uses OpenCV
to undistort each grayscale image. The first two lines of the recording
hold `fx fy cx cy` and the row-major 3×4 IMU-to-camera transform for B
then C. The remaining bytes contain timestamped raw gyro and accelerometer
samples and stereo images. Keep the capture log for the distortion coefficients.
To inspect the two headers without dumping image bytes, run
`head -n 2 motion.bin`.

### Save and reuse a profile

Choose a private run directory. The tools have no global profile registry
and never look up a profile automatically. Relative paths start at the
shell's working directory. Keep images and device-specific profiles out of Git.

| Command | Output |
| --- | --- |
| `record FILE SECONDS` | Creates FILE and refuses an existing path. Diagnostics go to stdout. |
| `extract`, `fit`, `allan` | Write IMU CSV, profile JSON and noise CSV respectively to stdout. Use `>` to save each. |
| `validate` | Prints stationary measurements before and after bias and scale correction. |
| `replay FILE PROFILE` | Writes a **binary** stream to stdout. Redirect to a new file, keeping stderr separate. |
| `target FILE DIRECTORY` | Exports stereo images and IMU readings under DIRECTORY. |
| `live OUTPUT.csv` | Reads the stream from stdin and saves pose rows at the named path. |

Here is the portable equivalent of the 65-second tilt experiment. On the
capture machine, from `third_party/open_vins`, after reserving the camera
and disabling motors, choose a fresh directory. The original capture used
a temporary wrapper around the same `oak_live.capture()` with optical flow
logging enabled. The standard `record` command omits that extra flow log.

```sh
umask 077
run=$(mktemp -d "$HOME/oak-run.XXXXXXXX")
echo "$run"
uv run --no-project --with depthai==3.13.0 --with opencv-python-headless --with numpy \
  python oak_calibration.py record "$run/motion.bin" 65 > "$run/capture.log"
```

On the replay host, build the native executable from the repository root.
Set `run` to the directory containing the copied recording. Save the JSON
you want to test there as `profile.json`. Use fresh output names each time
because shell redirection can truncate existing files.

```sh
bazel build -c opt //third_party/open_vins:live
cd third_party/open_vins
run=/path/to/copied-run
live=../../bazel-bin/third_party/open_vins/live
uv run --no-project --with numpy python oak_calibration.py extract "$run/motion.bin" > "$run/imu.csv"
"$live" "$run/baseline.csv" < "$run/motion.bin" 2> "$run/baseline.log"
uv run --no-project --with numpy python oak_calibration.py replay \
  "$run/motion.bin" "$run/profile.json" > "$run/candidate.bin"
"$live" "$run/candidate.csv" < "$run/candidate.bin" 2> "$run/candidate.log"
```

For a new recording from the same setup, reuse the profile and repeat the
replay steps. Check camera identity, mounting, sensor axes and units first.
The profile only affects the generated stream. Running `oak_live.py` again
reads the device settings as before. There is no live profile flag in this PR.

### What we tested on the tilt recording

The six-face `fit` command below estimates bias and scale. Our rotation
experiment used a **separate, one-off Python analysis**. These steps describe
the method for producing the two matrices. No rotation solver or measured
profile is bundled. We did not run Kalibr on this recording.

1. In the 31.9–38 s device-time window, track up to 800 CAM_B corners
   into CAM_C and back with pyramidal Lucas–Kanade optical flow. Reject
   round trips of 0.8 px or more. Triangulate with the recorded stereo
   geometry, keeping depths between 0.2 and 12 m and right-camera
   reprojection error below 1.25 px.
2. Track those points into the later left image over 22 four-frame
   intervals. Estimate camera motion with OpenCV `solvePnPRansac`
   (300 iterations, 1.5 px threshold), refine inliers with
   `solvePnPRefineLM` and invert the rotation to get camera motion.
3. Subtract the mean raw gyro rate before device time 10 s. Integrate
   each interval by composing the rotations from each rate times its
   sample duration, clipping durations at the interval boundaries.
4. Align the gyro rotation vectors to the visual rotation vectors with
   SciPy `Rotation.align_vectors(visual, gyro)` (Kabsch). Keep the vector
   magnitudes. Fit alternating intervals and score the remaining intervals,
   then swap halves. RMS vector differences were 0.133° and 0.119°.
   Adjacent intervals share endpoints. This checks consistency within one run.
5. Refit all intervals for the replay candidate. Given recorded rotations
   B and C and fitted left rotation Q, use Q on the left and
   `C @ B.T @ Q` on the right to preserve relative stereo rotation.
   Keep both recorded translation columns. Save the resulting matrices
   in `T_cam_imu` as described below. Set `gyro_bias` and `accel_bias` to
   `[0, 0, 0]`, `accel_scale` to `[1, 1, 1]` and `imu_minus_camera_s` to
   zero to isolate the rotation change. The gyro bias in step 3 was
   used only for fitting.

We verified identical bytes after the two recording headers. Both runs
produced 941 pose rows from 974 stereo pairs. Use device seconds and the
Euclidean distance between XYZ positions to reproduce these diagnostics.

| Same tilt recording | Recorded baseline | Rotation candidate |
| --- | ---: | ---: |
| Median CAM_B elevation before 30 s | +79.94° | −7.70° |
| Maximum displacement from the first pose after 40 s through the end | 3.72 mm | 1.94 mm |
| Distance from the last pose before 30 s to the final pose | 121.57 mm | 7.70 mm |

To reproduce the table from the two binaries and CSVs above, use the
following snippet from the same directory. The time windows are specific
to this recording. Pick stationary windows from the log for any other run.

```sh
uv run --no-project --with numpy --with scipy python -B - "$run" <<'PY'
import sys
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from oak_calibration import cameras
from oak_axes import elevation

run = Path(sys.argv[1])
for name, stream in [("baseline", "motion.bin"), ("candidate", "candidate.bin")]:
    with (run / stream).open("rb") as source:
        left, _ = cameras(source, {})
    camera = Rotation.from_matrix(left[4:].reshape(3, 4)[:, :3])
    rows = np.loadtxt(run / (name + ".csv"), delimiter=",", skiprows=1)
    early = rows[rows[:, 0] < 30]
    late = rows[rows[:, 0] > 40, 1:4]
    up = Rotation.from_quat(early[:, 4:8]).inv().apply([0, 0, 1])
    pitch = np.median([elevation(camera, v) for v in up])
    drift = np.linalg.norm(late - late[0], axis=1).max()
    offset = np.linalg.norm(late[-1] - early[-1, 1:4])
    print(name, "degrees, drift mm, offset mm", pitch, drift * 1000, offset * 1000)
PY
```

The first full visual update occurred at 33.026 s during the tilt. The
earlier origin was provisional. We had no surveyed endpoint and used the
same data for fitting and replay. These distances cannot establish return
accuracy. Check a separate measured recording before using a correction
for navigation. In a separate stereo check, we sent `loadImage()` and
`computeCalibrationMetrics(cal)` to DepthAI's DynamicCalibration node
three times and read `metricsOutput`. These scores describe stereo
alignment and data quality. They cannot validate IMU alignment.
We did not apply or flash a new calibration.

### Record stationary data

Obtain board permission and a reservation first. Keep motors disabled. Use a
fixture for the detached camera, mark its orientation and let it warm up.
Record after settling. Budget about 460 MB/minute for stereo. Check the
printed sample rates, gaps and rejected pairs before using any run.

```sh
python oak_calibration.py record px.bin 30
python oak_calibration.py extract px.bin > px.csv
```

Repeat for px, nx, py, ny, pz, nz, in order of **measured positive and
negative acceleration** on the raw sensor X, Y, Z axes. Verify the sign
from the last three CSV columns. Each row is device seconds, gyro XYZ in
rad/s and acceleration XYZ in m/s². Repeat at several oblique angles for
validation. Reserve those runs before fitting.

```sh
python oak_calibration.py fit px.csv nx.csv py.csv ny.csv pz.csv nz.csv > profile.json
python oak_calibration.py validate tilted.csv profile.json
python oak_calibration.py allan long-still.csv > deviation.csv
```

The opposite-face midpoint estimates each bias. The half-span sets the
scale against 9.81 m/s² (override with `--gravity`). Gyro bias is the mean
of the six stationary means. This assumes orthogonal axes. Compare absolute
gravity errors and gyro magnitudes on each held-out run. Reject the fit if
the errors do not improve beyond repeat measurement variation.

For noise, extract a long motionless recording (allow about 28 GB/hour).
Repeat on independent segments. The Allan CSV gives averaging seconds τ
and six overlapping deviations σ in input order. On log-log axes estimate
white noise density as σ√τ over a slope −½ interval and bias random walk
as σ√(3/τ) over a slope +½ interval. Report per-axis ranges and intervals.
If a slope is absent, collect more data or leave that coefficient unknown.
Replay keeps OpenVINS noise settings fixed.

### Estimate geometry and timing

Record a measured, fixed AprilGrid in both cameras while moving the camera
by hand through varied rotations and translations on all axes. Cover the
image corners and vary depth. Save a second sequence for validation.

```sh
python oak_calibration.py replay grid.bin profile.json > corrected-grid.bin
python oak_calibration.py target corrected-grid.bin grid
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
baseline and both transforms against the printed factory matrices. Check
reprojection errors on the reserved sequence and repeat the time fit.
Discard inconsistent fits or fits with poorly constrained translation.

Add optional keys to a copy of the JSON profile for motion replay:

- `T_cam_imu` holds two 3×4 arrays in CAM_B, CAM_C order. Each maps a native
  IMU point to camera coordinates as R times point plus translation in metres.
  Use the first three rows of each homogeneous matrix. This replaces both
  factory transforms. Never rotate raw measurements separately.
- `imu_minus_camera_s` is the IMU timestamp minus camera timestamp for the
  same event, limited to ±0.1 s. Replay subtracts it from IMU times and skips
  frames outside IMU coverage. Omission preserves original timing.

### Compare the same held-out motion

Record a separate run starting at rest. Track a rigidly attached marker with
an independent synchronized camera. Convert marker poses to IMU poses using
the measured rigid transform. Supply a header and rows of device seconds,
XYZ metres and unit XYZW Hamilton quaternions rotating IMU to world in
`reference.csv`. Check reference gaps and synchronization independently.

```sh
../../bazel-bin/third_party/open_vins/live factory.csv < motion.bin
python oak_calibration.py replay motion.bin measured.json > measured.bin
../../bazel-bin/third_party/open_vins/live measured.csv < measured.bin
uv run --no-project --with numpy --with scipy python oak_compare.py reference.csv factory.csv measured.csv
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

The camera looks along optical +Z, with +X right and +Y down. On this
mount optical forward should point horizontally along robot +X. A resting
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
uv run --no-project --with numpy --with scipy python -B oak_axes.py bench.bin bench.csv \
  --camera B --still-end 8 --elevation 0 --tolerance 1 --turn 10 12 0 -35 0
```

The command subtracts the initial gyro mean and integrates angular rates.
It checks the resulting rotation and the relative pose rotation against
the same measured turn. Use turns clearly separated from 0° and 180°.
An out-of-tolerance result exits nonzero. Stop and resolve failures before
driving. Passing does not establish translation accuracy or visual tracking.
Check the visual update flag and retain the independent translation,
90° turn and return checks.

See the [offline regression results](oak_axes_evidence.md) for the measured
elevation discrepancy and synthetic fixtures.
