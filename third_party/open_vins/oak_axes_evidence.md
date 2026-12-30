# Camera elevation and signed rotation checks for #82

The reported mount points forward horizontally. From the first 200
stationary samples of the first drive, the normalized specific force was
approximately (−0.06531, 0.98420, 0.16456) in raw IMU axes. The recorded
CAM_B transform maps (x, y, z) to (x, −z, y). It predicts **+79.80°**
elevation. The first pose independently converted to IMU up gives **+79.79°**
with that same transform. CAM_C predicts **+79.48°** from acceleration.

The 4,806 poses imply CAM_B elevations from +77.86° to +81.89°. Multiplying
all acceleration axes by one positive scale cannot change these angles.
Neither the source of the disagreement nor a replacement rotation can be
identified from that observation alone. No measured correction is applied.

Run from this directory:

```sh
uv run --no-project --with numpy --with scipy python -B -m unittest oak_axes_test oak_calibration_test
```

The rounded startup fixture reproduces the CAM_B discrepancy. Synthetic
fixtures use an upright camera and a second camera rolled by 90° to expose
axis errors. They cover a +35° turn about IMU Z and a −22° turn about IMU X,
including a nonzero initial heading and equivalent opposite quaternion
signs. Reversing either the predicted gyro or pose turn must fail. The
tests also cover double rotation, incorrect elevation and missing coverage.

These are offline checks. The physical checks in the [pre-drive procedure](README.md#check-camera-elevation-and-turn-direction-before-driving)
remain outstanding.
