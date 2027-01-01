# Can the robot recover its position after a restart?

Run from the checkout root with Xcode command line tools, Python 3.9+ and the Homebrew rtabmap package already installed. Use a disposable host for a fresh install (`brew install rtabmap` can upgrade shared tools and replace Python links).

```sh
cd experiments/loop_closure
work=$(mktemp -d)
c++ -std=c++17 -O2 replay.cpp -o "$work/replay" \
  -I"$(brew --prefix rtabmap)/include/rtabmap-0.24" \
  -I"$(brew --prefix pcl)/include/pcl-1.15" \
  -I"$(brew --prefix boost)/include" \
  -I"$(brew --prefix eigen)/include/eigen3" \
  -I"$(brew --prefix opencv)/include/opencv5" \
  -L"$(brew --prefix rtabmap)/lib" -lrtabmap_core -lrtabmap_utilite \
  -L"$(brew --prefix opencv)/lib" -lopencv_core -lopencv_imgproc
python3 check.py "$work/replay"
```

## Repeat a run with linear search

Run `python3 check.py "$work/replay" --linear` twice to compare accepted node pairs and final errors. The flag applies to mapping and every restart. Without it, RTAB-Map uses its default search settings.

For offline comparisons, `--linear` scans the descriptors directly when assigning visual words (`Kp/NNStrategy=0`) and matching features between images (`Vis/CorNNType=0`). This avoids variation from building and searching randomized KD trees. Scanning more descriptors can slow down larger maps. Other library versions or platforms may still give different results. Compare matches and poses separately from timing, memory and database size.

Both modes accepted the same five false matches in six duplicate-scene frames in this fixture. Repeatability alone cannot identify the correct location.

## What the replay measures

`check.py` writes temporary files with the [live.cpp](../../third_party/open_vins/live.cpp#L62) CSV header. It scores the local position unchanged as the odometry-only baseline. This costs no additional map storage or matching time and cannot recognize a restart. The fixture starts each session at local zero with axes aligned to the map. After restart the distance between local zero and the true start measures the error from assuming the old origin still applies.

`replay.cpp` skips the uninitialized row and passes each local pose to RTAB-Map with a synthetic RGB-D observation. The fixture treats the IMU as the robot base and uses CameraModel's default optical rotation. All orientations are identity. This does not test quaternion conversion or camera extrinsics. Each station has an independently seeded blurred noise image, 640 × 480 pixels with 400 px focal length and uniform 2 m depth. Returning to a station reproduces its image exactly. There is no visual overlap required between successive stations. The CSV alone cannot supply these observations.

The robot translates around a 2 m radius circle with 24 stations at one-second intervals. Mapping adds 2 cm of x error per step. Six repeated stations follow the first lap. The five most recent nodes are excluded from long-term matching and proximity detection is disabled. Each output row records device time, accepted node ID (zero for none), corrected xyz in meters and rotation from identity in radians. The correction multiplies the local pose on the left. The scores use the current estimate at the final frame, without rewriting local poses or aligning trajectories afterward.

Mapping closes the database before three fresh processes open it for localization. Each starts at station 6 (zero-based) and travels six stations. The positive replay sees the original textures. The novel replay sees unrelated textures. The duplicate replay sees the same images and geometry as the positive replay in a corridor displaced by 10 m. Only the scorer knows the displacement.

A pass requires an accepted match in both positive cases, all accepted IDs correct, final errors below 15 cm and 0.05 rad, and zero novel matches. These are fixture checks. The duplicate case reports false accepts separately because the two input streams are indistinguishable. A passing run can still demonstrate unsafe matches.

## Results and Firefly recommendation

Keep OpenVINS local odometry for continuity. Evaluate RTAB-Map offline before using corrected poses on Firefly. An exact duplicate fooled the matcher for five consecutive frames, so repeated agreement alone cannot establish the robot's location. Require independent evidence such as a known start marker in ambiguous areas. Keep the map pose unavailable until localization is verified.

Two Apple M4 runs with Python 3.14.5, RTAB-Map 0.24.2_4, OpenCV 5.1.0_6, Eigen 5.0.1 and PCL 1.15 gave the same rounded errors and matches. Times below are from the second run.

| Case | Accepted frames | Local endpoint error | Map endpoint error | Wall time |
| --- | --- | ---: | ---: | ---: |
| Mapping | 25–30 to nodes 1–6 | 0.580 m | 0.052 m | 5.175 s |
| Restart | 2–6 to nodes 8–12 | 2.828 m | 0.056 m | 3.120 s |
| Unrelated images | none | 2.828 m | unavailable | 2.980 s |
| Duplicate 10 m away | 2–6, all false | 12.166 m | 9.944 m | 3.073 s |

The database used 11,653,120 bytes. Peak child RSS was 185,335,808 bytes on macOS. Times include process startup, synthetic image generation and database I/O. The first mapping run took 36.504 s. Neither run measures sustained camera throughput. The two positive final rotation errors were 0.0191 and 0.0071 rad. The assumed per-step variances (0.001 m² and 0.0001 rad²) are fixture inputs absent from the CSV.

The standalone C++ build uses no ROS. [MODULE.bazel](../../MODULE.bazel) pins patched OpenCV 5.0.0 and lacks RTAB-Map and PCL targets. Before attempting an in-process build, provide matching arm64 libraries and verify a single OpenCV ABI across dependencies. First benchmark a separate Linux arm64 replay process for CPU, peak memory, database growth and latency alongside OpenVINS. This experiment adds no production dependency.

The [physical captures](../../third_party/open_vins/README.md#firefly-measurements-on-2026-12-30) did not establish motion tracking. No synchronized moving RGB-D route or Firefly benchmark was used. Record calibrated stereo, metric depth and local poses matched by device seconds, with measured camera-to-IMU transforms and independent measurements of translation, a 90° turn and return. Repeat after restart at surveyed locations and in similar corridors. Test viewpoint changes and lighting before choosing a backend.
