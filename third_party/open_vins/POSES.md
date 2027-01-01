# Publish and read OpenVINS poses and stereo depth over Zenoh

Use this guide to connect a viewer or mapper to a running estimator,
or [test a subscriber with a CSV replay](#try-the-subscriber-without-a-camera).
It describes the messages, their coordinate frames and how to match a
depth image to a pose.

On Firefly, `oak_live.py` creates the DepthAI pipeline. `capture.py` starts it and sends
stereo images and IMU measurements through a local pipe to the OpenVINS
`live` executable, which writes poses to CSV. The raw sensor streams stay
on Firefly in this setup.

- Add [`--zenoh`](#publish-during-capture) to publish the estimated IMU
  pose through `pose_stream.py`.
- Add [`--zenoh --metric-depth`](#publish-synchronized-metric-depth) to
  also publish depth computed by `metric_depth.py` from the same stereo
  pairs. Match messages by `generation`, `stream_id` and `device_s`.

## Read a pose

Subscribe to `homebot/openvins/pose/v1`. Each sample is one UTF-8 JSON object.
This example replays a CSV row before the first full visual update.

```json
{"version":1,"stream_id":"95bc518c2949413982c6ad473993e25c","generation":1,"seq":0,"source":"replay","device_s":3.048,"frame":"openvins_local","child_frame":"imu","position_m":[0,0,0],"q_global_to_imu_jpl_xyzw":[0,0,0,1],"initialized":false,"tracking":"unknown","position_variance_m2":null,"orientation_variance_rad2":null}
```

- Run one publisher per key. Each invocation generates a new UUID (32 hex digits).
  On an accepted restart, discard the old trajectory and reset sequence and time comparisons.
  Sequence starts at zero. Gaps indicate missed samples. Only accept increasing
  sequence and device time within a run. Device seconds identify left exposure,
  not Unix time. Use local monotonic time since the last accepted sample for
  silence detection. This cannot measure network delay or detect a queued backlog.
- `source` is `live` or `replay`. A fresh sample means the estimator advanced.
  `initialized` mirrors the CSV flag. Even true only establishes that a full
  pass through the visual update routine has completed. It does not
  guarantee any feature corrected the state or that tracking is healthy.
- The first output pose confirms IMU initialization. During live capture,
  `zero_velocity_update` reports whether OpenVINS applied the stationary
  constraint at that exposure. A false result does not prove motion. CSV
  replay and older publishers omit this flag, so the decision is unknown.
- Live variance arrays give xyz diagonal entries of the filter's marginal
  covariance for local position and small IMU attitude errors respectively.
  They omit correlations and mounting uncertainty. CSV replay has neither
  estimate. Null means unavailable, never zero.

## Order publisher restarts

Use one publisher account and a persistent state directory per feed. Each
capture or replay command reserves a positive integer `generation` up to
2⁶³ − 1 in `$XDG_STATE_HOME/homebot/openvins-generation` (default
`~/.local/state/homebot/openvins-generation`). The publisher locks and
updates the counter before publishing. Gaps are fine. Keep the counter
when upgrading, and ensure the directory is writable. A corrupt counter
stops publishing. Only restore it from a known current backup.

Require the same generation for the same UUID. Switch to a different UUID
only with a higher generation. This prevents delayed packets from replacing
a newer stream, even if the receiver missed the previous run entirely.
Without publisher confirmation a new receiver has no ordering information until it sees its first run.
Older senders without generations retain UUID-only behavior until the
receiver accepts a numbered run. Use an isolated endpoint for a replay
on another machine. Its counter is independent of the robot's.
If you reset the counter or move to a new publisher account or device,
stop the previous publisher, drain its queues and restart all consumers.

Upgrade `live`, `pose_stream.py`, `oak_live.py`, `metric_depth.py`, the mapper
and viewer together. The status publisher uses `live --pose-status-fd`.
Existing users of `--pose-fd` and the nine-column CSV keep their formats.
The new publisher adds one final 0 or 1 to the pipe after the six variance
fields. The CSV stays unchanged.

## Confirm the first live run

Use `--confirm-run` with the Zenoh viewer to reject a delayed run even
when its pose is the first packet after a receiver restart. Keep the same
check enabled on the mapper when using live mapping. A live `pose_stream.py`
answers queries on `homebot/openvins/current/v1` with its JSON `stream_id`
and `generation`. No additional process or port is needed.

Before accepting an initial or newer run, the viewer requires exactly one
matching reply. Missing, malformed, ambiguous or late replies leave the
current view unchanged. The consumer thread issues a 200 ms query at most
four times per second and rejects results arriving after 250 ms. Once a
run is accepted it does not query on every frame. This check establishes
the run at transition time only. It does not detect a subsequent publisher
outage or authenticate the sender. Use a trusted Zenoh network.

For CSV replay, legacy senders and offline fixtures omit `--confirm-run`.
To test the check with a temporary local router, run from the repository root.

```sh
uv run --no-project --python 3.12 --with eclipse-zenoh==1.10.2 python -m unittest infrastructure.zenoh.test_openvins_run
```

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
variances plus the zero-velocity flag to a separate pipe. A blocked publisher can slow capture and a
publisher failure can end the run. Omit `--zenoh` for independent CSV capture
without installing Zenoh.

For example, the last sample from a host test with synthetic rotation was

```json
{"version":1,"stream_id":"902c4344259744d2b3cfb07411111ab2","seq":59,"source":"live","device_s":4.998,"frame":"openvins_local","child_frame":"imu","position_m":[0,0,1.4504278581289008e-15],"q_global_to_imu_jpl_xyzw":[0,0,-0.9950489895698953,0.09938565467878366],"initialized":true,"tracking":"unknown","position_variance_m2":[0.0027517548518834014,0.0027517548518833745,0.00275077996688784],"orientation_variance_rad2":[4.2716780472906e-6,4.271678047290623e-6,0.00040008039787820904]}
```

## Publish synchronized metric depth

For standalone deployment, copy `metric_depth.py` alongside `live`,
`oak_live.py`, `pose_stream.py` and the matching `capture.py` from
`infrastructure/tools/calibration/oakd/` in this checkout. Add
`--metric-depth` to the `oak_live.py --zenoh` command. Optionally pass
`--connect tcp/HOST:PORT` to make both publishers Zenoh clients with
multicast discovery disabled.

Subscribe to `homebot/openvins/depth/v1`. Split at the first LF. The UTF-8
JSON header contains `version` (1), `generation`, `stream_id`, `seq`, `device_s`, `width`,
`height`, `intrinsics` ([fx, fy, cx, cy] in pixels) and `imu_to_camera`
(three rows of [R | t], translation in metres). Require positive bounded
dimensions and exactly 4 × width × height remaining bytes. Read them as
row-major little-endian float32 optical Z in metres. Invalid disparities
produce NaN. Pixel (u, v) projects to ((u − cx) Z / fx, (v − cy) Z / fy, Z)
in the rectified left camera, with X right, Y down and Z forward.

Match poses by exact (generation, stream_id, device_s) at left mid-exposure.
Use a mapper that echoes the same generation on its output grid. Each topic
counts independently. Bound pending samples and discard unmatched ones,
including during estimator startup. Clear both on restart. A match says
nothing about tracking quality.

After sending each accepted stereo pair to the estimator, capture offers
the original frames to one worker at least 300 ms between submissions.
Busy workers skip frames. Shutdown waits for the last submission. At 15 Hz
expect at most about three 640 × 400 images per second (about 3 MB/s).
OpenCV rectifies both views using the measured stereo transform and rotates
the IMU transform into the rectified left view. StereoSGBM searches 96
disparities. The right projection supplies focal length times baseline in
pixel metres. Dividing by disparity gives Z.

The matcher drops small disparity clusters and ambiguous matches. It rejects
disparities below 2 pixels because small errors there produce large range
changes. This limits reported Z to half the focal length times baseline.
After aligning the right image to the left, each 7 × 7 patch needs a standard
deviation of at least three gray levels in both views and a normalized
correlation above 0.65. Reject disparities more than one pixel from the
5 × 5 median, counting rejected neighbors as zero. Rejected pixels stay NaN.
Expect gaps on blank surfaces, thin objects and occlusions. Repeated patterns
can still give plausible but incorrect matches.

### Hardware-free checks

From this directory with NumPy and OpenCV installed, run
`python -B metric_depth_test.py` and `python -B pose_stream_test.py`.
When running these tests outside the checkout, copy
`infrastructure/tools/calibration/oakd/calibration.py` alongside `capture.py`
for the offline replay comparison. Live capture only needs `capture.py`
from that directory.

For replay, start an isolated Zenoh listener and subscribers on loopback.
With NumPy and eclipse-zenoh 1.10.2 installed, run

```sh
python -B metric_depth.py --fixture --connect tcp/127.0.0.1:7447 --count 50 --interval 0.1
```

The synthetic camera starts 0.5 m above floor Z=0 and moves 2 cm per
sample along +X until X=1 m. The wall stays at X=2 m. Each run has a
fresh ID. For deterministic inputs, `fixture(stream_id, seq, device_s)`
returns a pose dictionary and encoded depth bytes. This checks transport
and geometry without measuring physical camera accuracy or capture rate.
