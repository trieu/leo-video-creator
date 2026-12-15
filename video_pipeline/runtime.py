"""Composition root: configure artifacts and durable pipeline state."""
from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from storage import InMemoryJobStore, LocalArtifactStore

from .config import Settings
from .service import VideoService

STORAGE_BACKENDS = frozenset({"memory", "sqlite", "postgres"})


def _storage_backend() -> str:
    backend = os.getenv("STORAGE_BACKEND", "").strip().lower()
    if not backend:
        backend = "postgres" if os.getenv("DATABASE_URL") else "memory"
    if backend not in STORAGE_BACKENDS:
        choices = ", ".join(sorted(STORAGE_BACKENDS))
        raise ValueError(f"Unknown STORAGE_BACKEND={backend!r}; choose one of: {choices}")
    return backend


@contextmanager
def open_service() -> Generator[VideoService, None, None]:
    settings = Settings.from_env()
    artifacts = LocalArtifactStore(Path(os.getenv("ARTIFACT_DIR", ".video_store")))
    backend = _storage_backend()

    if backend == "memory":
        yield VideoService(settings, InMemoryJobStore(), artifacts, InMemorySaver())
        return

    if backend == "sqlite":
        from storage.sqlite import SqliteJobStore, sqlite_checkpointer

        jobs = SqliteJobStore(os.getenv("SQLITE_PATH", ".video_store/state.sqlite3"))
        jobs.setup()
        with sqlite_checkpointer(jobs.checkpoint_path) as checkpointer:
            yield VideoService(settings, jobs, artifacts, checkpointer)
        return

    from storage.postgres import PostgresJobStore, postgres_checkpointer

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("STORAGE_BACKEND=postgres requires DATABASE_URL")
    jobs = PostgresJobStore(database_url)
    jobs.setup()
    with postgres_checkpointer(database_url) as checkpointer:
        yield VideoService(settings, jobs, artifacts, checkpointer)
