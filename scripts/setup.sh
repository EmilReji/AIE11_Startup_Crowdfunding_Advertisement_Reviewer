#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
if [ -f uv.lock ]; then
    exec uv sync --locked "$@"
fi
exec uv sync "$@"
