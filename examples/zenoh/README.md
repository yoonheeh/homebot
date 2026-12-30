# Send two numbers with Zenoh

The subscriber prints one pair of numbers received from a separate C++
publisher on the same Linux ARM64 Firefly. Both use the key
`homebot/examples/numbers`. The payload is a JSON array such as
`[1.5,-2.75]`. No router, ROS, estimator or hardware service is required.

## Build

On macOS ARM64 with Xcode command line tools, Bazelisk (or Bazel 9) and
network access for downloads, run these commands from the repository root.

```sh
bazel test --lockfile_mode=off //examples/zenoh:sample_test //examples/zenoh:socket_path_test
bazel build --lockfile_mode=off --config=arm64 //examples/zenoh:publisher //examples/zenoh:subscriber
```

Copy `bazel-bin/examples/zenoh/publisher` and
`bazel-bin/examples/zenoh/subscriber` into a private directory on the board.
Use an isolated board with motor power disconnected and no production
services running. Open two terminals there as the same user.

## Run

Start the subscriber in one terminal. When it prints `Ready`, run the
publisher in the other. Choose the same row for both commands.

| Transport | First terminal | Second terminal |
|---|---|---|
| Unix domain socket (default) | `./subscriber` | `./publisher 1.5 -2.75` |
| Loopback TCP | `./subscriber --tcp` | `./publisher --tcp -3.25 0.125` |

Check the first terminal for `Received [1.5,-2.75]` or
`Received [-3.25,0.125]`. The publisher’s own output cannot confirm receipt.
Restart the subscriber for each pair. The publisher waits up to 10 seconds
for a matching subscription once connected. The subscriber waits up to
45 seconds for one valid sample. Missing peers and timeouts cause a nonzero exit.

By default both programs use the same `TMPDIR` (or `/tmp` if unset).
The subscriber creates `homebot-zenoh-<uid>` there with mode 0700.
Reserve that directory for Zenoh until the subscriber exits. Zenoh removes
`sample.sock` and its lock by name on shutdown. The subscriber then removes
the empty directory, including after a timeout. A pre-existing directory blocks startup. After an abrupt kill,
use a fresh private directory rather than deleting a potentially active socket.
For parallel runs use a different short, private `TMPDIR` for each pair.
Use an absolute path without symlinks, spaces or special characters.

With `--tcp` the subscriber listens on `127.0.0.1:17447`. Discovery is
disabled in both modes. A failed Unix connection never switches to TCP.

## Reusing the library

Linux ARM64 C++ targets can depend on `@zenoh_c_arm64//:zenohc` and
include `<zenoh.h>`. MODULE.bazel pins the checksum of the upstream
[Zenoh C 1.10.2 standalone release](https://github.com/eclipse-zenoh/zenoh-c/releases/tag/1.10.2).
The static archive includes the Zenoh runtime, so cross-compiling requires
no Rust toolchain and deployment needs no separate libzenohc.so.
`third_party/zenoh/zenoh.BUILD.bazel` supplies the Linux link libraries,
including librt for the ARM64 sysroot.
