#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

log() {
    printf '[setup-dev] %s\n' "$*"
}

fail() {
    printf '[setup-dev] ERROR: %s\n' "$*" >&2
    exit 1
}

log "Workspace: $ROOT_DIR"

require_python_311() {
    local python="$1"
    if ! command -v "$python" >/dev/null 2>&1 && [[ ! -x "$python" ]]; then
        return 1
    fi
    "$python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

resolve_python() {
    if [[ -n "${PYTHON:-}" ]]; then
        if require_python_311 "$PYTHON"; then
            printf '%s\n' "$PYTHON"
            return 0
        fi
        fail "PYTHON must run Python 3.11 or newer: $PYTHON"
    fi

    local candidate
    for candidate in python3.12 python3.13 python3.11 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 && require_python_311 "$candidate"; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    fail "Python 3.11 or newer is required. Set PYTHON=/path/to/python."
}

if [[ ! -f .env ]]; then
    [[ -f .env.example ]] || fail ".env.example is missing"
    cp .env.example .env
    log "Created .env from .env.example"
else
    log ".env already exists"
fi
chmod 600 .env

trim_whitespace() {
    local text="$1"
    text="${text#"${text%%[![:space:]]*}"}"
    text="${text%"${text##*[![:space:]]}"}"
    printf '%s' "$text"
}

while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    line="$(trim_whitespace "$line")"
    [[ -z "$line" || "$line" == "#"* ]] && continue

    if [[ "$line" == export\ * ]]; then
        line="$(trim_whitespace "${line#export}")"
    fi
    [[ "$line" == *=* ]] || continue

    key="$(trim_whitespace "${line%%=*}")"
    value="$(trim_whitespace "${line#*=}")"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue

    if [[ ( "$value" == \"*\" && "$value" == *\" ) ||
          ( "$value" == \'*\' && "$value" == *\' ) ]]; then
        value="${value:1:${#value}-2}"
    elif [[ "$value" == *[[:space:]]#* ]]; then
        value="$(trim_whitespace "${value%%[[:space:]]#*}")"
    fi

    case "$key" in
        POSTGRES_USER|POSTGRES_PASSWORD|POSTGRES_HOST_PORT|POSTGRES_HOST_BIND|POSTGRES_DB|STORAGE_BACKEND|DATABASE_URL)
            export "$key=$value"
            ;;
    esac
done < .env

POSTGRES_USER="${POSTGRES_USER:-postgres}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-password}"
POSTGRES_HOST_PORT="${POSTGRES_HOST_PORT:-5433}"
POSTGRES_HOST_BIND="${POSTGRES_HOST_BIND:-127.0.0.1}"
STORAGE_BACKEND="${STORAGE_BACKEND:-}"

ensure_postgres() {
    if ! command -v docker >/dev/null 2>&1; then
        fail "Docker is required for local PostgreSQL setup or remove STORAGE_BACKEND=postgres"
    fi
    if ! docker info >/dev/null 2>&1; then
        fail "Docker is installed but the daemon is unavailable"
    fi

    if docker container inspect pgsql18_vector >/dev/null 2>&1; then
        if [[ "$(docker inspect -f '{{.State.Running}}' pgsql18_vector)" != "true" ]]; then
            log "Starting PostgreSQL container pgsql18_vector"
            docker start pgsql18_vector >/dev/null
        else
            log "PostgreSQL container pgsql18_vector is already running"
        fi
    else
        if ! docker compose version >/dev/null 2>&1; then
            fail "Docker Compose is required to create the local PostgreSQL container"
        fi
        log "Creating PostgreSQL container pgsql18_vector"
        docker compose up -d postgres
    fi

    log "Waiting for PostgreSQL readiness"
    for _ in {1..60}; do
        if docker exec pgsql18_vector pg_isready -U "$POSTGRES_USER" -d postgres >/dev/null 2>&1; then
            log "PostgreSQL is ready"
            break
        fi
        sleep 1
    done

    if ! docker exec pgsql18_vector pg_isready -U "$POSTGRES_USER" -d postgres >/dev/null 2>&1; then
        fail "PostgreSQL container pgsql18_vector did not become ready"
    fi

    if ! docker exec pgsql18_vector psql -U "$POSTGRES_USER" -d postgres -tAc \
        "SELECT 1 FROM pg_database WHERE datname = 'agent_video'" | grep -q 1; then
        log "Creating database agent_video"
        docker exec pgsql18_vector createdb -U "$POSTGRES_USER" -O "$POSTGRES_USER" agent_video
    else
        log "Database agent_video already exists"
    fi

    docker exec pgsql18_vector psql -U "$POSTGRES_USER" -d agent_video -v ON_ERROR_STOP=1 \
        -c "CREATE EXTENSION IF NOT EXISTS postgis;" >/dev/null
    log "Enabled PostGIS in agent_video"

    if docker exec pgsql18_vector psql -U "$POSTGRES_USER" -d postgres -tAc \
        "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'" | grep -q 1; then
        docker exec pgsql18_vector psql -U "$POSTGRES_USER" -d agent_video -v ON_ERROR_STOP=1 \
            -c "CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null
        log "Enabled pgvector in agent_video"
    fi
}

database_url_is_local() {
    [[ -z "${DATABASE_URL:-}" ]] && return 0

    local authority host
    authority="${DATABASE_URL#*://}"
    authority="${authority%%/*}"
    authority="${authority##*@}"
    host="${authority%%:*}"

    case "$host" in
        localhost|127.0.0.1|0.0.0.0|::1) return 0 ;;
        *) return 1 ;;
    esac
}

if [[ -z "$STORAGE_BACKEND" && -n "${DATABASE_URL:-}" ]]; then
    STORAGE_BACKEND=postgres
elif [[ -z "$STORAGE_BACKEND" ]]; then
    STORAGE_BACKEND=sqlite
fi

case "$STORAGE_BACKEND" in
    memory|sqlite)
        log "PostgreSQL setup skipped; STORAGE_BACKEND=$STORAGE_BACKEND"
        ;;
    postgres)
        if [[ -z "${DATABASE_URL:-}" ]]; then
            DATABASE_URL="postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST_BIND}:${POSTGRES_HOST_PORT}/agent_video"
            export DATABASE_URL
            log "Using local PostgreSQL URL: $DATABASE_URL"
        fi
        if database_url_is_local; then
            ensure_postgres
        else
            log "Using external PostgreSQL URL; skipping local Docker setup"
        fi
        ;;
    *)
        fail "Unknown STORAGE_BACKEND='$STORAGE_BACKEND'. Use memory, sqlite, or postgres."
        ;;
esac

check_media_tools() {
    if ! command -v ffmpeg >/dev/null 2>&1; then
        fail "FFmpeg is required. Install FFmpeg with libass support and rerun setup."
    fi
    if ! command -v ffprobe >/dev/null 2>&1; then
        fail "ffprobe is required. Install FFprobe and rerun setup."
    fi
    if ! ffmpeg -hide_banner -h filter=ass >/dev/null 2>&1; then
        fail "FFmpeg is missing the libass 'ass' subtitle filter"
    fi
    log "FFmpeg and ffprobe are available with libass support"
}

check_media_tools

if [[ ! -d .venv ]]; then
    log "Creating Python virtual environment .venv"
    BOOTSTRAP_PYTHON="$(resolve_python)"
    "$BOOTSTRAP_PYTHON" -m venv .venv
else
    log "Python virtual environment .venv already exists"
    if ! require_python_311 .venv/bin/python; then
        fail "Existing .venv uses Python below 3.11. Recreate it with Python 3.11 or newer."
    fi
fi

log "Installing development dependencies"
.venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
.venv/bin/python -m pip install --disable-pip-version-check -q -e ".[dev]" -r requirements-dev.txt

log "Development setup complete"
