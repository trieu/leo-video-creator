import sqlite3
import threading
import time

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from leo_video_pipeline.runtime import open_service
from storage import LocalArtifactStore
from storage.sqlite import SqliteJobStore, sqlite_checkpointer


def test_local_store_roundtrip_and_no_escape(tmp_path):
    store = LocalArtifactStore(tmp_path / "s")
    store.put_json("a/b.json", {"x": 1})
    assert store.get_json("a/b.json") == {"x": 1} and store.list("a/") == ["a/b.json"]
    with pytest.raises(ValueError, match="escapes"):
        store.put_bytes("../evil", b"")


def test_sqlite_store_persists_jobs_and_rejects_parallel_execution(tmp_path):
    path = tmp_path / "state.sqlite3"
    store = SqliteJobStore(path)
    store.setup()
    record, created = store.create("job", {"inputs": [1]})
    assert created and record.spec == {"inputs": [1]}
    assert not store.create("job", {"inputs": [2]})[1]

    reopened = SqliteJobStore(path)
    with reopened.lock("job") as acquired:
        assert acquired
        reopened.update("job", status="running", attempts=1)
        with store.lock("job") as competing:
            assert not competing
        with store.lock("another-job") as independent:
            assert independent
    assert SqliteJobStore(path).get("job").status == "running"


def test_sqlite_checkpointer_is_durable(tmp_path):
    path = tmp_path / "checkpoints.sqlite3"
    config = {"configurable": {"thread_id": "job"}}
    with sqlite_checkpointer(path) as saver:
        assert isinstance(saver, SqliteSaver)
        assert saver.get_tuple(config) is None
    assert path.is_file()


def test_sqlite_waits_for_another_job_write(tmp_path):
    store = SqliteJobStore(tmp_path / "state.sqlite3")
    store.setup()
    store.create("job", {})
    blocker = sqlite3.connect(store.path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    finished = threading.Event()
    errors = []

    def update():
        try:
            store.update("job", status="running")
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()

    thread = threading.Thread(target=update)
    thread.start()
    time.sleep(0.05)
    assert not finished.is_set()
    blocker.commit()
    blocker.close()
    thread.join(timeout=1)
    assert finished.is_set() and not errors
    assert store.get("job").status == "running"


def test_runtime_selects_sqlite_backend(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "state.sqlite3"))
    monkeypatch.setenv("ARTIFACT_DIR", str(tmp_path / "artifacts"))
    with open_service() as service:
        assert isinstance(service.jobs, SqliteJobStore)
        assert isinstance(service.checkpointer, SqliteSaver)


def test_runtime_defaults_to_sqlite_without_postgres(monkeypatch, tmp_path):
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "state.sqlite3"))
    monkeypatch.setenv("ARTIFACT_DIR", str(tmp_path / "artifacts"))

    with open_service() as service:
        assert isinstance(service.jobs, SqliteJobStore)
        assert isinstance(service.checkpointer, SqliteSaver)


def test_runtime_validates_backend_configuration(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "unknown")
    with pytest.raises(ValueError, match="Unknown STORAGE_BACKEND"):
        with open_service():
            pass

    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="requires DATABASE_URL"):
        with open_service():
            pass


def test_runtime_accepts_explicit_backend_configuration(tmp_path):
    from leo_video_pipeline.runtime import open_service

    with open_service(
        storage_backend="sqlite",
        sqlite_path=str(tmp_path / "explicit.sqlite3"),
        artifact_dir=str(tmp_path / "explicit-artifacts"),
    ) as service:
        assert isinstance(service.jobs, SqliteJobStore)
