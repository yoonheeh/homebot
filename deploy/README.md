# Deploy Homebot on Firefly

`deploy/systemd/homebot.target` lists the applications that start together.
The only member is `homebot-camera.service`. It runs the OAK-D Lite streamer
from `apps/manual_control/run_oakd_streamer.cpp`. Keep using
`//apps/manual_control:deploy_control` and the keyboard for driving.

The streamer owns the USB camera. Subscribe to its RGB and stereo disparity
sockets using `mechanism/perception/stream/vision_config.json` instead of
opening the camera again. The current streamer uses ZeroMQ pending #44.

## Check before deploying

Run these read-only commands on the intended board when hardware access is approved.

```sh
uname -a
systemctl --version
systemctl is-system-running
lsusb
grep usb_device /proc/devices
getent group video
command -v flock sha256sum ldd
lscpu -e
cat /sys/devices/system/cpu/online
grep Cpus_allowed_list /proc/self/status
cat /sys/devices/system/cpu/cpu*/cpu_capacity
cat /sys/devices/system/cpu/cpufreq/policy*/{related_cpus,cpuinfo_max_freq}
cat /sys/kernel/realtime
chrt -m
ps -eLo pid,tid,psr,cls,rtprio,ni,pcpu,comm --sort=-pcpu | head -40
```

Record missing files and check the running kernel configuration before assuming
realtime support. Leave the service on the normal scheduler with all permitted
CPUs. Measure camera load, dropped
frames, heat and control loop latency under concurrent load before considering
`CPUAffinity=` on measured lower-capacity cores. Repeat under sustained load.
CPU assignment alone cannot guarantee deadlines.

## Install or update only with deployment approval

Use Ubuntu 22.04 ARM64 with OpenCV 4.5, libusb and a USB rule allowing the
unprivileged service account to access Movidius devices (vendor 03e7).
The service permits USB device nodes under normal Unix permissions and
excludes serial devices. Subscribers need access to the video group sockets.
The operator needs noninteractive sudo to run the installer as root. Only
use a trusted checkout and host. Do not grant unrestricted sudo for this tool.

```sh
bazel run --config=arm64 //deploy:homebot -- user@host
```

The runner checks the archive SHA-256 before extracting it. The installer locks
deployment and stages the ARM64 executable, vision configuration, DepthAI
and calibration libraries under `/opt/homebot/releases/`. Missing libraries stop the update
before the old group stops. The installer switches `current` atomically,
installs the matching units and starts `homebot.target`. Every service must
report active and keep the same nonzero process ID for 11 seconds. Only the
target is enabled at boot. A failed activation attempts to restore the previous
release and its units together, or removes the units on first install. Retained directories consume disk space. Record the
previous path printed on success. Power loss or SIGKILL can interrupt recovery.

The runner reads Git HEAD from Bazel's workspace before packaging. A release
name such as `20261230T153000Z-b4384a536913-dirty.k8Lm2pQr` includes the UTC
timestamp, first 12 commit characters and a unique suffix. The optional
`-dirty` means Git reported staged, unstaged or untracked changes anywhere
in the checkout. In that case the commit alone cannot reproduce the files.
Run `cat /opt/homebot/current/version.json` on the board for the full commit
and dirty flag. If Git cannot read HEAD or status, deployment stops before SSH.

Each release contains `apps/`, `systemd/` and `manifest.sha256` with checksums
of the shipped files.
The installer refuses to overwrite existing units outside its release history.

## Operate the group on the board

```sh
sudo systemctl start homebot.target
sudo systemctl stop homebot.target
sudo systemctl restart homebot.target
systemctl list-dependencies homebot.target
systemctl status 'homebot-*.service'
journalctl -u 'homebot-*.service' -b
```

An active target can have failed members. Check individual services after
a reboot or rollback. To inspect the release and camera specifically, run

```sh
readlink /opt/homebot/current
systemd-analyze verify /etc/systemd/system/homebot.target /etc/systemd/system/homebot-*.service
systemctl status homebot-camera.service
journalctl -u homebot-camera.service -b
```

The first successful publication on both streams signals readiness. The
streamer sends a watchdog message every two seconds only if both frame
counts advanced. Startup has a 30-second limit. A 10-second watchdog
detects a stalled publisher. Four starts within 120 seconds
exhaust the budget. After fixing the camera, run `sudo systemctl reset-failed
homebot-camera.service` then `sudo systemctl start homebot-camera.service`.
Later failures restart the installed version. Automatic rollback applies only
during activation. Publication alone cannot establish frame age or prove
that subscribers received the data. Check from the release directory with

```sh
cd /opt/homebot/current/apps/oakd
~/.local/bin/uv run --no-project --with pyzmq --with numpy python test_vision_pipeline.py
```

## Add another unattended service

1. Expose its runtime files from `apps/<app>/BUILD.bazel` and add that target
   to `data` in `deploy/BUILD.bazel`. For compiled programs build for ARM64.
   Include the runtime files under `apps/<app>/` in `deploy/deploy.sh`
   and check dependencies in `deploy/activate.sh` before activation.
2. Add `deploy/systemd/homebot-<app>.service` with `PartOf=homebot.target`
   under `[Unit]`. Start the program under `/opt/homebot/current/apps/<app>/`.
   Use a long-running main process and `Type=notify` for readiness.
3. Add one separate `Wants=homebot-<app>.service` line under `[Unit]` in
   `deploy/systemd/homebot.target`. Add `After=` in the service if startup
   order matters. Group stops and restarts propagate through `PartOf=`.
4. Update the Linux unit check for any new executables and run the deployment tests.

## Verify before relying on the service

Run `python3 -B -m unittest discover -s deploy` locally.
On an approved isolated board with motors disconnected, verify startup after
reboot without SSH, unplug the camera, check restart limits and restore the
stream. Test a blocked read and a bad update. Check the previous path, unit
and live frames after rollback. Measure CPU usage and latency during recovery.

Do not enable unattended motion under this service. Before supervising a
controller, verify #54 stops wheels independently on command loss, including
host crash and reboot. Require a new explicit arm action after every restart.
Test obstacle stops and wheel PID deadlines under load. Measure tracking age,
command generation time and end-to-end stop latency. Reject stale sensor,
tracking and command data and stop on missed safety limits. Define and test
those limits independently of camera liveness. Recheck transport behavior
after #44 removes ZeroMQ.
