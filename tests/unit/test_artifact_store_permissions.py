from __future__ import annotations

from io import BytesIO
from pathlib import Path

from personal_ai_os.artifacts.store import LocalFilesystemArtifactStore


def test_artifact_store_enforces_group_accessible_private_permissions(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    store = LocalFilesystemArtifactStore(root)

    summary = store.write_stream(
        storage_key="abcdef1234567890",
        stream=BytesIO(b"artifact-body"),
        max_size_bytes=1024,
    )

    destination = root / "ab" / summary.storage_key

    assert destination.read_bytes() == b"artifact-body"
    assert (root.stat().st_mode & 0o7777) == 0o2770
    assert (destination.parent.stat().st_mode & 0o7777) == 0o2770
    assert (destination.stat().st_mode & 0o777) == 0o660
