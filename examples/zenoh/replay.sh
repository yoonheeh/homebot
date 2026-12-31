#!/usr/bin/env bash
# Run from a fresh private directory containing the staged example.
set -euo pipefail
umask 077

run_pair() (
    stream=$1
    export TMPDIR
    TMPDIR=$(mktemp -d /tmp/z41.XXXXXXXX)
    mkdir -p "evidence/sent/$stream" "evidence/received/$stream"
    sent="evidence/sent/$stream/1.bin"
    received="evidence/received/$stream/1.bin"
    log="evidence/$stream"

    python3 -E -B -s receive.py "$stream" "$received" >"$log.rx.out" 2>"$log.rx.err" &
    rx=$!
    echo "$rx" >"$log.rx.pid"
    for i in {1..100}; do
        grep -Fxq "Ready homebot/examples/fixtures/$stream" "$log.rx.out" && break
        kill -0 "$rx" 2>/dev/null || break
        sleep 0.1
    done
    tx_status=1
    if grep -Fxq "Ready homebot/examples/fixtures/$stream" "$log.rx.out"; then
        ./fixture_publisher "$stream" "$sent" >"$log.tx.out" 2>"$log.tx.err" &
        tx=$!
        echo "$tx" >"$log.tx.pid"
        tx_status=0
        wait "$tx" || tx_status=$?
        echo "$tx_status" >"$log.tx.status"
    fi
    rx_status=0
    wait "$rx" || rx_status=$?
    echo "$rx_status" >"$log.rx.status"
    cat "$log.rx.out"
    cat "$log.rx.err" >&2
    if [[ -f "$log.tx.err" ]]; then cat "$log.tx.err" >&2; fi
    rmdir "$TMPDIR/homebot-zenoh-$UID" "$TMPDIR"
    (( tx_status == 0 && rx_status == 0 ))
    cmp "$sent" "$received"
)

for stream in wheel rgb depth; do
    run_pair "$stream"
done
