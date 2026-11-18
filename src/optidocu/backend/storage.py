"""Local immutable files with content addressing and confined, symlink-free paths."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any


class StorageError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Blob:
    sha256: str
    relative_path: str
    size: int


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


class BlobStore:
    """Write-once local store. Existing bytes are verified before deduplication."""

    def __init__(self, root: str | Path):
        self.root = Path(root).absolute()
        self._check_components(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._check_components(self.root)
        if not self.root.is_dir():
            raise StorageError("unsafe_storage_path", "Storage root must be a directory.")

    @staticmethod
    def _check_components(path: Path) -> None:
        for component in (*reversed(path.parents), path):
            if component.is_symlink():
                raise StorageError("unsafe_storage_path", "Symbolic links are not allowed.")

    def _path(self, relative_path: str, *, make_parent: bool = False) -> Path:
        if not isinstance(relative_path, str) or not relative_path:
            raise StorageError("unsafe_storage_path", "A relative file path is required.")
        parts = relative_path.split("/")
        if (
            PurePosixPath(relative_path).is_absolute()
            or "\\" in relative_path
            or any(part in ("", ".", "..") for part in parts)
            or any(ord(char) < 32 for char in relative_path)
        ):
            raise StorageError("unsafe_storage_path", "The file path is not permitted.")
        target = self.root.joinpath(*parts)
        self._check_components(target)
        if make_parent:
            target.parent.mkdir(parents=True, exist_ok=True)
            self._check_components(target)
        return target

    def read(self, relative_path: str, expected_sha256: str | None = None) -> bytes:
        path = self._path(relative_path)
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as stream:
                data = stream.read()
        except FileNotFoundError as exc:
            raise StorageError("blob_not_found", "Stored file was not found.") from exc
        except OSError as exc:
            raise StorageError("storage_read_error", "Stored file could not be read.") from exc
        if expected_sha256 is not None and hashlib.sha256(data).hexdigest() != expected_sha256:
            raise StorageError("blob_integrity_error", "Stored file does not match its hash.")
        return data

    def _write_immutable(self, relative_path: str, data: bytes) -> Blob:
        target = self._path(relative_path, make_parent=True)
        digest = hashlib.sha256(data).hexdigest()
        blob = Blob(digest, relative_path, len(data))
        # Linking a fully written sibling file publishes the bytes atomically, with
        # exclusive creation semantics. It never replaces an existing artifact.
        descriptor, temporary_name = tempfile.mkstemp(prefix=".pending-", dir=target.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            self._check_components(target)
            try:
                os.link(temporary, target, follow_symlinks=False)
            except FileExistsError:
                self.read(relative_path, expected_sha256=digest)
            return blob
        except StorageError:
            raise
        except OSError as exc:
            raise StorageError("storage_write_error", "File could not be stored.") from exc
        finally:
            temporary.unlink(missing_ok=True)

    def put_bytes(self, data: bytes) -> Blob:
        if not isinstance(data, bytes):
            raise TypeError("put_bytes requires bytes")
        digest = hashlib.sha256(data).hexdigest()
        return self._write_immutable(f"blobs/{digest[:2]}/{digest}", data)

    def save_bytes(self, relative_path: str, data: bytes) -> Blob:
        """Preserve exact serialized bytes at a write-once artifact path."""
        if not isinstance(data, bytes):
            raise TypeError("save_bytes requires bytes")
        return self._write_immutable(relative_path, data)

    def save_json(self, relative_path: str, value: Any) -> Blob:
        """Save deterministic JSON at a write-once artifact path."""
        return self._write_immutable(relative_path, canonical_json(value))
