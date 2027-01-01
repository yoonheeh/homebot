#!/usr/bin/env bash
# Replay a local recording without opening a camera or starting Zenoh.
set -euo pipefail
umask 077

if [[ $# != 1 || ! $1 =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
    echo "Usage: $0 RECORDING_NAME" >&2
    exit 2
fi

cd "$(dirname "$0")/.."
data_home=${XDG_DATA_HOME:-}
state_home=${XDG_STATE_HOME:-}
[[ $data_home = /* ]] || data_home="$HOME/.local/share"
[[ $state_home = /* ]] || state_home="$HOME/.local/state"
library=${HOMEBOT_DATASETS:-"$data_home/homebot/datasets"}
dataset="$library/$1/dataset"
if [[ ! -f "$dataset/manifest.json" || ! -f "$dataset/samples" ]]; then
    echo "Expected manifest.json and samples in $dataset" >&2
    exit 1
fi

bazel build --lockfile_mode=off -c opt //third_party/open_vins:live
results="$state_home/homebot/replays"
mkdir -p "$results"
run=$(mktemp -d "$results/$1.XXXXXXXX")
echo "Replay directory: $run"
trap 'rm -f "$run/input.bin"' EXIT

# Export validates the manifest and sample checksums before applying the saved profile.
uv run --no-project --python 3.12 --with numpy --with opencv-python-headless \
    python -B infrastructure/tools/calibration/oakd/dataset.py export "$dataset" "$run/input.bin"
bazel-bin/third_party/open_vins/live "$run/poses.partial" < "$run/input.bin" > "$run/openvins.log" 2>&1 || {
    echo "OpenVINS failed. See $run/openvins.log" >&2
    exit 1
}
mv "$run/poses.partial" "$run/poses.csv"
echo "Saved $run/poses.csv"
