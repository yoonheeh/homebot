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
