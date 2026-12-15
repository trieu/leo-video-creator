#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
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
    if [[ -n "${PYTHON:-}" ]] && require_python_311 "$PYTHON"; then
        printf '%s\n' "$PYTHON"
    elif command -v python3.12 >/dev/null 2>&1 && require_python_311 python3.12; then
        printf '%s\n' python3.12
    elif command -v python3.11 >/dev/null 2>&1 && require_python_311 python3.11; then
        printf '%s\n' python3.11
    else
        fail "Python 3.11 or newer is required. Set PYTHON=/path/to/python3.11"
    fi
}

if [[ ! -f .env ]]; then
    [[ -f .env.example ]] || fail ".env.example is missing"
    cp .env.example .env
    log "Created .env from .env.example"
else
    log ".env already exists"
fi

while IFS='=' read -r key value; do
    value="${value%$'\r'}"
    case "$key" in
        POSTGRES_USER) export POSTGRES_USER="$value" ;;
        POSTGRES_PASSWORD) export POSTGRES_PASSWORD="$value" ;;
        STORAGE_BACKEND) export STORAGE_BACKEND="$value" ;;
        DATABASE_URL) export DATABASE_URL="$value" ;;
    esac
done < .env

POSTGRES_USER="${POSTGRES_USER:-postgres}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-password}"
STORAGE_BACKEND="${STORAGE_BACKEND:-}"

ensure_postgres() {
    if ! command -v docker >/dev/null 2>&1; then
        log "Docker is unavailable; skipping PostgreSQL container setup"
        return 0
    fi

    if docker container inspect pgsql18_vector >/dev/null 2>&1; then
        if [[ "$(docker inspect -f '{{.State.Running}}' pgsql18_vector)" != "true" ]]; then
            log "Starting PostgreSQL container pgsql18_vector"
            docker start pgsql18_vector >/dev/null
        else
            log "PostgreSQL container pgsql18_vector is already running"
        fi
    else
        log "Creating PostgreSQL container pgsql18_vector"
        docker compose up -d postgres
    fi

    log "Waiting for PostgreSQL readiness"
    for _ in {1..30}; do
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

if [[ -z "$STORAGE_BACKEND" && -n "${DATABASE_URL:-}" ]]; then
    STORAGE_BACKEND=postgres
fi
if [[ "$STORAGE_BACKEND" == "postgres" ]]; then
    ensure_postgres
else
    log "PostgreSQL setup skipped; STORAGE_BACKEND=${STORAGE_BACKEND:-memory}"
fi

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
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements-dev.txt

log "Development setup complete"
