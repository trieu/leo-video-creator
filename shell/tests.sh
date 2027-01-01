#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

PYTHON="${PYTHON:-$ROOT_DIR/.venv/bin/python}"

if [[ ! -x "$PYTHON" ]] && ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "ERROR: Python executable not found: $PYTHON" >&2
    echo "Run ./shell/setup-dev.sh first, or set PYTHON=/path/to/python." >&2
    exit 1
fi

if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) else 1)' >/dev/null 2>&1; then
    echo "ERROR: PYTHON must run Python 3.11 through 3.14: $PYTHON" >&2
    exit 1
fi

if ! "$PYTHON" -c "import xdist" >/dev/null 2>&1; then
    echo "ERROR: pytest-xdist is not installed; run ./shell/setup-dev.sh first." >&2
    exit 1
fi

if [[ -z "${PYTEST_WORKERS:-}" ]]; then
    PYTEST_WORKERS="$("$PYTHON" -c 'import os; print(min(4, os.cpu_count() or 1))')"
elif [[ ! "$PYTEST_WORKERS" =~ ^[1-9][0-9]*$ ]] && [[ "$PYTEST_WORKERS" != "auto" ]]; then
    echo "ERROR: PYTEST_WORKERS must be a positive integer or 'auto': $PYTEST_WORKERS" >&2
    exit 2
fi

"$PYTHON" -m pytest -m "not integration" -n "$PYTEST_WORKERS" --dist load "$@"
