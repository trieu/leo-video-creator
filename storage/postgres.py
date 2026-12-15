"""Job records, execution locks and the LangGraph checkpointer."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, cast

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .base import JobRecord, JobStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS video_jobs (
    job_id        TEXT PRIMARY KEY,
    spec          JSONB NOT NULL,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    attempts      INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    result        JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
_COLUMNS = "job_id, spec, status, attempts, error, result"
_SETUP_LOCK = 7_240_001  # serialises concurrent schema creation


def _job_record(row: object) -> JobRecord:
    values = cast(dict[str, Any], row)
    return JobRecord(
        job_id=values["job_id"],
        spec=values["spec"],
        status=values["status"],
        attempts=values["attempts"],
        error=values["error"],
        result=values["result"],
    )


class PostgresJobStore(JobStore):
    """PostgreSQL job metadata store with session-scoped advisory locks."""
    def __init__(self, url: str):
        self.url = url

    def _connect(self):
        return psycopg.connect(self.url, autocommit=True, row_factory=dict_row)

    def setup(self) -> None:
        with self._connect() as db:
            encoding = db.info.parameter_status("server_encoding")
            if encoding != "UTF8":
                raise RuntimeError(f"The database must use UTF8 encoding, not {encoding}")
        with self._connect() as db, db.transaction():
            db.execute("SELECT pg_advisory_xact_lock(%s)", (_SETUP_LOCK,))
            db.execute(SCHEMA)

    def create(self, job_id, spec):
        with self._connect() as db:
            row = db.execute(
                f"INSERT INTO video_jobs (job_id, spec) VALUES (%s, %s) "
                f"ON CONFLICT (job_id) DO NOTHING RETURNING {_COLUMNS}", (job_id, Jsonb(spec))).fetchone()
        return (_job_record(row), True) if row else (self.get(job_id), False)

    def get(self, job_id):
        with self._connect() as db:
            row = db.execute(f"SELECT {_COLUMNS} FROM video_jobs WHERE job_id = %s", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown job: {job_id}")
        return _job_record(row)

    def save(self, record):
        with self._connect() as db:
            db.execute(
                "UPDATE video_jobs SET status=%s, attempts=%s, error=%s, result=%s, "
                "updated_at=now() WHERE job_id=%s",
                (record.status, record.attempts, record.error,
                 Jsonb(record.result) if record.result is not None else None, record.job_id))

    @contextmanager
    def lock(self, job_id):
        # A session advisory lock: Postgres releases it if the worker dies, so no stale locks.
        with self._connect() as db:
            row = cast(dict[str, Any] | None, db.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s::text, 0)) AS ok", (job_id,)
            ).fetchone())
            if row is None:
                raise RuntimeError("Advisory lock query returned no row")
            yield row["ok"]


@contextmanager
def postgres_checkpointer(url: str):
    with PostgresSaver.from_conn_string(url) as saver:
        with psycopg.connect(url, autocommit=True) as guard:
            guard.execute("SELECT pg_advisory_lock(%s)", (_SETUP_LOCK + 1,))
            saver.setup()
        yield saver
