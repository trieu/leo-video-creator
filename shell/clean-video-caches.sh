#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CACHE_DIR="$ROOT_DIR/.video_store"

if [[ -L "$CACHE_DIR" ]]; then
    echo "ERROR: refusing to clean symbolic link: $CACHE_DIR" >&2
    exit 1
fi

if [[ ! -e "$CACHE_DIR" ]]; then
    echo "Video cache directory does not exist: $CACHE_DIR"
    exit 0
fi

if [[ ! -d "$CACHE_DIR" ]]; then
    echo "ERROR: video cache path is not a directory: $CACHE_DIR" >&2
    exit 1
fi

find "$CACHE_DIR" -mindepth 1 -delete
echo "Cleaned video caches in $CACHE_DIR"
