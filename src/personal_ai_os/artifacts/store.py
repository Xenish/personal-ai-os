from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol


@dataclass(frozen=True)
class StoredArtifactSummary:
    storage_key: str
    size_bytes: int
    sha256: str


class ArtifactStore(Protocol):
    def write_stream(
        self,
        *,
        storage_key: str,
        stream: BinaryIO,
        max_size_bytes: int,
    ) -> StoredArtifactSummary: ...

    def open_stream(self, storage_key: str) -> BinaryIO: ...

    def delete(self, storage_key: str) -> None: ...

    @property
    def root_path(self) -> Path: ...


class LocalFilesystemArtifactStore:
    _DIRECTORY_MODE = 0o2770
    _FILE_MODE = 0o660

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).expanduser()

    @property
    def root_path(self) -> Path:
        return self._root

    def write_stream(
        self,
        *,
        storage_key: str,
        stream: BinaryIO,
        max_size_bytes: int,
    ) -> StoredArtifactSummary:
        self._ensure_directory(self._root)
        temp_file = tempfile.NamedTemporaryFile(
            mode="wb",
            delete=False,
            dir=self._root,
            prefix="artifact-upload-",
        )
        temp_path = Path(temp_file.name)
        os.chmod(temp_path, self._FILE_MODE)
        digest = hashlib.sha256()
        total_size = 0
        try:
            with temp_file:
                while True:
                    chunk = stream.read(64 * 1024)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > max_size_bytes:
                        raise ValueError("artifact exceeds configured size limit")
                    digest.update(chunk)
                    temp_file.write(chunk)

            destination = self._destination_path(storage_key)
            self._ensure_directory(destination.parent)
            os.replace(temp_path, destination)
            os.chmod(destination, self._FILE_MODE)
            return StoredArtifactSummary(
                storage_key=storage_key,
                size_bytes=total_size,
                sha256=digest.hexdigest(),
            )
        except Exception:
            if temp_path.exists():
                temp_path.unlink()
            raise

    def open_stream(self, storage_key: str) -> BinaryIO:
        return self._destination_path(storage_key).open("rb")

    def delete(self, storage_key: str) -> None:
        path = self._destination_path(storage_key)
        if path.exists():
            path.unlink()

    def _destination_path(self, storage_key: str) -> Path:
        prefix = storage_key[:2] if len(storage_key) >= 2 else "00"
        return self._root / prefix / storage_key

    def _ensure_directory(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, self._DIRECTORY_MODE)
