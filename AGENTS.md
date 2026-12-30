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
[CLAUDE.md](CLAUDE.md) for project context. Check the directory you are
changing for its own README.md and CLAUDE.md. Confirm target names in the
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
  and [Pico notes](pico_firmware/CLAUDE.md). Use CMake and the ARM embedded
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
tests and builds host-compatible apps. The optional pre-push hook runs
these checks on every push, including instruction-only changes.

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
