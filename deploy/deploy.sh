#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 1 || ! $1 =~ ^[a-zA-Z0-9_][a-zA-Z0-9_-]*@[a-zA-Z0-9_.-]+$ ]]; then
    echo "Usage: $0 user@host" >&2
    exit 2
fi
workspace=${BUILD_WORKSPACE_DIRECTORY:?Run this target with bazel run}
commit=$(git -C "$workspace" rev-parse --verify HEAD)
changes=$(git -C "$workspace" status --porcelain --untracked-files=normal)
dirty=false
if [[ -n $changes ]]; then dirty=true; fi
cd "${RUNFILES_DIR:-$0.runfiles}/_main"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
bundle=$stage/bundle
printf '%s\n%s\n' "$commit" "$dirty" > "$stage/revision"
mkdir -p "$stage/apps/oakd"
for file in apps/manual_control/oakd_streamer mechanism/perception/stream/{vision_config.json,test_vision_pipeline.py} \
            third_party/depthai/lib/{libdepthai-core,libdynamic_calibration}.so; do
    ln -s "$PWD/$file" "$stage/apps/oakd/"
done
COPYFILE_DISABLE=1 tar --no-xattrs -czhf "$bundle" deploy/activate.sh deploy/systemd -C "$stage" revision apps
digest=$(shasum -a 256 "$bundle" | cut -d' ' -f1)
# Receive the whole archive privately before running any of its contents.
ssh -T "$1" "sudo -n bash -ec '
    tmp=\$(mktemp -d)
    trap \"rm -rf -- \$tmp\" EXIT
    cd \"\$tmp\"
    cat > bundle
    echo \"$digest  bundle\" | sha256sum -c -
    tar -xf bundle
    bash deploy/activate.sh
'" < "$bundle"
