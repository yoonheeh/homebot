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

## Test C++ to Python delivery on the host

From the repository root with CPython 3.9+ on PATH, run:

```sh
bazel test --lockfile_mode=off --nocache_test_results --test_output=all //examples/zenoh:exchange_test
```

The test is also part of `bazel test //...` and `python3 tools/check_push.py`.
It starts the real C++ publisher and Python receiver on a private Unix socket
for each of the three fixtures below. It checks both exits, the receiver's
confirmation and both saved buffers against the expected bytes. It fails
on startup, delivery or cleanup errors. No board or running router is needed.

Bazel selects native Zenoh 1.10.2 archives for macOS arm64 or x86_64 and
Linux x86_64 (glibc 2.17+ for Python) or arm64 (glibc 2.28+ for Python).
For this test only, `MODULE.bazel` fetches a SHA-256-pinned wheel as test
data. The test extracts it privately and checks the import path in an isolated
interpreter. It never installs a package or falls back to a system Zenoh.
Application Python dependencies remain managed by uv under ADR-001.

## Check C++ to Python delivery on Firefly

Run this separate example on an isolated Linux ARM64 Firefly with motor
power disconnected, no production services, CPython 3.9+ and glibc 2.28+.
No camera, ROS, router or system installation is needed. The wheel message
is exactly 41 UTF-8 bytes, `{"v_left": 1.000000, "v_right": 2.000000}`,
without a newline. The NV12 fixture repeats bytes 0 through 255 in ascending
order for 640 × 400 × 1.5 bytes. The RAW16 fixture repeats them in descending
order for 640 × 480 × 2 bytes. These patterns exercise binary transport,
including embedded zeros. They are not camera captures.

From the repository root on the Mac, test the comparisons, build the
publisher and verify the pinned ARM64 wheel from PyPI.

```sh
python3 -B examples/zenoh/receive_test.py
bazel build --lockfile_mode=off --config=arm64 //examples/zenoh:fixture_publisher
stage=$(mktemp -d)
curl -fsSL https://files.pythonhosted.org/packages/d7/77/109bfe0339b16e81fe2f3428dc6098c4d4e7586a2a317b1e91f190a4c023/eclipse_zenoh-1.10.2-cp39-abi3-manylinux_2_28_aarch64.whl -o "$stage/zenoh.whl"
echo "d732e89381c1ad28ee587ad11da4ed2d8b12d985f32d0485658c81b125f4ef9b  $stage/zenoh.whl" | shasum -a 256 -c -
```

Stop on any error. Set `board` to your SSH alias for the reserved board.
Keep host key checking enabled. Copy only the example into a fresh directory.

```sh
board=firefly
remote=$(ssh "$board" 'mktemp -d /tmp/z41.XXXXXXXX')
scp "$stage/zenoh.whl" bazel-bin/examples/zenoh/fixture_publisher examples/zenoh/{receive.py,replay.sh} "$board:$remote/"
echo "$remote"
ssh "$board"
```

On the board, enter the printed directory. Check the wheel again before
extracting it beside the script. Run once per fresh directory.

```sh
cd /tmp/z41.REPLACE_WITH_PRINTED_SUFFIX
echo 'd732e89381c1ad28ee587ad11da4ed2d8b12d985f32d0485658c81b125f4ef9b  zenoh.whl' | sha256sum -c - &&
    python3 -I -m zipfile -e zenoh.whl . &&
    bash replay.sh
```

For each stream, `replay.sh` starts a new Python subscriber, waits for
`Ready`, then runs the C++ publisher on `homebot/examples/fixtures/<stream>`.
Each pair uses a fresh private Unix socket with discovery disabled.
The publisher allows ten seconds for the subscriber to match and disconnect.
It keeps the session open while the receiver reads the sample. A disconnect
alone does not prove delivery, so check the receiver output and saved bytes.
Look for all three lines and a zero exit status.

```text
Received wheel 41 bytes
Received rgb 384000 bytes
Received depth 614400 bytes
```

The receiver checks every byte and saves the actual sample even on
rejection. The script also runs `cmp` on the two files under
`evidence/{sent,received}/<stream>/1.bin`. See `evidence/*.err` for
diagnostics. Without a publisher the receiver fails after 20 seconds.

To try a changed sample, use a new private working directory with the same
staged files and extracted wheel. In two terminals there, export the same
fresh `TMPDIR` created with `mktemp -d /tmp/z41.XXXXXXXX`. Run
`python3 -E -B -s receive.py wheel received.bin` first. After Ready, run
`./fixture_publisher wheel sent.bin input.bin` with a 41-byte synthetic
file differing by one byte. Expect `Rejected wheel 41 bytes` and a nonzero
receiver exit. Omit the final argument to send the original fixture.

After both processes exit, save any needed evidence and remove only your
temporary directories. From the Mac, after leaving SSH, verify the printed
paths before cleanup.

```sh
[[ $remote =~ ^/tmp/z41\.[a-zA-Z0-9]{8}$ ]] && ssh "$board" "rm -r -- '$remote'"
rm "$stage/zenoh.whl" && rmdir "$stage"
```
