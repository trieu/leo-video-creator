#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

log() {
    printf '[create-video] %s\n' "$*"
}

metadata_only=false
for argument in "$@"; do
    case "$argument" in
        --create-metadata-json|--create-metadata-html)
            metadata_only=true
            ;;
    esac
done

if [[ "$metadata_only" == false && ! -f .env ]]; then
    log "ERROR: .env is missing; run ./shell/setup-dev.sh first"
    exit 1
fi

if [[ ! -x .venv/bin/python ]]; then
    log "ERROR: .venv is missing; run ./shell/setup-dev.sh first"
    exit 1
fi

if ! .venv/bin/python -c 'import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) else 1)'; then
    log "ERROR: .venv must use Python 3.11, 3.12, 3.13, or 3.14; recreate it with ./shell/setup-dev.sh"
    exit 1
fi

if [[ "$metadata_only" == true ]]; then
    log "Starting metadata conversion"
else
    log "Starting video pipeline"
fi
log "Arguments: $*"
SECONDS=0

set +e
.venv/bin/python -m leo_video_creator "$@"
status=$?
set -e

if [[ $status -eq 0 ]]; then
    if [[ "$metadata_only" == true ]]; then
        log "Metadata conversion completed successfully (${SECONDS}s)"
    else
        log "Video job completed successfully (${SECONDS}s)"
    fi
else
    if [[ "$metadata_only" == true ]]; then
        log "Metadata conversion failed (exit code $status, ${SECONDS}s)"
    else
        log "Video job failed (exit code $status, ${SECONDS}s)"
    fi
fi

exit "$status"
