"""Content-addressed storage for original bytes (ADR-0005).

Layout: <root>/sha256/<2 hex>/<2 hex>/<64 hex>. The relative part is the `storage_key`.
Paths are derived only from the hash, never from user input.
"""

import hashlib
import logging
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

from app.core.errors import ApiError

logger = logging.getLogger("korpus.storage")

_KEY = re.compile(r"^sha256/([0-9a-f]{2})/([0-9a-f]{2})/([0-9a-f]{64})$")
_CHUNK = 64 * 1024


class BlobTooLarge(ApiError):
    status_code = 413
    code = "too_large"
    message = "The content exceeds the size limit."


@dataclass(frozen=True)
class StoredBlob:
    key: str
    sha256: str
    size: int


class BlobStore(Protocol):
    def put(self, chunks: Iterable[bytes], max_bytes: int) -> StoredBlob: ...
    def put_bytes(self, data: bytes, max_bytes: int) -> StoredBlob: ...
    def open(self, key: str) -> BinaryIO: ...
    def exists(self, key: str) -> bool: ...


def key_for(sha256: str) -> str:
    return f"sha256/{sha256[:2]}/{sha256[2:4]}/{sha256}"


class LocalBlobStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        match = _KEY.match(key)
        if not match or match.group(3)[:4] != match.group(1) + match.group(2):
            raise ValueError("invalid storage key")
        return self.root.joinpath(*key.split("/"))

    def put(self, chunks: Iterable[bytes], max_bytes: int) -> StoredBlob:
        """Stream `chunks` to disk while hashing. Raises BlobTooLarge past `max_bytes`."""
        staging = self.root / "tmp"
        staging.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        size = 0
        fd, tmp_name = tempfile.mkstemp(dir=staging, prefix="upload-")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                for chunk in chunks:
                    size += len(chunk)
                    if size > max_bytes:
                        raise BlobTooLarge(details={"max_bytes": max_bytes})
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            sha = digest.hexdigest()
            key = key_for(sha)
            final = self._path(key)
            if final.exists():
                tmp.unlink()  # identical bytes are already stored
                logger.info("blob deduplicated", extra={"sha256": sha, "bytes": size})
            else:
                final.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, final)
                logger.info("blob stored", extra={"sha256": sha, "bytes": size})
            return StoredBlob(key=key, sha256=sha, size=size)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def put_bytes(self, data: bytes, max_bytes: int) -> StoredBlob:
        return self.put((data[i : i + _CHUNK] for i in range(0, len(data), _CHUNK)), max_bytes)

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def exists(self, key: str) -> bool:
        try:
            return self._path(key).is_file()
        except ValueError:
            return False
