"""SQLite publishing records, audit events, and per-record locks."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from leo_video_pipeline.publishing.models import Platform, PublishingPlan

from .publishing import PublishAuditEvent, PublishRecord, PublishStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS publishing_records (
    job_id               TEXT NOT NULL,
    platform             TEXT NOT NULL,
    publishing_revision  INTEGER NOT NULL,
    publishing_record_id TEXT NOT NULL UNIQUE,
    record               TEXT NOT NULL,
    created_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (job_id, platform, publishing_revision)
);

CREATE TABLE IF NOT EXISTS publishing_audit_events (
    event_id             TEXT PRIMARY KEY,
    job_id               TEXT NOT NULL,
    platform             TEXT NOT NULL,
    publishing_revision  INTEGER NOT NULL,
    event                TEXT NOT NULL,
    occurred_at          TEXT NOT NULL,
    FOREIGN KEY (
        job_id,
        platform,
        publishing_revision
    ) REFERENCES publishing_records (
        job_id,
        platform,
        publishing_revision
    )
);

CREATE INDEX IF NOT EXISTS publishing_records_job_idx
    ON publishing_records (job_id, platform, publishing_revision);
CREATE INDEX IF NOT EXISTS publishing_audit_record_idx
    ON publishing_audit_events (
        job_id,
        platform,
        publishing_revision,
        occurred_at,
        event_id
    );

CREATE TABLE IF NOT EXISTS publishing_operation_secrets (
    session_ref TEXT PRIMARY KEY,
    upload_session_payload TEXT NOT NULL
);
"""
_WRITE_TIMEOUT_SECONDS = 5.0


class SqlitePublishStore(PublishStore):
    """Durable publishing store whose tables are independent of ``video_jobs``."""

    def __init__(self, path: str | Path):
        if str(path) == ":memory:":
            raise ValueError("SQLITE_PATH must name a file for durable publishing storage")
        self.path = Path(path).expanduser().resolve()
        self.lock_dir = self.path.with_name(f"{self.path.stem}.publishing-locks")

    def _connect(
        self,
        path: Path | None = None,
        *,
        timeout: float = _WRITE_TIMEOUT_SECONDS,
    ) -> sqlite3.Connection:
        database = path or self.path
        database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(database, timeout=timeout, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def setup(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
            db.executescript(SCHEMA)

    def create(self, plan: PublishingPlan | PublishRecord) -> tuple[PublishRecord, bool]:
        record = plan if isinstance(plan, PublishRecord) else PublishRecord.from_plan(plan)
        with self._connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO publishing_records "
                "(job_id, platform, publishing_revision, publishing_record_id, record) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    record.job_id,
                    record.platform,
                    record.publishing_revision,
                    record.publishing_record_id,
                    record.model_dump_json(),
                ),
            )
            created = cursor.rowcount == 1
            row = db.execute(
                "SELECT record FROM publishing_records "
                "WHERE job_id=? AND platform=? AND publishing_revision=?",
                (record.job_id, record.platform, record.publishing_revision),
            ).fetchone()
        if row is None:
            raise RuntimeError(f"SQLite did not persist publishing record: {record.publishing_record_id}")
        return PublishRecord.model_validate_json(row["record"]), created

    def get(self, job_id: str, platform: Platform, publishing_revision: int) -> PublishRecord:
        with self._connect() as db:
            row = db.execute(
                "SELECT record FROM publishing_records "
                "WHERE job_id=? AND platform=? AND publishing_revision=?",
                (job_id, platform, publishing_revision),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown publishing record: {job_id}/{platform}/{publishing_revision}")
        return PublishRecord.model_validate_json(row["record"])

    def list(
        self,
        job_id: str | None = None,
        platform: Platform | None = None,
        publishing_revision: int | None = None,
    ) -> list[PublishRecord]:
        clauses: list[str] = []
        parameters: list[object] = []
        if job_id is not None:
            clauses.append("job_id=?")
            parameters.append(job_id)
        if platform is not None:
            clauses.append("platform=?")
            parameters.append(platform)
        if publishing_revision is not None:
            clauses.append("publishing_revision=?")
            parameters.append(publishing_revision)
        query = "SELECT record FROM publishing_records"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY job_id, platform, publishing_revision"
        with self._connect() as db:
            rows = db.execute(query, parameters).fetchall()
        return [PublishRecord.model_validate_json(row["record"]) for row in rows]

    def save(self, record: PublishRecord) -> None:
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE publishing_records SET record=?, updated_at=? "
                "WHERE job_id=? AND platform=? AND publishing_revision=? "
                "AND publishing_record_id=?",
                (
                    record.model_dump_json(),
                    record.updated_at.isoformat(),
                    record.job_id,
                    record.platform,
                    record.publishing_revision,
                    record.publishing_record_id,
                ),
            )
        if cursor.rowcount != 1:
            raise KeyError(
                f"Unknown publishing record: {record.job_id}/{record.platform}/{record.publishing_revision}"
            )

    def append_audit(self, event: PublishAuditEvent) -> None:
        with self._connect() as db:
            record = db.execute(
                "SELECT publishing_record_id FROM publishing_records "
                "WHERE job_id=? AND platform=? AND publishing_revision=?",
                (event.job_id, event.platform, event.publishing_revision),
            ).fetchone()
            if record is None:
                raise KeyError(
                    f"Unknown publishing record: {event.job_id}/{event.platform}/{event.publishing_revision}"
                )
            if record["publishing_record_id"] != event.publishing_record_id:
                raise ValueError("audit publishing_record_id does not match the stored record")
            db.execute(
                "INSERT INTO publishing_audit_events "
                "(event_id, job_id, platform, publishing_revision, event, occurred_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    event.job_id,
                    event.platform,
                    event.publishing_revision,
                    event.model_dump_json(),
                    event.occurred_at.isoformat(),
                ),
            )

    def transition(
        self,
        record: PublishRecord,
        event: PublishAuditEvent,
        *,
        upload_session_payload: str | None = None,
    ) -> None:
        session_ref = record.upload_session_ref
        if upload_session_payload is not None and session_ref is None:
            raise ValueError("upload session payload requires upload_session_ref on the record")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                stored = db.execute(
                    "SELECT publishing_record_id FROM publishing_records "
                    "WHERE job_id=? AND platform=? AND publishing_revision=?",
                    (record.job_id, record.platform, record.publishing_revision),
                ).fetchone()
                if stored is None:
                    raise KeyError(
                        f"Unknown publishing record: {record.job_id}/{record.platform}/{record.publishing_revision}"
                    )
                if stored["publishing_record_id"] != record.publishing_record_id:
                    raise ValueError("publishing_record_id cannot change during a transition")
                if (
                    event.job_id != record.job_id
                    or event.platform != record.platform
                    or event.publishing_revision != record.publishing_revision
                ):
                    raise ValueError("audit identity does not match the publishing record")
                if event.publishing_record_id != record.publishing_record_id:
                    raise ValueError("audit publishing_record_id does not match the stored record")
                if event.to_status != record.operation_status or event.error != record.error:
                    raise ValueError("audit outcome does not match the publishing record")

                db.execute(
                    "UPDATE publishing_records SET record=?, updated_at=? "
                    "WHERE job_id=? AND platform=? AND publishing_revision=? "
                    "AND publishing_record_id=?",
                    (
                        record.model_dump_json(),
                        record.updated_at.isoformat(),
                        record.job_id,
                        record.platform,
                        record.publishing_revision,
                        record.publishing_record_id,
                    ),
                )
                db.execute(
                    "INSERT INTO publishing_audit_events "
                    "(event_id, job_id, platform, publishing_revision, event, occurred_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        event.event_id,
                        event.job_id,
                        event.platform,
                        event.publishing_revision,
                        event.model_dump_json(),
                        event.occurred_at.isoformat(),
                    ),
                )
                if upload_session_payload is not None:
                    db.execute(
                        "INSERT INTO publishing_operation_secrets "
                        "(session_ref, upload_session_payload) VALUES (?, ?) "
                        "ON CONFLICT(session_ref) DO UPDATE SET "
                        "upload_session_payload=excluded.upload_session_payload",
                        (session_ref, upload_session_payload),
                    )
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def load_upload_session(self, session_ref: str) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT upload_session_payload FROM publishing_operation_secrets "
                "WHERE session_ref=?",
                (session_ref,),
            ).fetchone()
        return None if row is None else str(row["upload_session_payload"])

    def delete_upload_session(self, session_ref: str) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM publishing_operation_secrets WHERE session_ref=?",
                (session_ref,),
            )

    def list_audit(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ) -> list[PublishAuditEvent]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT event FROM publishing_audit_events "
                "WHERE job_id=? AND platform=? AND publishing_revision=? "
                "ORDER BY occurred_at, event_id",
                (job_id, platform, publishing_revision),
            ).fetchall()
        return [PublishAuditEvent.model_validate_json(row["event"]) for row in rows]

    @contextmanager
    def lock(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ):
        key = f"publish:{job_id}:{platform}:{publishing_revision}"
        lock_path = self.lock_dir / f"{sha256(key.encode()).hexdigest()}.sqlite3"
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
