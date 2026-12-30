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
