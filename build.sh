#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

require_python_311() {
    local python="$1"
    if [[ ! -x "$python" ]] && ! command -v "$python" >/dev/null 2>&1; then
        return 1
    fi
    "$python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

if [[ -n "${PYTHON:-}" ]] && require_python_311 "$PYTHON"; then
    :
elif [[ -n "${PYTHON:-}" ]]; then
    echo "ERROR: PYTHON must run Python 3.11 or newer: $PYTHON" >&2
    exit 1
elif command -v python3.12 >/dev/null 2>&1 && require_python_311 python3.12; then
    PYTHON="python3.12"
elif command -v python3.11 >/dev/null 2>&1 && require_python_311 python3.11; then
    PYTHON="python3.11"
else
    echo "ERROR: Python 3.11 or newer is required" >&2
    exit 1
fi

if ! "$PYTHON" -c "import build" >/dev/null 2>&1; then
    if ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
        "$PYTHON" -m ensurepip --upgrade
    fi
    "$PYTHON" -m pip install --disable-pip-version-check build
fi

mkdir -p dist
rm -rf "$ROOT_DIR/build"
"$PYTHON" -m build --sdist --wheel --outdir dist

echo "Built LEO Video Creator packages:"
find dist -maxdepth 1 -type f -printf '  %f\n' | sort
