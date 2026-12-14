"""Composition root: pick backends from the environment."""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from storage import InMemoryJobStore, LocalArtifactStore

from .config import Settings
from .service import VideoService


@contextmanager
def open_service(require_persistent: bool = False) -> Iterator[VideoService]:
    database_url, bucket = os.getenv("DATABASE_URL"), os.getenv("S3_BUCKET")
    if require_persistent and not (database_url and bucket):
        raise RuntimeError("Set DATABASE_URL and S3_BUCKET: orchestrated runs need shared, durable storage")
    if bucket:
        from storage.s3 import S3ArtifactStore
        store = S3ArtifactStore(bucket, os.getenv("S3_PREFIX", ""), os.getenv("S3_ENDPOINT_URL"))
        if os.getenv("S3_CREATE_BUCKET", "").lower() == "true":
            store.ensure_bucket()
    else:
        store = LocalArtifactStore(Path(os.getenv("ARTIFACT_DIR", ".video_store")))
    settings = Settings.from_env()
    if not database_url:
        yield VideoService(settings, InMemoryJobStore(), store, InMemorySaver())
        return
    from storage.postgres import PostgresJobStore, postgres_checkpointer
    jobs = PostgresJobStore(database_url)
    jobs.setup()
    with postgres_checkpointer(database_url) as checkpointer:
        yield VideoService(settings, jobs, store, checkpointer)
