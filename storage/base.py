"""Storage interfaces, plus local implementations for development and tests."""
from __future__ import annotations

import json
import os
import tempfile
import threading
from abc import ABC, abstractmethod
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path


class ArtifactStore(ABC):
    """Flat key/value blob store. A key is either absent or complete, never half-written."""

    @abstractmethod
    def put_bytes(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    def get_bytes(self, key: str) -> bytes: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def list(self, prefix: str) -> list[str]: ...

    def put_file(self, key: str, path: Path) -> None:
        self.put_bytes(key, path.read_bytes())

    def get_file(self, key: str, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.get_bytes(key))
        return path

    def put_json(self, key: str, value) -> None:
        self.put_bytes(key, json.dumps(value, ensure_ascii=False, indent=2).encode())

    def get_json(self, key: str):
        return json.loads(self.get_bytes(key))


class LocalArtifactStore(ArtifactStore):
    """Filesystem artifact store with atomic writes and path traversal protection."""
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"Key escapes the store: {key}")
        return path

    def put_bytes(self, key, data):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, path)

    def get_bytes(self, key):
        return self._path(key).read_bytes()

    def exists(self, key):
        return self._path(key).is_file()

    def list(self, prefix):
        keys = (p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())
        return sorted(k for k in keys if k.startswith(prefix))


@dataclass(frozen=True)
class JobRecord:
    """Persisted job identity, status, retry count, and result."""
    job_id: str
    spec: dict
    status: str = "queued"       # queued | running | succeeded | failed
    attempts: int = 0
    error: str | None = None
    result: dict | None = None


class JobStore(ABC):
    """Persistence contract for job metadata and exclusive execution locks."""
    @abstractmethod
    def create(self, job_id: str, spec: dict) -> tuple[JobRecord, bool]:
        """Insert unless present. Returns (record, created)."""

    @abstractmethod
    def get(self, job_id: str) -> JobRecord: ...

    @abstractmethod
    def save(self, record: JobRecord) -> None: ...

    @abstractmethod
    @contextmanager
    def lock(self, job_id: str) -> Generator[bool, None, None]:
        """Non-blocking exclusive execution lock; yields False if someone else holds it."""

    def update(self, job_id: str, **changes) -> JobRecord:
        record = replace(self.get(job_id), **changes)
        self.save(record)
        return record

    def requeue(self, job_id: str) -> JobRecord:
        return self.update(job_id, status="queued", error=None)


class InMemoryJobStore(JobStore):
    """Single-process job store for ephemeral development and tests."""
    def __init__(self):
        self._records: dict[str, JobRecord] = {}
        self._locked: set[str] = set()
        self._guard = threading.Lock()

    def create(self, job_id, spec):
        with self._guard:
            created = job_id not in self._records
            if created:
                self._records[job_id] = JobRecord(job_id, spec)
            return self._records[job_id], created

    def get(self, job_id):
        if job_id not in self._records:
            raise KeyError(f"Unknown job: {job_id}")
        return self._records[job_id]

    def save(self, record):
        self._records[record.job_id] = record

    @contextmanager
    def lock(self, job_id) -> Generator[bool, None, None]:
        with self._guard:
            acquired = job_id not in self._locked
            self._locked.add(job_id)
        try:
            yield acquired
        finally:
            if acquired:
                self._locked.discard(job_id)
