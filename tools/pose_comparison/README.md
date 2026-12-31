# Compare poses from one OAK-D Lite recording

Only OpenVINS produced poses in the device-free test below. There is no physical ranking.
The drive with metre-scale jumps retained IMU and flow summaries but no stereo pixels.
The factory rotation suggests a view about 80° upward despite a forward-facing camera.
Keep the recorded transform until an independent measurement resolves that discrepancy.

## Reproduce on a Mac or Linux host

Run from the checkout root. Use a new private directory for each result.
The optional `--probe` starts three isolated processes. **Basalt can crash** on
the first stereo pair. The parent keeps the other results and saves each log.
Leave out that flag for normal OpenVINS analysis.

```sh
bazel build --lockfile_mode=off -c opt //third_party/open_vins:live
uv venv --python 3.12 .venv
uv pip install numpy depthai==3.13.0 rerun-sdk==0.47.0
.venv/bin/python -m unittest discover -s tools/pose_comparison
live=bazel-bin/third_party/open_vins/live
work=$(mktemp -d)
.venv/bin/python - "$live" "$work/example.bin" <<'PY'
import runpy, sys
from pathlib import Path
fixture = runpy.run_path("third_party/open_vins/live_test.py")
Path(sys.argv[2]).write_bytes(fixture["CALIBRATION"] + fixture["measurements"]())
PY
.venv/bin/python tools/pose_comparison/compare.py "$work/example.bin" "$work/run" \
  --live "$live" --probe --still 1.1 4 --rrd
cat "$work/run/report.json"
.venv/bin/rerun rrd verify "$work/run/paths.rrd"
.venv/bin/rerun "$work/run/paths.rrd"
```

### Observed on Apple silicon with DepthAI 3.13.0

The synthetic fixture has 80 pairs over four seconds at 20 Hz and a 200 Hz IMU.
It turns 0.2 radians after three stationary seconds. These are one run's
process CPU seconds and peak resident bytes from wait4, including startup.

| Child | What happened | CPU s | Peak bytes |
| --- | --- | ---: | ---: |
| optimized live | 60 pose rows, 17 initialized | 0.788 | 36634624 |
| BasaltVIO | SIGSEGV in BasaltVIO::initialize calling DeviceBase::getCalibration | 0.185 | 143376384 |
| RTABMapVIO | startup rejected because Sync has no assigned device | 0.446 | 151519232 |
| RTABMapSLAM | started only, no rectified image, metric depth or odometry supplied | 0.758 | 152780800 |

Only the first row measures a completed estimator run. OpenVINS skips output
until initialization time is available and the state timestamp equals the
exposure. Twenty leading exposures had no row, 43 rows had initialized=0,
and no later rows were missing. The first initialized pose was at 4.198 s.
No initialized stationary samples were available, so drift is null.
The last 17 rows had no consecutive displacement over 0.5 m.

Basalt received host queues with host synchronization, explicit pipeline
calibration and IMU extrinsics. The probe assumes camera-to-IMU for the
inverse left transform and uses the left camera as the common image frame.
It batches IMU through the first sample after each exposure and sleeps 50 ms
per pair. Any emitted transforms stay in the log until direction, units,
timing and frame are verified. The RTAB probes disable external features
and test startup only. Neither RTAB node takes this stereo stream directly.
The results apply to this host and configuration. Firefly execution is untested.

## Compare a private capture

Use the binary stream from #82 or its calibrated equivalent.
In `infrastructure/tools/calibration/oakd`, the recording command is
`python calibration.py record FILE SECONDS`.
Two ASCII rows give fx fy cx cy and row-major IMU-to-camera
3×4 transforms in metres. I records give device seconds, gyro rad/s and
acceleration m/s². Each F line gives left mid-exposure seconds followed
by two 640×400 grayscale byte planes, left first, already undistorted by
`capture.py` in that directory. The right exposure shares this time after
the 1 ms pairing check. The stream ends with E and a newline. Preserve the exact bytes,
calibration provenance and SHA256 for each trial. Do not publish recordings.

```sh
.venv/bin/python tools/pose_comparison/compare.py capture.bin new-output \
  --live "$live" --odom other.csv --corrected slam.csv --rrd \
  --still 10 11 --stops stops.csv --axis 1 0 0 --jump 0.5
```

All switches are optional except that a run or CSV is required. Replace
the example times and measured direction. Repeat --odom or --corrected for
more streams. Verify the original capture digest for each external CSV
yourself. Matching timestamps alone cannot prove that the images match.
Use #87 columns in increasing order, one row per available exposure.

```text
device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized
device_s,x_m,y_m,z_m,heading_deg,bound_m,bound_deg
```

Convert external poses to the IMU origin in local Z-up metres, with a unit
Hamilton quaternion rotating IMU vectors into local axes (same numeric
components as OpenVINS global-to-IMU JPL). Use 0 or 1 for initialized.
In Rerun select device_s. Paths use independent local origins and yaw.
Use separate spatial views for odom and corrected if coordinates differ.
Segments end at missing or uninitialized rows. Initialization alone cannot
establish tracking health. Gap endpoints are inclusive exposure times.
Missing camera exposures upstream of the recording are invisible here.
Jumps use adjacent initialized positions only. The stationary metric is
maximum distance from the first initialized sample in the declared interval.

Survey IMU positions and a fixed pointer independently. Supply its measured
unit vector in IMU coordinates. Use exact exposure times at stops. The first
stop sets position and yaw. Each later stop reports signed net turn from
the first (positive left, wrapped to ±180°), estimated minus reference
heading, and Euclidean displacement error. Returning to the identical
surveyed coordinates also reports return error. Bounds are supplied
uncertainties, never subtracted. Missing stops remain unavailable. A separate
provisional table may include pre-initialization rows. Without stops there
is no accuracy estimate. Shared sensor agreement cannot establish accuracy.

## Smallest follow-up with an authorized connected device

No virtual device was exposed by the tested Python bindings.
[Luxonis holistic replay](https://docs.luxonis.com/software-v3/depthai/tutorials/holistic-record-replay)
requires its own calibration, camera features and source messages and
sends data to a device. It cannot directly load the #82 stream.

1. With separate approval, test a device-backed pipeline on the original
   calibrated OAK. Try the same Basalt input queues with device calibration
   available. Check effective intrinsics and IMU transforms against the file.
   Device calibration may override the supplied values.
2. For a new acquisition, record Camera and IMU together and replay just
   once. Feed the same undistorted planes and paired IMU samples to both
   consumers. Save sequence, exact left exposure time, SHA256 of each
   left and right plane and ordered IMU values at each input. Compare
   counts and every tuple before accepting a paired run. Reject dropped,
   re-timed or altered data. Confirm transform direction on known turns.
3. For RTABMapVIO derive rectification and registered metric depth from
   those pairs using measured calibration. Save the parameters and match
   depth by exposure. Feed SLAM the same rectified stream, depth and
   verified odometry. Report these derived inputs separately. Export
   corrected and raw trajectories separately after checking frame and time.

Connected replay of identical inputs remains unverified. No board or
motor commands are included.
