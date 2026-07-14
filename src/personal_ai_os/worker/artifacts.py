from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from personal_ai_os.worker.errors import JobExecutionError


@dataclass(frozen=True)
class ExpectedOutput:
    path: str
    required: bool = False


@dataclass(frozen=True)
class CollectedOutputArtifact:
    logical_path: str
    file_path: Path


def collect_output_artifacts(
    *,
    output_root: Path,
    expected_outputs: Iterable[ExpectedOutput],
) -> list[CollectedOutputArtifact]:
    root = output_root.resolve()
    collected: list[CollectedOutputArtifact] = []
    for expected in expected_outputs:
        logical_path = _normalize_relative_path(expected.path)
        original = root / logical_path
        if not original.exists():
            if expected.required:
                raise JobExecutionError(
                    error_code="MISSING_OUTPUT_ARTIFACT",
                    error_message=f"required output artifact missing: {logical_path}",
                    retryable=False,
                )
            continue
        if original.is_symlink():
            raise JobExecutionError(
                error_code="SYMLINK_OUTPUT_ARTIFACT",
                error_message=f"symlink output artifacts are not allowed: {logical_path}",
                retryable=False,
            )
        candidate = original.resolve()
        if root not in {candidate, *candidate.parents}:
            raise JobExecutionError(
                error_code="INVALID_OUTPUT_ARTIFACT_PATH",
                error_message="output artifact path escapes output workspace",
                retryable=False,
            )
        if not original.is_file():
            raise JobExecutionError(
                error_code="INVALID_OUTPUT_ARTIFACT",
                error_message=f"output artifact must be a regular file: {logical_path}",
                retryable=False,
            )
        collected.append(CollectedOutputArtifact(logical_path=logical_path, file_path=original))
    return collected


def _normalize_relative_path(path: str) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        raise JobExecutionError(
            error_code="INVALID_OUTPUT_ARTIFACT_PATH",
            error_message="absolute output artifact paths are not allowed",
            retryable=False,
        )
    if any(part in {"", ".."} for part in candidate.parts):
        raise JobExecutionError(
            error_code="INVALID_OUTPUT_ARTIFACT_PATH",
            error_message="path traversal is not allowed for output artifacts",
            retryable=False,
        )
    normalized = candidate.as_posix()
    if normalized in {"", "."}:
        raise JobExecutionError(
            error_code="INVALID_OUTPUT_ARTIFACT_PATH",
            error_message="output artifact path must reference a file",
            retryable=False,
        )
    return normalized
