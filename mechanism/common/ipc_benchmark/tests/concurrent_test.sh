#!/bin/sh
set -eu
exec python3 -B "$(dirname "$0")/tests/concurrent_test.py" "$1"
