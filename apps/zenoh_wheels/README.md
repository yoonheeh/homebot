# Synthetic wheels over Zenoh

Build on macOS ARM64 with Xcode command line tools, Bazelisk (or Bazel 9)
and network access for Bazel downloads. From the repository root run

```sh
bazel build --config=arm64 //apps/zenoh_wheels:publisher //apps/zenoh_wheels:subscriber
```

Copy `bazel-bin/apps/zenoh_wheels/publisher` and
`bazel-bin/apps/zenoh_wheels/subscriber` into one private directory on
the same Linux ARM64 Firefly. No router, ROS, estimator, motor software or
Zenoh installation is needed. Use an isolated board with motor power
disconnected and no production services running. Reserve TCP port 17447
on loopback for the subscriber.

In the first terminal on the board, run `./subscriber`. Once it prints
`Ready`, run this in the same directory in another terminal within 45 seconds.

```sh
./publisher 1.5 -2.75
```

The arguments are synthetic left and right numbers. The publisher waits
up to 10 seconds for a matching subscription, then publishes once on
`homebot/examples/synthetic/wheels`. Check the subscriber for
`Received {"left":1.5,"right":-2.75}`. A successful publish alone does
not confirm delivery. Both programs exit after one exchange. Restart the
subscriber before trying a different pair. A missing or invalid sample
causes the subscriber to exit with status 1.

## Reusing the library

Linux ARM64 C++ targets can depend on `@zenoh_c_arm64//:zenohc` and
include `<zenoh.h>`. MODULE.bazel pins the checksum of the upstream
[Zenoh C 1.10.2 standalone release](https://github.com/eclipse-zenoh/zenoh-c/releases/tag/1.10.2).
The static archive includes the Zenoh runtime, so cross-compiling requires
no Rust toolchain and deployment needs no separate libzenohc.so.
`third_party/zenoh/zenoh.BUILD.bazel` supplies the Linux link libraries,
including librt for the ARM64 sysroot. The loopback settings and JSON
format belong to this example. Run `bazel test //apps/zenoh_wheels:wheels_test`
on the host to check the payload format.
