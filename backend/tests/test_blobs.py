import hashlib
from pathlib import Path

import pytest

from app.storage.blobs import BlobTooLarge, LocalBlobStore, key_for


@pytest.fixture
def store(tmp_path: Path) -> LocalBlobStore:
    return LocalBlobStore(tmp_path)


def test_put_stores_bytes_under_hash_path(store: LocalBlobStore, tmp_path: Path) -> None:
    data = b"%PDF-1.7 example"
    sha = hashlib.sha256(data).hexdigest()

    blob = store.put_bytes(data, max_bytes=1000)

    assert blob.sha256 == sha
    assert blob.size == len(data)
    assert blob.key == f"sha256/{sha[:2]}/{sha[2:4]}/{sha}"
    assert (tmp_path / "sha256" / sha[:2] / sha[2:4] / sha).read_bytes() == data
    with store.open(blob.key) as f:
        assert f.read() == data


def test_streamed_chunks_are_hashed_as_a_whole(store: LocalBlobStore) -> None:
    blob = store.put(iter([b"ab", b"", b"cd"]), max_bytes=10)

    assert blob.sha256 == hashlib.sha256(b"abcd").hexdigest()
    assert blob.size == 4


def test_identical_bytes_are_stored_once(store: LocalBlobStore, tmp_path: Path) -> None:
    first = store.put_bytes(b"same", max_bytes=10)
    second = store.put_bytes(b"same", max_bytes=10)

    assert first == second
    assert len(list((tmp_path / "sha256").rglob("*.*"))) == 0  # no stray suffixed copies
    assert len([p for p in (tmp_path / "sha256").rglob("*") if p.is_file()]) == 1


def test_size_limit_aborts_and_leaves_nothing_behind(store: LocalBlobStore, tmp_path: Path) -> None:
    with pytest.raises(BlobTooLarge):
        store.put(iter([b"12345", b"67890", b"x"]), max_bytes=10)

    assert not (tmp_path / "sha256").exists()
    assert list((tmp_path / "tmp").iterdir()) == []


def test_exactly_max_bytes_is_allowed(store: LocalBlobStore) -> None:
    assert store.put_bytes(b"x" * 10, max_bytes=10).size == 10


def test_failure_inside_the_stream_removes_the_temp_file(
    store: LocalBlobStore, tmp_path: Path
) -> None:
    def broken():  # noqa: ANN202
        yield b"partial"
        raise ConnectionError("network dropped")

    with pytest.raises(ConnectionError):
        store.put(broken(), max_bytes=100)

    assert list((tmp_path / "tmp").iterdir()) == []


@pytest.mark.parametrize(
    "key",
    [
        "../etc/passwd",
        "sha256/aa/bb/../../x",
        "sha256/aa/bb/" + "c" * 64,  # prefix does not match the hash
        "sha256/AA/BB/" + "A" * 64,
        "md5/aa/bb/" + "a" * 64,
        "",
    ],
)
def test_malformed_keys_are_rejected(store: LocalBlobStore, key: str) -> None:
    assert store.exists(key) is False
    with pytest.raises(ValueError):
        store.open(key)


def test_exists_reports_missing_files(store: LocalBlobStore) -> None:
    assert store.exists(key_for("a" * 64)) is False
