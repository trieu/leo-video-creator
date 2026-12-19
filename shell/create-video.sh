#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

log() {
    printf '[create-video] %s\n' "$*"
}

if [[ ! -f .env ]]; then
    log "ERROR: .env is missing; run ./shell/setup-dev.sh first"
    exit 1
fi

if [[ ! -x .venv/bin/python ]]; then
    log "ERROR: .venv is missing; run ./shell/setup-dev.sh first"
    exit 1
fi

if ! .venv/bin/python -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    log "ERROR: .venv uses Python below 3.11; recreate it with ./shell/setup-dev.sh"
    exit 1
fi

log "Starting video pipeline"
log "Arguments: $*"
SECONDS=0

set +e
.venv/bin/python -m leo_video_creator "$@"
status=$?
set -e

if [[ $status -eq 0 ]]; then
    log "Video job completed successfully (${SECONDS}s)"
else
    log "Video job failed (exit code $status, ${SECONDS}s)"
fi

exit "$status"
