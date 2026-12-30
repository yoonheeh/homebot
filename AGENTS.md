# Commit messages

Read `.gitmessage.tmpl` before writing a commit message. Follow it even when
using `git commit -m` or when Git has no template configured.

Start with `type: summary`, then leave a blank line. Keep the template's
headings and their `=====` underlines in order. Replace the commented prompts
with your own text.

- **Why this change?** Explain the problem and why the change is needed.
- **Changelog** Describe what changed.
- **Testing** List the checks you ran and their results. If you skipped
  testing, say why.

# Getting started

From the checkout root, read [README.md](README.md) for setup and
[Homebot Repository](#homebot-repository) for project context. Check the directory you are
changing for its own README.md and AGENTS.md. Confirm target names in the
package's BUILD.bazel. Older examples use `//pico_interface/...` for apps
now in [apps/manual_control](apps/manual_control/BUILD.bazel).

# Choosing checks

Review the whole PR diff and choose checks based on what could break.
Explain what you ran and why you skipped any broader checks.

- **Instructions only** — For changes limited to agent guides such as
  `AGENTS.md`, review the diff, check links and file references, and run
  `git diff --check`. Skip Bazel setup, builds and tests. If you change
  a command, check it against the script or BUILD.bazel that defines it.
- **Host code** — Run the nearest test while editing. For example, after
  changing the teleop controller, run
  `bazel test --lockfile_mode=off //infrastructure/teleop:test_controller`.
  For the [OpenVINS simulation](third_party/open_vins/README.md), use the
  documented optimized build (`-c opt`).
- **Firefly code** — Also cross-compile the affected binary. For example,
  run `bazel build --lockfile_mode=off --config=arm64 //apps/manual_control:control`.
  [Bazel's arm64 configuration](.bazelrc) selects Linux aarch64.
  [MODULE.bazel](MODULE.bazel) supplies LLVM and the target headers and
  libraries. Allow network access for uncached dependencies. Building needs
  no board. Native checks can skip targets incompatible with the host.
- **Pico firmware** — Follow the [Linux prerequisites and firmware build](README.md#3-low-level-firmware-pico_firmware)
  and [Pico notes](pico_firmware/AGENTS.md). Use CMake and the ARM embedded
  toolchain. The [first build](pico_firmware/CMakeLists.txt) fetches the
  Pico SDK with Git. Stop at the UF2 file unless flashing is authorized.
- **Device behavior** — USB telemetry needs a connected Pico and host.
  Wheel response needs the physical robot. Get explicit approval before
  deploying, flashing or moving hardware. Report what passed, what failed
  and which device checks remain unrun and why.

Use the full suite for shared code, build configuration or changes whose
effects are hard to isolate. Follow [Before pushing](README.md#before-pushing) with
Python 3.9+, Git and Bazel on PATH and a clean, committed checkout.
[tools/check_push.py](tools/check_push.py) checks formatting, runs native
tests and builds host-compatible apps. When the diff from the common ancestor
with `origin/main` to `HEAD` contains only `.md` files, the script skips Bazel.
The optional pre-push hook still runs Git LFS.

# Shared resources

Worktrees on the same machine share CPU, memory and disk bandwidth. Before
starting a large build, local simulation or full test suite, check the system
load and look for overlapping work in other sessions. Use `uptime` and
`ps -ax -o pid,etime,pcpu,command`. On macOS, use `lsof -a -p PID -d cwd`
to identify the worktree behind a process.

- If another agent is running a heavy job, coordinate who goes first. Wait
  or reduce Bazel parallelism with `--jobs=N` when resources are limited.
- Check whether the pre-push hook already runs `tools/check_push.py`. Avoid
  starting the same checks manually while the hook is running.
- If a simulation slows down or times out, check competing workloads and
  the documented build mode before retrying. Stop only your own jobs.

# Homebot Repository

This is the central workspace for the **Homebot** robotics platform: a polyglot robotics stack with C++ host software and Python perception/behavior scripts, plus embedded firmware for a Raspberry Pi Pico motor/sensor controller.

## Project structure

- `src/` — host C++ entry points and Bazel `cc_binary` targets.
- `apps/manual_control/` and `mechanism/` — host programs, serial drivers and state estimation.
- `pico_firmware/` — standalone CMake firmware for the Raspberry Pi Pico (RP2040); handles PWM motor control, quadrature encoder decoding via PIO, and MPU-6050 IMU telemetry.
- `object_detection/` — Rockchip RK3588 NPU object-detection pipeline built around a shared `YoloEngine`.
- `scripts/` — Python utilities for streaming, evaluation, inference testing, and deploying binaries to the robot board.
- `platforms/` — Bazel platform definition for cross-compiling to the Firefly aarch64 board.
- `data/` — runtime data directory for calibration files, snapshots, and evaluation datasets.

## Build systems

The repo deliberately uses two independent build systems (see `NOTES.md`, ADR-001):

- **Bazel** for C++ (`MODULE.bazel`, `.bazelrc`, `BUILD.bazel` files).
- **uv** for Python (`pyproject.toml`, `uv.lock`).

C++ and Python do not link against each other; they communicate only over IPC (USB serial / stdout / network streams), so the split is clean.

## Quick commands

```bash
# C++ host
bazel build //...
bazel run //apps/manual_control:run_estimator

# C++ cross-compile for Firefly aarch64
bazel build --config=arm64 //apps/manual_control:control //apps/manual_control:run_estimator

# Python
uv sync
uv run main.py
uv run python scripts/test_inference.py
```

## Hardware context

- Compute: Firefly ITX-3588J (Ubuntu 22.04, RK3588 SoC with 3x NPU cores).
- Chassis: 4WD TT-motor chassis with quadrature encoders and TB6612FNG motor drivers.
- Microcontroller: Raspberry Pi Pico (RP2040) running `pico_firmware`.
- Camera: ESP32-CAM WiFi video stream (`192.168.4.1:81/stream`).

## Communication

Host ↔ Pico exchange COBS-encoded, CRC16-CCITT-protected packets over USB serial at 115200 baud:

- Host → Pico sends 35-byte `VelocityTarget` packets with boot ID, echoed Pico time, session, sequence, operation and wheel velocities.
- Pico → host sends 84-byte `EncoderIMUTelemetry` packets at a target of 50 Hz with sensors, acknowledgments and motor state. Only these refresh the host feedback deadline.
- Pico → host also sends 50-byte `CommandDiagnostics` packets at about 1 Hz with boot ID, error counts, overwritten sample counts, timing statistics and watchdog reset status. USB transmission keeps the newest waiting packet of each type without waiting for the host to read.

The decoded lengths include the CRC. Both programs share `mechanism/common/pico_protocol.h` at the repository root. See `pico_firmware/README.md` for field offsets and bench verification. Run `bazel test //pico_firmware:command_test` from the repository root.

Real control needs a terminal and explicit arming with ! followed by Enter. A timer interrupt checks the provisional 100 ms deadline independently of sensor and USB calls. Timeout clears motor outputs and requires rearming. A separate 500 ms watchdog resets stalled firmware. Never automate arming on startup.
