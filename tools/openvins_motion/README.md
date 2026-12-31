# Measure OpenVINS error at surveyed stops

Run from this directory with Python 3.9+ and the standard library.

```sh
python3 -m unittest -v
python3 analyze.py poses.csv motion.csv stops.csv --axis 1 0 0
```

These three CSVs are synthetic. The example has no movement before 11 s,
one missing pose during translation, 20 mm translation error, zero heading
error after the left turn and 30 mm return drift. It provides no physical
evidence.

## Supervised collection with #82

1. Obtain board permission, a reservation and an attending operator. Agree
   with #82 on the rig, route, capture versions and calibration IDs. Keep
   motors unpowered. Move the detached sensor rig by hand on a level guide.
   Use a static textured scene and secure the cable. Record each run in
   its own fresh directory. Keep the same lighting, mount and stops for at
   least three runs each before and after calibration. Save the capture log,
   device ID, calibration files and independent measurements together.
2. Mark the IMU origin on the fixture using measured offsets. Survey a
   horizontal pointer fixed to it and record its unit vector in estimator
   IMU coordinates for `--axis`. The example assumes +X. Define survey +X
   along that pointer at the start, +Y left and +Z up. Use a ruler and
   angle scale independent of the estimator. Measure the actual IMU position
   even if the turn pivot is offset. Inferring chassis travel would also
   require a surveyed chassis mount.
3. Follow the [capture instructions](../../third_party/open_vins/README.md)
   with `--output poses.csv --motion motion.csv --seconds 600 --stop-file done`.
   Wait for fresh poses and hold still for 10 s. Record start and end of
   this baseline. Translate 1 m along +X, turn left 90 degrees, undo the
   turn and slide back to the starting mark. Pause at halfway marks and
   each endpoint for at least 5 s. Record actual coordinates and signed
   counterclockwise heading relative to start at every pause. Finish with
   another stationary hold and run `touch done`.
4. During each hold record the last complete `device_s` from
   `tail -n 2 motion.csv` twice, a second apart. Check it advances live,
   confirm the capture is keeping up and select an exposure safely inside
   the hold. Discard ambiguous timings. Keep the observation log. Use
   the [stops.csv](stops.csv) header and start at zero displacement and
   heading. Include conservative absolute bounds for relative 3D distance
   and heading in meters and degrees. Add start and endpoint reading errors,
   pointer alignment effects, offset uncertainty and possible movement
   during timing uncertainty. For example, two 2 mm position bounds and
   1 mm possible movement give 5 mm before alignment effects.
5. Run the command above with the recorded files and measured axis, saving
   stdout to JSON. Use one capture per comparison. Exact increasing device
   seconds catch unmatched clocks but cannot detect reused timestamps from
   another run. Never align by row number or fit the route to the estimates.

## Interpret the JSON

Each row compares a stop with the first pose. The reference array follows
the stops header after device time. The tool projects the pointer onto the
horizontal plane using the transpose of the global-to-IMU JPL rotation.
It removes starting yaw and translation. Report 3D error, wrapped signed
heading error (estimate minus reference), stationary change and final
return error for each run. Report the spread across repetitions. The ranges
propagate only the supplied reference bounds. CSV poses lack covariance.

Between successive stops (excluding the earlier exposure), compare gyro
peaks and median point displacement with the still baseline. Expect image
motion in translation and increased angular speed during turns. Peaks
cannot give signed angle and pixels cannot give meters. Investigate a flat
pose during independently confirmed movement even when initialized is true.
That flag only indicates a full visual update has occurred.

Report missing poses, usable flow counts, initialized rows and longest
frame and pose intervals per leg (clipped to its boundaries). Compare with
the nominal 1/15 s frame period. Missing exposures can affect both files.
A null estimate means no pose at that stop. A null flow summary means no
frames had ten tracks. Neither establishes zero motion. These checks cannot
establish continuous tracking between observations.

## Decide whether a calibration meets measured limits

Use `accept.py` for paired replays. It needs NumPy, SciPy and the
reviewed calibration sources from either of these commits.

| Commit | Directory in that checkout | Required files |
| --- | --- | --- |
| #97 `8667486` | `infrastructure/tools/calibration/oakd` | `axes.py`, `calibration.py` |
| #82 `a267ee5` | `third_party/open_vins` | `oak_axes.py`, `oak_calibration.py`, `oak_compare.py` |

From this directory set `OAK_AXES` to one of those directories. The report
checks the SHA-256 of every required file before loading the offline code.
Missing, mixed or modified sources make acceptance inconclusive. No board
connection or capture module is needed.

```sh
export OAK_AXES=/path/to/homebot/infrastructure/tools/calibration/oakd
python3 -B -m unittest -v
python3 -B accept.py survey.json --axes "$OAK_AXES" > report.json
```

To check the calibration code itself, run
`python3 -B -m unittest infrastructure.tools.calibration.oakd.tests.test_axes`
from the #97 checkout root or `python3 -B "$OAK_AXES/oak_axes_test.py"`
for #82.

Without `OAK_AXES` the paired fixture tests skip. Without the pinned
sources or their dependencies the report cannot pass. The existing
`analyze.py` command still works on its own.

### Minimum capture checklist

1. Copy [example.json](example.json). All paths are relative to the
   manifest. Record original and candidate calibration IDs and the lowercase
   SHA-256 of every recording used to fit them (`shasum -a 256 file.bin`).
   The fit run, fitted −7.7° and rough 5–10° downward tilt are diagnostic
   only. Survey optical elevation independently for each camera. Positive
   points up. Fill `elevation_deg` with [degrees, absolute uncertainty].
2. Agree on limits before opening validation data. The example proposes
   10 mm drift over each 60 s hold, 50 mm error at 1 m and on return,
   3° error for each ±90° yaw and 2° for a 20° pitch. These are configurable
   engineering proposals. Supply the missing elevation, clock uncertainty,
   maximum frame interval, maximum successive position change and repeat
   spread limits from the intended use. Set `frozen` only after agreement.
3. Under the supervision and permission requirements above, collect at
   least three independent trials on the same device and unchanged mount.
   Give each its own survey ID, raw binary digest and files. Retain raw
   stereo and IMU recordings, motion CSV and survey notes. Use #82 to replay
   each recording with both calibrations. Save both binaries and separate
   pose CSVs. The tool compares frame times and stereo image digests.
   Keep the source logs to verify which calibration produced each CSV.
4. Record an initial rest of at least 400 IMU samples through the first
   pose. Mark its end with `bias_end_s`. Allow initialization motion, then
   start a separate stationary baseline after a full visual update. Record
   eight stops in order. Each array uses the seven columns of
   [stops.csv](stops.csv), including both positive uncertainty bounds.
   Survey the IMU origin, accounting for pivot offsets. Use the horizontal
   projection of CAM_B forward as starting +X. Verify the mapping from
   survey time to device seconds independently, retaining the sync events.
   Supply its positive worst error in `time_bound_s` and include timing,
   mounting and origin errors in all reference bounds.
5. Mark `start` and `still` around the first hold, `forward` after straight
   travel, `left` after positive yaw, `right` after undoing yaw, `home` after
   returning, `rest` after the final hold and `pitch` after pitching up.
   Use continuous signed survey headings. Independently confirm both holds.
   For each camera supply `turns_deg` arrays [rx, ry, rz, angular uncertainty]
   for forward→left, left→right and rest→pitch. Measure the right-hand
   rotation vector in that camera's starting axes using a fixed target.
   Account for pitch when expressing chassis yaw. The tool requires
   approximately opposite yaw vectors and a distinct pitch axis.
6. Set the survey, held-out, timing and stationary flags only when supported
   by observations. Duplicate the trial object for each actual run. A
   declaration cannot prove independence, clock alignment or file provenance.
   Do not fill missing measurements with targets. Keep the manifest and
   recordings alongside the JSON report.

### Read the verdict

Exit 0 means pass, 1 means fail and 2 means inconclusive. Inspect each
trial's original and candidate checks, route measurements and candidate
minus original error deltas. Acceptance uses absolute candidate limits.
The report compares both gyro and pose rotations with independent vectors.
It scores the worst excursion from the first pose of each stationary hold.
Repeat spread is the range of error magnitudes across trials, with the
two largest uncertainty bounds added. Opposite errors of equal size have
zero magnitude spread, so also inspect signed headings and positions.

An upper bound at or below the limit passes. A lower bound above it fails.
Overlap, missing limits, incomplete coverage and ambiguous observations
are inconclusive. A supported failure remains visible alongside missing
checks. Unpaired, reused fit or unverified trials are diagnostic only.
A missing binary can still allow diagnostic route comparisons when an
independently verified unit vector `forward_imu` is supplied in that replay
object. Inspect image displacement and gyro peaks for consistency on each
leg. Neither can serve as an independent distance measurement.
