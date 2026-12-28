#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

fail() {
    printf '[publish] ERROR: %s\n' "$*" >&2
    exit 1
}

usage() {
    cat <<'USAGE'
Usage: ./shell/publish.sh --job-id VIDEO_JOB_ID

Example:
  ./shell/publish.sh --job-id vid-528d0d8550316aa6d0ea7371
USAGE
}

[[ "$#" -eq 2 && "$1" == "--job-id" && -n "$2" ]] || {
    usage >&2
    exit 2
}

JOB_ID="$2"
CONFIG="sample/publish-youtube/publishing.json"
[[ -f "$CONFIG" ]] || fail "publishing config not found: $CONFIG"
[[ -x .venv/bin/python ]] || fail ".venv is missing; run ./shell/setup-dev.sh first"
[[ -x .venv/bin/leo-video-creator ]] || fail "leo-video-creator is not installed in .venv"

TEMP_CONFIG="$(mktemp)"
trap 'rm -f "$TEMP_CONFIG"' EXIT
.venv/bin/python - "$CONFIG" "$TEMP_CONFIG" "$JOB_ID" <<'PY'
import json
import sys
from pathlib import Path

source, target, job_id = sys.argv[1:]
try:
    config = json.loads(Path(source).read_text(encoding="utf-8"))
except (OSError, ValueError) as error:
    raise SystemExit(f"invalid publishing JSON: {error}")
config["job_id"] = job_id
Path(target).write_text(
    json.dumps(config, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY

PUBLISH_OPTIONS=(
    --storage-backend sqlite
    --sqlite-path .video_store/publishing.sqlite3
    --artifact-dir .video_store
)

readarray -t PUBLISHING_CONTEXT < <(
    .venv/bin/python - "$TEMP_CONFIG" <<'PY'
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(".env", override=True)
config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
print(config["platforms"][0]["credentials_ref"])
print(os.getenv("PUBLISHING_CREDENTIAL_PREFIX", "PUBLISHING_"))
print(os.getenv("YOUTUBE_OAUTH_CLIENT_SECRET_FILE", "_secret/client_secret.json"))
print(os.getenv("YOUTUBE_OAUTH_NO_OPEN_BROWSER", ""))
PY
)
[[ "${#PUBLISHING_CONTEXT[@]}" -eq 4 ]] ||
    fail "could not load the YouTube publishing configuration"

CREDENTIALS_REF="${PUBLISHING_CONTEXT[0]}"
CREDENTIAL_PREFIX="${PUBLISHING_CONTEXT[1]}"
CLIENT_SECRET_FILE="${PUBLISHING_CONTEXT[2]}"
OAUTH_NO_OPEN_BROWSER="${PUBLISHING_CONTEXT[3]}"

resolve_youtube_channel() {
    .venv/bin/python - "$CREDENTIALS_REF" "$CREDENTIAL_PREFIX" <<'PY'
import json
import sys

from dotenv import load_dotenv

from leo_video_pipeline.publishing.credentials import (
    EnvironmentCredentialStore,
    PublishingCredentialError,
)
from leo_video_pipeline.publishing.pipeline import default_youtube_adapter_factory

reference, prefix = sys.argv[1:]
load_dotenv(".env", override=True)
try:
    credentials = EnvironmentCredentialStore(prefix=prefix).resolve(reference)
except PublishingCredentialError as error:
    print(f"[publish] YouTube authorization is required: {error}", file=sys.stderr)
    raise SystemExit(3) from None
channel = default_youtube_adapter_factory(credentials).get_account_snapshot()
print(json.dumps(channel.model_dump(mode="json")))
PY
}

authorize_youtube() {
    local no_open_browser=()
    case "$OAUTH_NO_OPEN_BROWSER" in
        1|true|TRUE|yes|YES)
            no_open_browser=(--no-open-browser)
            ;;
    esac

    printf '[publish] Opening Google OAuth so you can sign in and grant YouTube access.\n' >&2
    .venv/bin/python -m leo_auth.youtube \
        --client-secret "$CLIENT_SECRET_FILE" \
        --env-file .env \
        --credentials-ref "$CREDENTIALS_REF" \
        --credential-prefix "$CREDENTIAL_PREFIX" \
        "${no_open_browser[@]}"
}

printf '[publish] Loading and validating job %s\n' "$JOB_ID"
PLAN_JSON="$(
    .venv/bin/leo-video-creator publish plan \
        --config "$TEMP_CONFIG" \
        --job-id "$JOB_ID" \
        --generation-storage-backend sqlite \
        --generation-sqlite-path .video_store/state.sqlite3 \
        --generation-artifact-dir .video_store \
        "${PUBLISH_OPTIONS[@]}"
)"

RECORD_ID="$(
    printf '%s' "$PLAN_JSON" | .venv/bin/python -c \
        'import json, sys; print(json.load(sys.stdin)["publishing_record_id"])'
)" || fail "could not read publishing_record_id from the plan"

if CHANNEL_JSON="$(resolve_youtube_channel)"; then
    :
else
    CHANNEL_STATUS=$?
    if [[ "$CHANNEL_STATUS" -eq 3 ]]; then
        authorize_youtube || fail "YouTube authorization failed"
        CHANNEL_JSON="$(resolve_youtube_channel)" ||
            fail "could not resolve the authorized YouTube channel after login"
    else
        fail "could not resolve the authorized YouTube channel"
    fi
fi

readarray -t CHANNEL < <(
    printf '%s' "$CHANNEL_JSON" | .venv/bin/python -c \
        'import json, sys; value=json.load(sys.stdin); print(value["channel_id"]); print(value["channel_title"])'
)
[[ "${#CHANNEL[@]}" -eq 2 ]] || fail "YouTube returned an invalid channel identity"

printf '[publish] Approving %s (%s)\n' "${CHANNEL[1]}" "${CHANNEL[0]}"
.venv/bin/leo-video-creator publish approve "$RECORD_ID" \
    --channel-id "${CHANNEL[0]}" \
    --channel-title "${CHANNEL[1]}" \
    --actor-ref "shell:publish" \
    --consent-version "youtube-v1" \
    "${PUBLISH_OPTIONS[@]}"

printf '[publish] Uploading %s as record %s\n' "$JOB_ID" "$RECORD_ID"
.venv/bin/leo-video-creator publish execute "$RECORD_ID" "${PUBLISH_OPTIONS[@]}"

printf '[publish] Record ID: %s\n' "$RECORD_ID"
