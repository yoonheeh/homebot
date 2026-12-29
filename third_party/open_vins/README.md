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
