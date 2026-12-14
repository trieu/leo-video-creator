import pytest

from storage import LocalArtifactStore


def test_local_store_roundtrip_and_no_escape(tmp_path):
    store = LocalArtifactStore(tmp_path / "s")
    store.put_json("a/b.json", {"x": 1})
    assert store.get_json("a/b.json") == {"x": 1} and store.list("a/") == ["a/b.json"]
    with pytest.raises(ValueError, match="escapes"):
        store.put_bytes("../evil", b"")
