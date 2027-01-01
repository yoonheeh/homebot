# Calibrate an OAK-D Lite offline

Create **`rotation.json`** for one OAK-D Lite and test it on a second
recording. Install `uv` on the capture and analysis machines. You can
generate the profile without building an estimator. The profile only
changes the replayed stream. Nothing here flashes the camera.

- Already have a profile? Start at [Replay a recording](#replay-a-recording).
- To correct sensor bias and scale, use [Fit a stationary profile](#fit-a-stationary-profile).
  That produces a separate file. It cannot estimate camera alignment.
- For the measured results and fitting algorithm, see the
  [tilt experiment](docs/evidence.md#what-we-tested-on-the-tilt-recording).

## Record two independent motions

Reserve the camera and disable the motors. Secure the camera in a fixture
that you can turn by hand. Keep the cable slack. Choose a well-lit, static
scene with texture at several distances in both camera views. Allow about
460 MB per minute. Use a new private directory for each device and setup.
Keep the device ID, firmware and mount measurements with your recordings.

From the repository root on the capture machine, run these commands in one
Bash session. Save the printed directory path.

```sh
cd infrastructure/tools/calibration/oakd
umask 077
run=$(mktemp -d "$HOME/oak-run.XXXXXXXX")
echo "$run"
oak_calibrate() {
  uv run --no-project --with depthai==3.13.0 --with opencv-python-headless \
    --with numpy python calibration.py "$@"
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
remaining commands start in `infrastructure/tools/calibration/oakd` and set `run` to its
absolute path on that computer.

## Generate the rotation profile

Find the times of the stationary and moving portions of `fit.bin`.
Use **device seconds** from column 1. The following commands print the
first and last samples and the peak angular speed in rad/s each second.

```sh
uv run --no-project --with numpy python calibration.py extract "$run/fit.bin" > "$run/fit.csv"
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
  python -B rotation.py "$run/fit.bin" --still-end "$still_end" \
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

## Replay a recording

From this directory, set `run` to the absolute path of the folder holding
the input recording and profile. Use a new output name to keep older runs.

```sh
uv run --no-project --with numpy python calibration.py replay \
  "$run/motion.bin" "$run/rotation.json" > "$run/candidate.bin"
```

The original `motion.bin` is the baseline. The new `candidate.bin` contains
the corrected camera headers and the same stereo and IMU measurements
when using the rotation-only profile. Keep diagnostics on stderr separate
from the binary data. For a stationary profile, substitute `profile.json`
for `rotation.json`.

To compare pose estimates, follow [OpenVINS replay](../../../../third_party/open_vins/README.md#replay-an-oak-d-recording).
That example builds the estimator, regenerates the corrected stream and
writes `baseline.csv` and `candidate.csv`. Use a fresh output path if needed.
Return here to [check the measured turns](#check-camera-elevation-and-turn-direction-before-driving).
Other estimators need an adapter for their coordinate conventions and inputs.

## Inspect the recorded calibration

Run `head -n 2 "$run/motion.bin"` to see the two camera headers. Each
contains `fx fy cx cy` followed by a row-major 3×4 IMU-to-camera transform.
[capture.py](capture.py) reads the user EEPROM with `dev.readCalibration()`.
For each camera it reads the 640×400 intrinsics, undistorts the images and
converts the translation from `getImuToCameraExtrinsics(socket, False)`
from centimetres to metres. Keep the capture log for distortion coefficients.
The comparison tool labels this baseline `factory`. To verify the separate
factory copy, compare against `device.readFactoryCalibration()` when available.
See the [Luxonis EEPROM example](https://docs.luxonis.com/software-v3/depthai/examples/calibration/calibration_dump).

## Fit a stationary profile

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

## Estimate geometry and timing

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

## Check camera elevation and turn direction before driving

The camera looks along optical +Z, with +X right and +Y down. Measure the
actual mounting pitch. Use a negative elevation for a downward tilt. A resting
accelerometer measures specific force pointing up. Rotate its mean once
with the IMU-to-camera matrix in the recording. The elevation is the angle
of that vector above the camera XY plane. Camera roll cannot change it.

`axes.py` also computes up from the first pose. OpenVINS writes a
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
uv run --no-project --with numpy --with scipy python -B axes.py "$run/candidate.bin" "$run/candidate.csv" \
  --camera B --still-end 8 --elevation 0 --tolerance 1 --turn 10 12 0 -35 0
```

The command subtracts the initial gyro mean and integrates angular rates.
It checks the resulting rotation and the relative pose rotation against
the same measured turn. Use turns clearly separated from 0° and 180°.
An out-of-tolerance result exits nonzero. Stop and resolve failures before
driving. Passing does not establish translation accuracy or visual tracking.
Check the visual update flag and retain the independent translation,
90° turn and return checks.

Run the offline checks from the repository root without a camera.

```sh
uv run --no-project --with numpy --with scipy --with opencv-python-headless \
  python -B -m unittest discover -s infrastructure/tools/calibration/oakd/tests
```

See the [offline regression results](docs/evidence.md) for the measured
elevation discrepancy and synthetic fixtures.

## Record once and replay the original stereo and IMU samples

For a camera-free check, run from the repository root in Bash. This synthetic
fixture rolls in place in front of a textured plane. It tests data handling
and estimator startup. It cannot establish real calibration, loop closure,
driving accuracy, mount rigidity or Firefly performance.

```sh
umask 077
work=$(mktemp -d)
oak=infrastructure/tools/calibration/oakd
offline() {
  uv run --no-project --python 3.12 --with numpy --with opencv-python-headless python "$@"
}
offline "$oak/synthetic_dataset.py" "$work/run"
offline "$oak/dataset.py" validate "$work/run"
offline "$oak/dataset.py" export "$work/run" "$work/replay.bin"
bazel build -c opt --lockfile_mode=off //third_party/open_vins:live
bazel-bin/third_party/open_vins/live "$work/poses.csv" < "$work/replay.bin"
```

For supervised capture after a separate board reservation, append
`--dataset "$run/original"` to **one** existing `calibration.py record` or
[`oak_live.py`](../../../../third_party/open_vins/README.md#live-stereo-and-imu-on-firefly)
command. For standalone live use, also copy `dataset.py` and `calibration.py`
next to `capture.py`. Use a new private directory and keep the dataset,
identifiers, logs and derived files local. The recorder starts no motor
controller. Leave manual driving independent.

Budget about 461 MB per minute for original images **in addition** to the
usual outputs. Check free space for the planned duration, including temporary
storage for export. The writer checks for 64 MiB free before starting and
before each pair. It stops recording on storage failure or a full 128-event
queue. Only a clean drain replaces the partial manifest with a complete one.
Use the stop file for a normal live stop. Treat interrupted or incomplete
directories as diagnostic data. Validation checks both SHA-256 digests,
sequence and timestamp order, IMU coverage indices and output selections.
Inspect `streams` for missing sequences and maximum gaps, `rejected_images`
for pairing failures and `clipped_pairs` for missing corrected IMU coverage.

### Reload a private recording from another worktree

Keep each recording under `$XDG_DATA_HOME/homebot/datasets` (default
`~/.local/share/homebot/datasets`). To use an existing library in the old
location, set `HOMEBOT_DATASETS="$HOME/.local/state/homebot/datasets"`
and export it before running the script.
Each name must start with a letter or digit and may also include dots,
underscores and hyphens. For example, to save an existing completed run,
set `source_run` to the folder containing `dataset/manifest.json` and
`dataset/samples`. Copy the whole run so its logs stay with it.

```sh
umask 077
source_run=/path/to/completed/run
library="${HOMEBOT_DATASETS:-${XDG_DATA_HOME:-$HOME/.local/share}/homebot/datasets}"
mkdir -p "$library"
mkdir "$library/first-loop" && cp -R "$source_run/." "$library/first-loop/"
```

From any checkout containing this script, run the following command.
It builds OpenVINS with Bazel, uses uv to export the recording with its
saved calibration, and replays it without a camera or robot. Export
checks both dataset digests. Allow space for two temporary streams
roughly the size of the original recording.

```sh
scripts/replay_oak_dataset.sh first-loop
```

Each invocation prints a new private directory under
`$XDG_STATE_HOME/homebot/replays` (default `~/.local/state/homebot/replays`).
Look there for `poses.csv` and
`openvins.log`. The script removes the temporary binary on exit.
An incomplete export or failed estimator run does not produce a final CSV.
Keep the original poses for comparison. Different builds can produce
different initialization times and pose estimates from the same inputs.
Compare shared device timestamps and check the initialization flag before
measuring position differences.

Set `HOMEBOT_DATASETS` to use another library. Relative paths resolve from
the repository root. Git ignores `/datasets/` there for local scratch copies.
Keep recordings, device identifiers, profiles and replay output private.
The library is shared by worktrees on this machine. Git cannot restore
these files on another machine, so back them up separately.

### Read version 1

`manifest.json` describes the run, versions, settings, links and geometry.
`original` holds device intrinsics, distortion and IMU-to-camera matrices
in CAM_B/C order before the selected profile. Factory EEPROM bytes are hex
when available (null on read failure). Active matrices include the selected
profile. Translations are meters. Never assume the mount or profile is exact.

`samples` contains newline-delimited JSON arrays. Each `pair` line is followed
immediately by two 640×400 GRAY8 planes, left then right, before remapping.
Use `dataset.events(root, dataset.validate(root))` and consume the iterator
to the end to check the digest.

- `pair` stores left device seconds and sequence, right device seconds and
  sequence, cumulative IMU readings consumed and synchronized host seconds
  for the left frame. Both exposure times use the middle of exposure.
- `imu` stores accelerometer device seconds and sequence, gyro device seconds
  and sequence, then raw gyro XYZ in rad/s and accelerometer XYZ in m/s².
  The BMI270 capture requires matching device times.
- `emit` identifies each OpenVINS input by exact left device seconds.
  Join poses and motion by this value within a run. `depth` gives that
  timestamp, busy/throttled/published status and the published sequence
  when applicable. Publishing does not guarantee downstream receipt.

Export remaps originals once and applies the recorded profile once. To
replace it, export to another new file with `--profile other.json`. Compare
the same run and sample digest, report lost coverage at each edge and use
common timestamps for paired comparisons. Do not correct the export again.

### Supervised loop protocol

1. With the board reserved, measure free space, elapsed time, CPU, memory,
   output bytes, sequence losses, skew rejects and depth skips on equal
   short trials with recording off and on. Check mount movement before and
   after each trial. Resolve unexplained losses before a longer drive.
2. Mark start position and heading and an intermediate location. Record
   independent measured positions and angles, reference frame, instrument
   resolution, repeatability and mounting uncertainty. Hold still for at
   least ten seconds at startup and finish. Revisit the intermediate mark
   and return to the same start position and heading under supervision.
3. Record device times at each hold. Compare position and wrapped heading
   return errors before and after correction against the independent
   measurements and their uncertainty. Score proposed matches against
   marked revisits, including missed visits and false matches elsewhere.
   A physical revisit alone does not establish a detected loop closure.

## Compare two grid resolutions on identical inputs

Run from the repository root in Bash with `mapping/live.py` (#106) and
`scripts/check_mapping_replay.py` (#103) in the same checkout. The second
file is only needed to verify the saved recordings. No viewer is required.

```sh
umask 077
work=$(mktemp -d)
bazel build --lockfile_mode=off -c opt //third_party/open_vins:live
cp bazel-bin/third_party/open_vins/live "$work/live"
compare_oak() {
  PYTHONPATH="$PWD:$PWD/third_party/open_vins" uv run --no-project --python 3.12 \
    --with numpy --with opencv-python-headless --with eclipse-zenoh==1.10.2 \
    --with 'rerun-sdk[catalog]==0.47.0' --with psutil python -P "$@"
}
compare_oak -m infrastructure.tools.calibration.oakd.synthetic_dataset "$work/run"
for size in 0.1 0.25; do
  compare_oak third_party/open_vins/dataset_mapping.py \
    "$work/run" "$work/map-$size" --live "$work/live" --floor-m -0.4 \
    --resolution "$size" --rrd
done
```

For an actual run substitute the validated directory and an independently
measured floor height in OpenVINS coordinates. No camera, publisher or motor
process is used. Omit `--rrd` and the Rerun dependency if you only need
`poses.csv` and `metrics.json`. The mapper imports Zenoh even for local use.
Allow temporary space for two replay streams during export.

To verify both recordings, run this in the same shell. The reader starts a
temporary loopback server. The CSV preserves the exact device seconds and
initialization flag for each position. Use the Rerun `device_s` timeline
to correlate positions, depth and grid images.

```sh
compare_oak - "$work/map-0.1" "$work/map-0.25" <<'PY'
import json
import sys
from pathlib import Path
from scripts.check_mapping_replay import read_recording

for directory in sys.argv[1:]:
    root = Path(directory)
    summary = json.loads((root / "metrics.json").read_text())
    rows = read_recording(root / "mapping.rrd")
    for key, column in [
        ("poses", "/position:Points3D:positions"),
        ("depths", "/depth:DepthImage:buffer"),
        ("grids", "/grid:Image:buffer"),
    ]:
        count = len(rows[column].drop_null())
        assert count == summary[key] and count > 0, (key, count)
        print(directory, key, count)
PY
```

Check that `run` and `samples_sha256` agree before comparing the two reports.
Count raw pairs, emitted frames, pose rows and initialized rows separately.
Offline replay recomputes depth from the original images for every pose row,
including rows before visual initialization. Only initialized poses enter
the mapper. Live worker skips remain in the dataset for comparison.
All startup delays start at the first left exposure. `first_pose_s` measures
the delay to the first CSV row. `first_visual_ready_s` measures the delay
to the first row with `initialized=1`. `init_s` retains this second meaning.
Missing milestones are null. The first grid can arrive later still.
After the first grid, stale time counts portions of gaps beyond 0.5 seconds
through the final pair, in device time. Maximum consecutive position step
and signed final minus initial Z use initialized poses. Elapsed wall time
includes validation, export, OpenVINS, depth, mapping and optional recording.
A run without grids reports missing coverage and exits unsuccessfully.

On one synthetic roll, both resolutions produced 60 pose rows and depth images
from 80 pairs. The first pose arrived after 1.00 s and the first visually
initialized pose after 3.15 s. Only 17 rows were initialized, yielding 17 grids. The first
3.15 of 3.95 seconds lacked grids, with zero later stale time. Maximum step
was 0.238 mm and Z changed by −0.00098 mm. Host elapsed times were 2.20 s
and 2.11 s respectively. Single runs cannot establish a speed advantage.
This fixture does not translate or revisit a location. It cannot test
return error, actual wheel motion, false loop matches or live latency.
