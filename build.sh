#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ -n "${PYTHON:-}" ]]; then
    PYTHON="$PYTHON"
elif [[ -x .venv/bin/python ]]; then
    PYTHON=".venv/bin/python"
elif command -v python3.12 >/dev/null 2>&1; then
    PYTHON="python3.12"
elif command -v python3.11 >/dev/null 2>&1; then
    PYTHON="python3.11"
else
    PYTHON="python3"
fi

if ! "$PYTHON" -c "import build" >/dev/null 2>&1; then
    "$PYTHON" -m pip install --disable-pip-version-check build
fi

mkdir -p dist
"$PYTHON" -m build --sdist --wheel --outdir dist

echo "Built LEO Video Creator packages:"
find dist -maxdepth 1 -type f -printf '  %f\n' | sort
