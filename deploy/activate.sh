#!/usr/bin/env bash
# Run from the verified archive on the Firefly.
set -euo pipefail
umask 022
root=/opt/homebot
units=/etc/systemd/system
target=homebot.target
mkdir -p "$root/releases"
exec 9>"$root/deploy.lock"
flock -n 9
old=$(readlink "$root/current" || true)
{
    read -r commit
    read -r dirty
} < revision
[[ $commit =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]]
[[ $dirty == true || $dirty == false ]]
suffix=
if [[ $dirty == true ]]; then suffix=-dirty; fi
release=$(mktemp -d "$root/releases/$(date -u +%Y%m%dT%H%M%SZ)-${commit:0:12}$suffix.XXXXXXXX")
printf '{"commit":"%s","dirty":%s}\n' "$commit" "$dirty" > "$release/version.json"
echo "Preparing $release"
cp -R apps deploy/systemd "$release/"
(
    cd "$release"
    find apps systemd version.json -type f -exec sha256sum {} + > manifest.sha256
    test -s apps/oakd/vision_config.json
    test -x apps/oakd/oakd_streamer
    LD_LIBRARY_PATH="$release/apps/oakd" ldd apps/oakd/oakd_streamer > dependencies.txt
    if grep 'not found' dependencies.txt >&2; then
        exit 1
    fi
)
chmod 755 "$release"
services=()
for file in "$release"/systemd/homebot-*.service; do
    name=${file##*/}
    grep -Fxq "Wants=$name" "$release/systemd/$target"
    grep -Fxq "PartOf=$target" "$file"
    services+=("$name")
done
# Require one Wants line per bundled service, including newly added apps.
[[ $(grep -c '^Wants=' "$release/systemd/$target") == ${#services[@]} ]]
for file in "$release"/systemd/*; do
    name=${file##*/}
    if [[ -e $units/$name || -L $units/$name ]]; then
        if [[ -z $old || ! -f $old/systemd/$name ]]; then
            echo "Refusing to replace unmanaged $units/$name" >&2
            exit 1
        fi
    fi
done

select_release() {
    local selected=$1 previous=$2 file name
    if [[ -n $previous ]]; then
        for file in "$previous"/systemd/*; do
            rm -f "$units/${file##*/}"
        done
    fi
    if [[ -n $selected ]]; then
        ln -sfn "$selected" "$root/next"
        mv -Tf "$root/next" "$root/current"
        for file in "$selected"/systemd/*; do
            name=${file##*/}
            install -m 644 "$file" "$units/$name"
        done
    else
        rm -f "$root/current"
    fi
    systemctl daemon-reload
}

rollback() {
    trap - EXIT HUP INT TERM
    echo "Activation failed. Restoring prior release." >&2
    systemctl stop "$target" || true
    if [[ -z $old ]]; then
        systemctl disable "$target" || true
    fi
    select_release "$old" "$release"
    if [[ -n $old ]]; then
        systemctl reset-failed "$target" || true
        for file in "$old"/systemd/*.service; do
            systemctl reset-failed "${file##*/}" || true
        done
        systemctl start "$target"
    fi
    exit 1
}

trap rollback EXIT
trap 'exit 1' HUP INT TERM
if [[ -n $old ]]; then
    systemctl stop "$target"
fi
select_release "$release" "$old"
for unit in "$target" "${services[@]}"; do
    if systemctl is-failed --quiet "$unit"; then
        systemctl reset-failed "$unit"
    fi
done
systemctl start "$target"
# Wants allows partial startup. Check every service independently.
pids=()
for service in "${services[@]}"; do
    systemctl is-active --quiet "$service"
    pids+=("$(systemctl show "$service" -p MainPID --value)")
done
sleep 11
for i in "${!services[@]}"; do
    service=${services[$i]}
    systemctl is-active --quiet "$service"
    pid=$(systemctl show "$service" -p MainPID --value)
    if [[ -z $pid || $pid == 0 || $pid != "${pids[$i]}" ]]; then
        echo "$service changed process during startup" >&2
        exit 1
    fi
done
systemctl enable "$target"
trap - EXIT HUP INT TERM
echo "Activated $release (previous: ${old:-none})"
