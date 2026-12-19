"""Composition root: configure artifacts and durable pipeline state."""
from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, TypeAlias, cast

from langgraph.checkpoint.memory import InMemorySaver

from storage import InMemoryJobStore, LocalArtifactStore

from .config import Settings
from .service import VideoService

StorageBackend: TypeAlias = Literal["memory", "sqlite", "postgres"]
STORAGE_BACKENDS: frozenset[StorageBackend] = frozenset({"memory", "sqlite", "postgres"})


def _storage_backend(override: str | None = None) -> StorageBackend:
    backend = (override or os.getenv("STORAGE_BACKEND", "")).strip().lower()
    if not backend:
        backend = "postgres" if os.getenv("DATABASE_URL") else "sqlite"
    if backend not in STORAGE_BACKENDS:
        choices = ", ".join(sorted(STORAGE_BACKENDS))
        raise ValueError(f"Unknown STORAGE_BACKEND={backend!r}; choose one of: {choices}")
    return cast(StorageBackend, backend)


@contextmanager
def open_service(
    settings: Settings | None = None,
    *,
    storage_backend: StorageBackend | None = None,
    sqlite_path: str | os.PathLike[str] | None = None,
    database_url: str | None = None,
    artifact_dir: str | os.PathLike[str] | None = None,
) -> Generator[VideoService, None, None]:
    settings = settings or Settings.from_env()
    artifacts = LocalArtifactStore(
        Path(artifact_dir or os.getenv("ARTIFACT_DIR", ".video_store"))
    )
    backend = _storage_backend(storage_backend)

    if backend == "memory":
        yield VideoService(settings, InMemoryJobStore(), artifacts, InMemorySaver())
        return

    if backend == "sqlite":
        from storage.sqlite import SqliteJobStore, sqlite_checkpointer

        jobs = SqliteJobStore(
            Path(sqlite_path or os.getenv("SQLITE_PATH", ".video_store/state.sqlite3"))
        )
        jobs.setup()
        with sqlite_checkpointer(jobs.checkpoint_path) as checkpointer:
            yield VideoService(settings, jobs, artifacts, checkpointer)
        return

    from storage.postgres import PostgresJobStore, postgres_checkpointer

    resolved_database_url = database_url or os.getenv("DATABASE_URL")
    if not resolved_database_url:
        raise RuntimeError("STORAGE_BACKEND=postgres requires DATABASE_URL")
    jobs = PostgresJobStore(resolved_database_url)
    jobs.setup()
    with postgres_checkpointer(resolved_database_url) as checkpointer:
        yield VideoService(settings, jobs, artifacts, checkpointer)
