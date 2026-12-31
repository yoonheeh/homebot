# OpenVINS poses over Zenoh

Subscribe to `homebot/openvins/pose/v1`. Each sample is one UTF-8 JSON object.
This example replays a CSV row before the first full visual update.

```json
{"version":1,"stream_id":"95bc518c2949413982c6ad473993e25c","seq":0,"source":"replay","device_s":3.048,"frame":"openvins_local","child_frame":"imu","position_m":[0,0,0],"q_global_to_imu_jpl_xyzw":[0,0,0,1],"initialized":false,"tracking":"unknown","position_variance_m2":null,"orientation_variance_rad2":null}
```

- Run one publisher per key. Each invocation generates a new UUID (32 hex digits).
  On change, discard the old trajectory and reset sequence and time comparisons.
  Sequence starts at zero. Gaps indicate missed samples. Only accept increasing
  sequence and device time within a run. Device seconds identify left exposure,
  not Unix time. Use local monotonic time since the last accepted sample for
  silence detection. This cannot measure network delay or detect a queued backlog.
- `source` is `live` or `replay`. A fresh sample means the estimator advanced.
  `initialized` mirrors the CSV flag. Even true only establishes that a full
  visual update has occurred. Current visual tracking remains unknown.
- Live variance arrays give xyz diagonal entries of the filter's marginal
  covariance for local position and small IMU attitude errors respectively.
  They omit correlations and mounting uncertainty. CSV replay has neither
  estimate. Null means unavailable, never zero.

## Locate the chassis

The origin and yaw of the local world G belong to this run. Position is
the IMU origin in G. For quaternion vector v and scalar w, compute
R_IG = (w² − v·v)I + 2vvᵀ − 2w[v]×, where [v]×a = v × a.
Transpose to obtain R_GI. A Hamilton xyzw library applied directly to the
same four numbers gives R_GI.

Measure the chassis origin relative to the IMU in IMU axes (t_IC in meters)
and the chassis unit axes expressed in IMU axes (columns of R_IC).
Then R_GC = R_GI R_IC and p_GC = position_m + R_GI t_IC.
If measured in reverse, transpose R_CI and use t_IC = −R_CIᵀ t_CI.
Camera EEPROM extrinsics do not locate the chassis. Leave poses in IMU
coordinates until the mount is measured.

## Try the subscriber without a camera

From `third_party/open_vins` run this in one terminal.

```sh
uv run --no-project --with eclipse-zenoh==1.10.2 python pose_stream.py subscribe --timeout 1
```

After `listening`, run this in another terminal in the same directory.
The included CSV is synthetic. Replace it with a recorded CSV to replay
that run at its original device time intervals.

```sh
uv run --no-project --with eclipse-zenoh==1.10.2 python pose_stream.py replay poses_example.csv
sleep 2
uv run --no-project --with eclipse-zenoh==1.10.2 python pose_stream.py replay poses_example.csv
```

Expect `fresh` with increasing sequence numbers, `stale` after a second
of silence, then `restart` with a new stream ID and subsequent `fresh`
samples. The subscriber also reports silence while waiting for the first
pose. Default Zenoh peer discovery must work between the processes.
Late subscribers can miss the beginning of a run.

## Publish during capture

Follow the [Firefly build and reservation instructions](README.md#live-stereo-and-imu-on-firefly).
For standalone capture, copy `infrastructure/tools/calibration/oakd/capture.py`
and `pose_stream.py` alongside `oak_live.py` and `live`. Start the subscriber
first. Use a fresh CSV filename on each run.

```sh
/home/firefly/.local/bin/uv run --no-project --with eclipse-zenoh==1.10.2 --with depthai==3.13.0 --with opencv-python-headless python oak_live.py --zenoh --seconds 60 --output poses.csv
```

The estimator flushes each CSV row before writing the same fields and six
variances to a separate pipe. A blocked publisher can slow capture and a
publisher failure can end the run. Omit `--zenoh` for independent CSV capture
without installing Zenoh.

For example, the last sample from a host test with synthetic rotation was

```json
{"version":1,"stream_id":"902c4344259744d2b3cfb07411111ab2","seq":59,"source":"live","device_s":4.998,"frame":"openvins_local","child_frame":"imu","position_m":[0,0,1.4504278581289008e-15],"q_global_to_imu_jpl_xyzw":[0,0,-0.9950489895698953,0.09938565467878366],"initialized":true,"tracking":"unknown","position_variance_m2":[0.0027517548518834014,0.0027517548518833745,0.00275077996688784],"orientation_variance_rad2":[4.2716780472906e-6,4.271678047290623e-6,0.00040008039787820904]}
```
