#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "Created .env from .env.example"
fi

ensure_postgres() {
    if ! command -v docker >/dev/null 2>&1; then
        echo "Docker is not installed; PostgreSQL is not managed automatically."
        return
    fi

    if docker container inspect pgsql18_vector >/dev/null 2>&1; then
        if [[ "$(docker inspect -f '{{.State.Running}}' pgsql18_vector)" != "true" ]]; then
            docker start pgsql18_vector >/dev/null
            echo "Started PostgreSQL container pgsql18_vector"
        fi
    else
        docker compose up -d postgres
        echo "Created and started PostgreSQL container pgsql18_vector"
    fi

    for _ in {1..30}; do
        if docker exec pgsql18_vector pg_isready -U postgres -d postgres >/dev/null 2>&1; then
            break
        fi
        sleep 1
    done

    if ! docker exec pgsql18_vector pg_isready -U postgres -d postgres >/dev/null 2>&1; then
        echo "PostgreSQL container pgsql18_vector did not become ready."
        return 1
    fi

    docker exec pgsql18_vector psql -U postgres -d postgres -tAc \
        "SELECT 1 FROM pg_database WHERE datname = 'agent_video'" | grep -q 1 ||
        docker exec pgsql18_vector createdb -U postgres -O postgres agent_video

    docker exec pgsql18_vector psql -U postgres -d postgres -tAc \
        "SELECT 1 FROM pg_database WHERE datname = 'dagster'" | grep -q 1 ||
        docker exec pgsql18_vector createdb -U postgres -O postgres dagster

    docker exec pgsql18_vector psql -U postgres -d agent_video -v ON_ERROR_STOP=1 \
        -c "CREATE EXTENSION IF NOT EXISTS postgis;" >/dev/null

    if docker exec pgsql18_vector psql -U postgres -d postgres -tAc \
        "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'" | grep -q 1; then
        docker exec pgsql18_vector psql -U postgres -d agent_video -v ON_ERROR_STOP=1 \
            -c "CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null
    fi
}

ensure_postgres

if [[ ! -d .venv ]]; then
    python3 -m venv .venv
fi

source .venv/bin/activate
python -m pip install -r requirements-dev.txt

exec python main.py "$@"