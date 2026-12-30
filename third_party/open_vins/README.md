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
