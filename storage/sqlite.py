"""SQLite job records, execution locks, and LangGraph checkpoints."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from .base import JobRecord, JobStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS video_jobs (
    job_id     TEXT PRIMARY KEY,
    spec       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'queued'
               CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    result     TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""
_COLUMNS = "job_id, spec, status, attempts, error, result"
_WRITE_TIMEOUT_SECONDS = 5.0


def _job_record(row: sqlite3.Row) -> JobRecord:
    return JobRecord(
        job_id=row["job_id"],
        spec=json.loads(row["spec"]),
        status=row["status"],
        attempts=row["attempts"],
        error=row["error"],
        result=json.loads(row["result"]) if row["result"] is not None else None,
    )


class SqliteJobStore(JobStore):
    """Durable SQLite job store with independent per-job lock databases."""
    def __init__(self, path: str | Path):
        if str(path) == ":memory:":
            raise ValueError("SQLITE_PATH must name a file for durable storage")
        self.path = Path(path).expanduser().resolve()
        self.lock_dir = self.path.with_name(f"{self.path.stem}.locks")
        self.checkpoint_path = self.path.with_name(f"{self.path.stem}.checkpoints.sqlite3")

    def _connect(self, path: Path | None = None, *, timeout: float = _WRITE_TIMEOUT_SECONDS) -> sqlite3.Connection:
        database = path or self.path
        database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(database, timeout=timeout, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def setup(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
            db.executescript(SCHEMA)

    def create(self, job_id, spec):
        encoded = json.dumps(spec, ensure_ascii=False)
        with self._connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO video_jobs (job_id, spec) VALUES (?, ?)",
                (job_id, encoded),
            )
            created = cursor.rowcount == 1
            row = db.execute(
                f"SELECT {_COLUMNS} FROM video_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError(f"SQLite did not persist job: {job_id}")
        return _job_record(row), created

    def get(self, job_id):
        with self._connect() as db:
            row = db.execute(
                f"SELECT {_COLUMNS} FROM video_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown job: {job_id}")
        return _job_record(row)

    def save(self, record):
        with self._connect() as db:
            db.execute(
                "UPDATE video_jobs SET status=?, attempts=?, error=?, result=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE job_id=?",
                (
                    record.status,
                    record.attempts,
                    record.error,
                    json.dumps(record.result, ensure_ascii=False) if record.result is not None else None,
                    record.job_id,
                ),
            )

    @contextmanager
    def lock(self, job_id):
        # A separate database lets this lock remain held while jobs and checkpoints are updated.
        lock_path = self.lock_dir / f"{sha256(job_id.encode()).hexdigest()}.sqlite3"
        connection = self._connect(lock_path, timeout=0)
        try:
            try:
                connection.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if "locked" not in str(error).lower():
                    raise
                yield False
                return
            yield True
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()


@contextmanager
def sqlite_checkpointer(path: str | Path):
    database = Path(path).expanduser().resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(database)) as saver:
        saver.setup()
        yield saver
