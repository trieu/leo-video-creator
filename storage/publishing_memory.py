"""In-memory publishing state for development and tests."""
from __future__ import annotations

import threading
from collections.abc import Generator
from contextlib import contextmanager

from leo_video_pipeline.publishing.models import Platform, PublishingPlan

from .publishing import PublishAuditEvent, PublishRecord, PublishStore


def _key(job_id: str, platform: Platform, publishing_revision: int) -> tuple[str, str, int]:
    return job_id, platform, publishing_revision


class InMemoryPublishStore(PublishStore):
    """Single-process publishing store with atomic creates and append-only audit."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, int], PublishRecord] = {}
        self._audit: dict[tuple[str, str, int], list[PublishAuditEvent]] = {}
        self._upload_sessions: dict[str, str] = {}
        self._locked: set[tuple[str, str, int]] = set()
        self._guard = threading.Lock()

    def create(self, plan: PublishingPlan | PublishRecord) -> tuple[PublishRecord, bool]:
        record = plan if isinstance(plan, PublishRecord) else PublishRecord.from_plan(plan)
        key = _key(record.job_id, record.platform, record.publishing_revision)
        with self._guard:
            existing = self._records.get(key)
            if existing is not None:
                return existing, False
            self._records[key] = record
            return record, True

    def get(self, job_id: str, platform: Platform, publishing_revision: int) -> PublishRecord:
        with self._guard:
            try:
                return self._records[_key(job_id, platform, publishing_revision)]
            except KeyError as error:
                raise KeyError(f"Unknown publishing record: {job_id}/{platform}/{publishing_revision}") from error

    def list(
        self,
        job_id: str | None = None,
        platform: Platform | None = None,
        publishing_revision: int | None = None,
    ) -> list[PublishRecord]:
        with self._guard:
            records = [
                record
                for record in self._records.values()
                if (job_id is None or record.job_id == job_id)
                and (platform is None or record.platform == platform)
                and (publishing_revision is None or record.publishing_revision == publishing_revision)
            ]
        return sorted(records, key=lambda record: (record.job_id, record.platform, record.publishing_revision))

    def save(self, record: PublishRecord) -> None:
        key = _key(record.job_id, record.platform, record.publishing_revision)
        with self._guard:
            if key not in self._records:
                raise KeyError(f"Unknown publishing record: {record.job_id}/{record.platform}/{record.publishing_revision}")
            if self._records[key].publishing_record_id != record.publishing_record_id:
                raise ValueError("publishing_record_id cannot change during a transition")
            self._records[key] = record

    def append_audit(self, event: PublishAuditEvent) -> None:
        key = _key(event.job_id, event.platform, event.publishing_revision)
        with self._guard:
            record = self._records.get(key)
            if record is None:
                raise KeyError(f"Unknown publishing record: {event.job_id}/{event.platform}/{event.publishing_revision}")
            if record.publishing_record_id != event.publishing_record_id:
                raise ValueError("audit publishing_record_id does not match the stored record")
            events = self._audit.setdefault(key, [])
            if any(
                existing.event_id == event.event_id
                for record_events in self._audit.values()
                for existing in record_events
            ):
                raise ValueError(f"Duplicate audit event: {event.event_id}")
            events.append(event)

    def transition(
        self,
        record: PublishRecord,
        event: PublishAuditEvent,
        *,
        upload_session_payload: str | None = None,
    ) -> None:
        key = _key(record.job_id, record.platform, record.publishing_revision)
        with self._guard:
            existing = self._records.get(key)
            if existing is None:
                raise KeyError(
                    f"Unknown publishing record: {record.job_id}/{record.platform}/{record.publishing_revision}"
                )
            if existing.publishing_record_id != record.publishing_record_id:
                raise ValueError("publishing_record_id cannot change during a transition")
            if _key(event.job_id, event.platform, event.publishing_revision) != key:
                raise ValueError("audit identity does not match the publishing record")
            if event.publishing_record_id != record.publishing_record_id:
                raise ValueError("audit publishing_record_id does not match the stored record")
            if event.to_status != record.operation_status or event.error != record.error:
                raise ValueError("audit outcome does not match the publishing record")
            if any(
                existing_event.event_id == event.event_id
                for record_events in self._audit.values()
                for existing_event in record_events
            ):
                raise ValueError(f"Duplicate audit event: {event.event_id}")
            session_ref = record.upload_session_ref
            if upload_session_payload is not None and session_ref is None:
                raise ValueError("upload session payload requires upload_session_ref on the record")

            self._records[key] = record
            self._audit.setdefault(key, []).append(event)
            if upload_session_payload is not None:
                self._upload_sessions[session_ref] = upload_session_payload

    def load_upload_session(self, session_ref: str) -> str | None:
        with self._guard:
            return self._upload_sessions.get(session_ref)

    def delete_upload_session(self, session_ref: str) -> None:
        with self._guard:
            self._upload_sessions.pop(session_ref, None)

    def list_audit(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ) -> list[PublishAuditEvent]:
        with self._guard:
            return list(self._audit.get(_key(job_id, platform, publishing_revision), ()))

    @contextmanager
    def lock(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ) -> Generator[bool, None, None]:
        key = _key(job_id, platform, publishing_revision)
        with self._guard:
            acquired = key not in self._locked
            if acquired:
                self._locked.add(key)
        try:
            yield acquired
        finally:
            if acquired:
                with self._guard:
                    self._locked.discard(key)
