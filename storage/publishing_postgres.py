"""PostgreSQL publishing records, audit events, and per-record locks."""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, cast

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from leo_video_pipeline.publishing.models import Platform, PublishingPlan

from .publishing import PublishAuditEvent, PublishRecord, PublishStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS publishing_records (
    job_id               TEXT NOT NULL,
    platform             TEXT NOT NULL,
    publishing_revision  INTEGER NOT NULL,
    publishing_record_id TEXT NOT NULL UNIQUE,
    record               JSONB NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, platform, publishing_revision)
);

CREATE TABLE IF NOT EXISTS publishing_audit_events (
    event_id             TEXT PRIMARY KEY,
    job_id               TEXT NOT NULL,
    platform             TEXT NOT NULL,
    publishing_revision  INTEGER NOT NULL,
    event                JSONB NOT NULL,
    occurred_at          TIMESTAMPTZ NOT NULL,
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
_SETUP_LOCK = 7_240_003


def _record(row: object) -> PublishRecord:
    values = cast(dict[str, Any], row)
    payload = values["record"]
    if isinstance(payload, str):
        return PublishRecord.model_validate_json(payload)
    return PublishRecord.model_validate_json(json.dumps(payload))


def _audit_event(row: object) -> PublishAuditEvent:
    values = cast(dict[str, Any], row)
    payload = values["event"]
    if isinstance(payload, str):
        return PublishAuditEvent.model_validate_json(payload)
    return PublishAuditEvent.model_validate_json(json.dumps(payload))


class PostgresPublishStore(PublishStore):
    """Durable publishing store with session-scoped advisory locks."""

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

    def create(self, plan: PublishingPlan | PublishRecord) -> tuple[PublishRecord, bool]:
        record = plan if isinstance(plan, PublishRecord) else PublishRecord.from_plan(plan)
        payload = record.model_dump(mode="json")
        with self._connect() as db:
            row = db.execute(
                "INSERT INTO publishing_records "
                "(job_id, platform, publishing_revision, publishing_record_id, record) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT "
                "(job_id, platform, publishing_revision) DO NOTHING "
                "RETURNING record",
                (
                    record.job_id,
                    record.platform,
                    record.publishing_revision,
                    record.publishing_record_id,
                    Jsonb(payload),
                ),
            ).fetchone()
        return (_record(row), True) if row else (self.get(
            record.job_id,
            record.platform,
            record.publishing_revision,
        ), False)

    def get(self, job_id: str, platform: Platform, publishing_revision: int) -> PublishRecord:
        with self._connect() as db:
            row = db.execute(
                "SELECT record FROM publishing_records "
                "WHERE job_id=%s AND platform=%s AND publishing_revision=%s",
                (job_id, platform, publishing_revision),
            ).fetchone()
        if not row:
            raise KeyError(f"Unknown publishing record: {job_id}/{platform}/{publishing_revision}")
        return _record(row)

    def list(
        self,
        job_id: str | None = None,
        platform: Platform | None = None,
        publishing_revision: int | None = None,
    ) -> list[PublishRecord]:
        clauses: list[str] = []
        parameters: list[object] = []
        if job_id is not None:
            clauses.append("job_id=%s")
            parameters.append(job_id)
        if platform is not None:
            clauses.append("platform=%s")
            parameters.append(platform)
        if publishing_revision is not None:
            clauses.append("publishing_revision=%s")
            parameters.append(publishing_revision)
        query = "SELECT record FROM publishing_records"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY job_id, platform, publishing_revision"
        with self._connect() as db:
            rows = db.execute(query, parameters).fetchall()
        return [_record(row) for row in rows]

    def save(self, record: PublishRecord) -> None:
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE publishing_records "
                "SET record=%s, updated_at=now() "
                "WHERE job_id=%s AND platform=%s AND publishing_revision=%s "
                "AND publishing_record_id=%s",
                (
                    Jsonb(record.model_dump(mode="json")),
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
                "WHERE job_id=%s AND platform=%s AND publishing_revision=%s",
                (event.job_id, event.platform, event.publishing_revision),
            ).fetchone()
            if record is None:
                raise KeyError(
                    f"Unknown publishing record: {event.job_id}/{event.platform}/{event.publishing_revision}"
                )
            values = cast(dict[str, Any], record)
            if values["publishing_record_id"] != event.publishing_record_id:
                raise ValueError("audit publishing_record_id does not match the stored record")
            db.execute(
                "INSERT INTO publishing_audit_events "
                "(event_id, job_id, platform, publishing_revision, event, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    event.event_id,
                    event.job_id,
                    event.platform,
                    event.publishing_revision,
                    Jsonb(event.model_dump(mode="json")),
                    event.occurred_at,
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
        with self._connect() as db, db.transaction():
            stored = cast(dict[str, Any] | None, db.execute(
                "SELECT publishing_record_id FROM publishing_records "
                "WHERE job_id=%s AND platform=%s AND publishing_revision=%s",
                (record.job_id, record.platform, record.publishing_revision),
            ).fetchone())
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

            cursor = db.execute(
                "UPDATE publishing_records SET record=%s, updated_at=now() "
                "WHERE job_id=%s AND platform=%s AND publishing_revision=%s "
                "AND publishing_record_id=%s",
                (
                    Jsonb(record.model_dump(mode="json")),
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
            db.execute(
                "INSERT INTO publishing_audit_events "
                "(event_id, job_id, platform, publishing_revision, event, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    event.event_id,
                    event.job_id,
                    event.platform,
                    event.publishing_revision,
                    Jsonb(event.model_dump(mode="json")),
                    event.occurred_at,
                ),
            )
            if upload_session_payload is not None:
                db.execute(
                    "INSERT INTO publishing_operation_secrets "
                    "(session_ref, upload_session_payload) VALUES (%s, %s) "
                    "ON CONFLICT (session_ref) DO UPDATE SET "
                    "upload_session_payload=EXCLUDED.upload_session_payload",
                    (session_ref, upload_session_payload),
                )

    def load_upload_session(self, session_ref: str) -> str | None:
        with self._connect() as db:
            row = cast(dict[str, Any] | None, db.execute(
                "SELECT upload_session_payload FROM publishing_operation_secrets "
                "WHERE session_ref=%s",
                (session_ref,),
            ).fetchone())
        return None if row is None else str(row["upload_session_payload"])

    def delete_upload_session(self, session_ref: str) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM publishing_operation_secrets WHERE session_ref=%s",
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
                "WHERE job_id=%s AND platform=%s AND publishing_revision=%s "
                "ORDER BY occurred_at, event_id",
                (job_id, platform, publishing_revision),
            ).fetchall()
        return [_audit_event(row) for row in rows]

    @contextmanager
    def lock(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ):
        key = f"publish:{job_id}:{platform}:{publishing_revision}"
        with self._connect() as db:
            row = cast(dict[str, Any] | None, db.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s::text, 0)) AS ok",
                (key,),
            ).fetchone())
            if row is None:
                raise RuntimeError("PostgreSQL publishing lock query returned no row")
            acquired = bool(row["ok"])
            try:
                yield acquired
            finally:
                if acquired:
                    db.execute("SELECT pg_advisory_unlock(hashtextextended(%s::text, 0))", (key,))
