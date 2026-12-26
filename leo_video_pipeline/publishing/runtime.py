"""Composition root for the independent publishing application."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

from langgraph.checkpoint.memory import InMemorySaver

from leo_video_pipeline.runtime import STORAGE_BACKENDS, StorageBackend
from storage.base import ArtifactStore, LocalArtifactStore
from storage.publishing_memory import InMemoryPublishStore

from .credentials import EnvironmentCredentialStore
from .media import MediaProbe
from .ports import CredentialStore

if TYPE_CHECKING:
    from .manager import PublishingManager
    from .pipeline import AdapterFactory


def _publishing_storage_backend(override: StorageBackend | None = None) -> StorageBackend:
    configured = (
        override
        or os.getenv("PUBLISHING_STORAGE_BACKEND")
        or os.getenv("STORAGE_BACKEND")
        or ""
    )
    backend = str(configured).strip().lower()
    if not backend:
        backend = (
            "postgres"
            if os.getenv("PUBLISHING_DATABASE_URL") or os.getenv("DATABASE_URL")
            else "sqlite"
        )
    if backend not in STORAGE_BACKENDS:
        choices = ", ".join(sorted(STORAGE_BACKENDS))
        raise ValueError(
            f"Unknown publishing storage backend={backend!r}; choose one of: {choices}"
        )
    return cast(StorageBackend, backend)


def _sqlite_checkpoint_path(database_path: Path) -> Path:
    configured = os.getenv("PUBLISHING_CHECKPOINT_PATH")
    if configured:
        return Path(configured).expanduser().resolve()
    return database_path.with_name(
        f"{database_path.stem}.publishing.checkpoints.sqlite3"
    )


def _positive_int_env(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be at least 1")
    return value


def _nonnegative_float_env(name: str, default: float) -> float:
    value = float(os.getenv(name, str(default)))
    if value < 0:
        raise ValueError(f"{name} cannot be negative")
    return value


@contextmanager
def open_publisher(
    *,
    storage_backend: StorageBackend | None = None,
    sqlite_path: str | os.PathLike[str] | None = None,
    database_url: str | None = None,
    checkpoint_path: str | os.PathLike[str] | None = None,
    artifact_dir: str | os.PathLike[str] | None = None,
    materialization_root: str | os.PathLike[str] | None = None,
    artifact_store: ArtifactStore | None = None,
    credential_store: CredentialStore | None = None,
    credential_prefix: str | None = None,
    adapter_factory: AdapterFactory | None = None,
    media_probe: MediaProbe | None = None,
    max_provider_attempts: int | None = None,
    retry_backoff_seconds: float | None = None,
    retry_backoff_multiplier: float | None = None,
    retry_max_backoff_seconds: float | None = None,
) -> Generator[PublishingManager, None, None]:
    """Open an isolated publishing manager with scoped durable resources."""
    from .manager import PublishingManager
    from .pipeline import default_youtube_adapter_factory

    artifacts = artifact_store or LocalArtifactStore(
        Path(
            artifact_dir
            or os.getenv("PUBLISHING_ARTIFACT_DIR")
            or os.getenv("ARTIFACT_DIR")
            or ".video_store"
        )
    )
    credentials = credential_store or EnvironmentCredentialStore(
        prefix=(
            credential_prefix
            if credential_prefix is not None
            else os.getenv("PUBLISHING_CREDENTIAL_PREFIX", "PUBLISHING_")
        )
    )
    factory = adapter_factory or default_youtube_adapter_factory
    selected_root = (
        materialization_root
        or os.getenv("PUBLISHING_MATERIALIZATION_ROOT")
        or Path.cwd() / ".publishing-media"
    )
    backend = _publishing_storage_backend(storage_backend)
    retry_options = {
        "max_provider_attempts": (
            max_provider_attempts
            if max_provider_attempts is not None
            else _positive_int_env("PUBLISHING_MAX_PROVIDER_ATTEMPTS", 10)
        ),
        "retry_backoff_seconds": (
            retry_backoff_seconds
            if retry_backoff_seconds is not None
            else _nonnegative_float_env("PUBLISHING_RETRY_BACKOFF_SECONDS", 1.0)
        ),
        "retry_backoff_multiplier": (
            retry_backoff_multiplier
            if retry_backoff_multiplier is not None
            else _nonnegative_float_env(
                "PUBLISHING_RETRY_BACKOFF_MULTIPLIER",
                2.0,
            )
        ),
        "retry_max_backoff_seconds": (
            retry_max_backoff_seconds
            if retry_max_backoff_seconds is not None
            else _nonnegative_float_env(
                "PUBLISHING_RETRY_MAX_BACKOFF_SECONDS",
                300.0,
            )
        ),
    }

    if backend == "memory":
        yield PublishingManager(
            InMemoryPublishStore(),
            credentials,
            InMemorySaver(),
            artifacts,
            adapter_factory=factory,
            media_probe=media_probe,
            materialization_root=selected_root,
            **retry_options,
        )
        return

    if backend == "sqlite":
        from storage.publishing_sqlite import SqlitePublishStore
        from storage.sqlite import sqlite_checkpointer

        database_path = Path(
            sqlite_path
            or os.getenv("PUBLISHING_SQLITE_PATH")
            or os.getenv("SQLITE_PATH")
            or ".video_store/state.sqlite3"
        ).expanduser()
        store = SqlitePublishStore(database_path)
        store.setup()
        resolved_checkpoint = (
            Path(checkpoint_path).expanduser()
            if checkpoint_path is not None
            else _sqlite_checkpoint_path(store.path)
        )
        with sqlite_checkpointer(resolved_checkpoint) as checkpointer:
            yield PublishingManager(
                store,
                credentials,
                checkpointer,
                artifacts,
                adapter_factory=factory,
                media_probe=media_probe,
                materialization_root=selected_root,
                **retry_options,
            )
        return

    from storage.postgres import postgres_checkpointer
    from storage.publishing_postgres import PostgresPublishStore

    resolved_database_url = (
        database_url
        or os.getenv("PUBLISHING_DATABASE_URL")
        or os.getenv("DATABASE_URL")
    )
    if not resolved_database_url:
        raise RuntimeError(
            "Publishing STORAGE_BACKEND=postgres requires PUBLISHING_DATABASE_URL "
            "or DATABASE_URL"
        )
    store = PostgresPublishStore(resolved_database_url)
    store.setup()
    with postgres_checkpointer(resolved_database_url) as checkpointer:
        yield PublishingManager(
            store,
            credentials,
            checkpointer,
            artifacts,
            adapter_factory=factory,
            media_probe=media_probe,
            materialization_root=selected_root,
            **retry_options,
        )


__all__ = ["open_publisher"]
