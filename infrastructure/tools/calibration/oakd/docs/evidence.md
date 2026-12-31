# Camera elevation and signed rotation checks for #82

The initial check assumed a horizontal mount. The operator later estimated a 5–10° downward tilt. From the first 200
stationary samples of the first drive, the normalized specific force was
approximately (−0.06531, 0.98420, 0.16456) in raw IMU axes. The recorded
CAM_B transform maps (x, y, z) to (x, −z, y). It predicts **+79.80°**
elevation. The first pose independently converted to IMU up gives **+79.79°**
with that same transform. CAM_C predicts **+79.48°** from acceleration.

The 4,806 poses imply CAM_B elevations from +77.86° to +81.89°. Multiplying
all acceleration axes by one positive scale cannot change these angles.
Neither the source of the disagreement nor a replacement rotation can be
identified from that observation alone. No measured correction is applied.

Run from the repository root:

```sh
uv run --no-project --with numpy --with scipy --with opencv-python-headless python -B -m unittest discover -s infrastructure/tools/calibration/oakd/tests
```

The rounded startup fixture reproduces the CAM_B discrepancy. Synthetic
fixtures use an upright camera and a second camera rolled by 90° to expose
axis errors. They cover a +35° turn about IMU Z and a −22° turn about IMU X,
including a nonzero initial heading and equivalent opposite quaternion
signs. Reversing either the predicted gyro or pose turn must fail. The
tests also cover double rotation, incorrect elevation and missing coverage.

These are offline checks. The physical checks in the [pre-drive procedure](../README.md#check-camera-elevation-and-turn-direction-before-driving)
remain outstanding.

## What we tested on the tilt recording

The original 65-second capture used the capture function now in `capture.py` with extra flow
logging. The first fit was a one-off Python analysis. To repeat it with
`rotation.py`, use the following command from `infrastructure/tools/calibration/oakd`
with the original private recording as `$run/fit.bin`. These timestamps
apply only to that recording.

```sh
uv run --no-project --with numpy --with scipy --with opencv-python-headless \
  python -B rotation.py "$run/fit.bin" --start 31.9 --end 38 --still-end 10 > "$run/rotation.json"
```

For this diagnostic only, we used the same tilt data as both `fit.bin` and
`motion.bin` in the [replay steps](../../../../../third_party/open_vins/README.md#replay-an-oak-d-recording).
Keep those inputs separate for an actual validation. We did not run Kalibr.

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
   in `T_cam_imu` in the profile. Set `gyro_bias` and `accel_bias` to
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

To reproduce the table from the replay binaries and CSVs, use the
following snippet from `infrastructure/tools/calibration/oakd`. The time windows are specific
to this recording. Pick stationary windows from the log for any other run.

```sh
uv run --no-project --with numpy --with scipy python -B - "$run" <<'PY'
import sys
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from calibration import cameras
from axes import elevation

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
