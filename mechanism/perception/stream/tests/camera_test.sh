#!/bin/bash
set -eu
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export UV_PROJECT_ENVIRONMENT="$TEST_TMPDIR/venv"
export PYTHONPATH="$PWD/mechanism/perception/stream"
exec uv run --python 3.12 --locked --only-group camera-test python "$PYTHONPATH/tests/camera_test.py" "$@"
