from __future__ import annotations

import hashlib
import json
import mimetypes
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from personal_ai_os.domain.skills.manifest import (
    SKILL_PACKAGE_FORMAT_VERSION,
    ResourceDescriptor,
    SkillManifest,
    canonicalize_skill_manifest,
    normalize_logical_path,
)
from personal_ai_os.domain.skills.types import (
    ObservedIndicatorType,
    ResourceKind,
    ValidationCategory,
    ValidationSeverity,
)

CANONICAL_MANIFEST_FILENAME = "manifest.json"
CANONICAL_INSTRUCTIONS_FILENAME = "SKILL.md"
OPTIONAL_PACKAGE_DIRECTORIES = frozenset(
    {"resources", "scripts", "templates", "references", "tests"}
)
SAFE_METADATA_FILENAMES = frozenset({".gitkeep"})
ROOT_ALLOWED_ENTRIES = OPTIONAL_PACKAGE_DIRECTORIES | {
    CANONICAL_MANIFEST_FILENAME,
    CANONICAL_INSTRUCTIONS_FILENAME,
}
ARCHIVE_SUFFIXES = (
    ".zip",
    ".tar",
    ".tar.gz",
    ".tgz",
    ".tar.bz2",
    ".tbz2",
    ".tar.xz",
    ".txz",
    ".7z",
    ".rar",
    ".gz",
    ".bz2",
    ".xz",
)
UNSUPPORTED_SUFFIXES = {
    ".dylib",
    ".so",
    ".dll",
    ".exe",
    ".bin",
    ".pyc",
    ".pyo",
    ".class",
    ".jar",
}
LOCKFILE_NAMES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "Pipfile.lock",
    "uv.lock",
}
ACTIVE_MARKUP_SUFFIXES = {".html", ".htm", ".svg"}
SCRIPT_SUFFIXES = {".py", ".sh", ".bash", ".zsh", ".ps1", ".js", ".ts"}


class ValidationFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: ValidationSeverity
    category: ValidationCategory
    code: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1)
    location: str | None = Field(default=None, max_length=1024)


class ObservedIndicator(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indicator_type: ObservedIndicatorType
    message: str = Field(min_length=1)
    location: str | None = Field(default=None, max_length=1024)


class UnsupportedContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logical_path: str = Field(min_length=1, max_length=1024)
    reason: str = Field(min_length=1)


class SkillPackageValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    errors: list[ValidationFinding] = Field(default_factory=list)
    warnings: list[ValidationFinding] = Field(default_factory=list)
    findings: list[ValidationFinding] = Field(default_factory=list)
    requested_permissions: dict[str, Any] = Field(default_factory=dict)
    observed_indicators: list[ObservedIndicator] = Field(default_factory=list)
    unsupported_content: list[UnsupportedContent] = Field(default_factory=list)
    review_required: bool = False

    @property
    def is_valid(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class SkillPackage:
    root_path: Path
    manifest: SkillManifest
    resources: tuple[ResourceDescriptor, ...]
    immutable_package_hash: str
    validation_report: SkillPackageValidationReport


def inspect_skill_package(
    root_path: Path | str,
    *,
    known_tool_ids: set[str] | None = None,
) -> SkillPackage | None:
    package_root = Path(root_path)
    findings: list[ValidationFinding] = []
    indicators: list[ObservedIndicator] = []
    unsupported: list[UnsupportedContent] = []

    if not package_root.exists():
        report = _build_report(
            findings
            + [
                ValidationFinding(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.STRUCTURE,
                    code="package_root_missing",
                    message="package root does not exist",
                    location=str(package_root),
                )
            ],
            indicators,
            unsupported,
            requested_permissions={},
        )
        return None if not report.is_valid else None
    if not package_root.is_dir():
        report = _build_report(
            findings
            + [
                ValidationFinding(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.STRUCTURE,
                    code="package_root_not_directory",
                    message="package root must be a directory",
                    location=str(package_root),
                )
            ],
            indicators,
            unsupported,
            requested_permissions={},
        )
        return None if not report.is_valid else None

    manifest_path = package_root / CANONICAL_MANIFEST_FILENAME
    candidate_manifests = sorted(
        path.relative_to(package_root).as_posix()
        for path in package_root.rglob("*")
        if path.is_file() and path.name.startswith("manifest.")
    )
    if candidate_manifests != [CANONICAL_MANIFEST_FILENAME]:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="manifest_layout_invalid",
                message="package root must contain exactly one canonical manifest.json",
                location=str(package_root),
            )
        )

    resources = _scan_package_resources(package_root, findings, indicators, unsupported)
    manifest = _load_manifest(manifest_path, findings)
    if manifest is None:
        report = _build_report(
            findings,
            indicators,
            unsupported,
            requested_permissions={},
        )
        return None if not report.is_valid else None

    _validate_declared_resources(manifest, resources, findings)
    _validate_known_tool_ids(manifest, known_tool_ids, findings, indicators)

    manifest = manifest.model_copy(
        update={
            "bundled_resources": [resource.model_copy() for resource in resources],
        }
    )
    immutable_package_hash = hash_skill_package(manifest)
    manifest = manifest.model_copy(update={"immutable_package_hash": immutable_package_hash})
    requested_permissions = manifest.permission_scopes.model_dump(mode="json")
    report = _build_report(
        findings,
        indicators,
        unsupported,
        requested_permissions=requested_permissions,
    )
    if not report.is_valid:
        return None
    return SkillPackage(
        root_path=package_root,
        manifest=manifest,
        resources=tuple(resources),
        immutable_package_hash=immutable_package_hash,
        validation_report=report,
    )


def validate_skill_package(
    root_path: Path | str,
    *,
    known_tool_ids: set[str] | None = None,
) -> SkillPackageValidationReport:
    package_root = Path(root_path)
    findings: list[ValidationFinding] = []
    indicators: list[ObservedIndicator] = []
    unsupported: list[UnsupportedContent] = []
    requested_permissions: dict[str, Any] = {}

    if not package_root.exists():
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="package_root_missing",
                message="package root does not exist",
                location=str(package_root),
            )
        )
        return _build_report(
            findings,
            indicators,
            unsupported,
            requested_permissions=requested_permissions,
        )
    if not package_root.is_dir():
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="package_root_not_directory",
                message="package root must be a directory",
                location=str(package_root),
            )
        )
        return _build_report(
            findings,
            indicators,
            unsupported,
            requested_permissions=requested_permissions,
        )

    manifest_path = package_root / CANONICAL_MANIFEST_FILENAME
    candidate_manifests = sorted(
        path.relative_to(package_root).as_posix()
        for path in package_root.rglob("*")
        if path.is_file() and path.name.startswith("manifest.")
    )
    if candidate_manifests != [CANONICAL_MANIFEST_FILENAME]:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="manifest_layout_invalid",
                message="package root must contain exactly one canonical manifest.json",
                location=str(package_root),
            )
        )

    resources = _scan_package_resources(package_root, findings, indicators, unsupported)
    manifest = _load_manifest(manifest_path, findings)
    if manifest is not None:
        _validate_declared_resources(manifest, resources, findings)
        _validate_known_tool_ids(manifest, known_tool_ids, findings, indicators)
        requested_permissions = manifest.permission_scopes.model_dump(mode="json")
    return _build_report(
        findings,
        indicators,
        unsupported,
        requested_permissions=requested_permissions,
    )


def hash_skill_package(manifest: SkillManifest) -> str:
    payload = {
        "format_version": SKILL_PACKAGE_FORMAT_VERSION,
        "manifest": json.loads(canonicalize_skill_manifest(manifest)),
        "resources": [
            resource.model_dump(mode="json")
            for resource in sorted(manifest.bundled_resources, key=lambda item: item.logical_path)
        ],
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _scan_package_resources(
    package_root: Path,
    findings: list[ValidationFinding],
    indicators: list[ObservedIndicator],
    unsupported: list[UnsupportedContent],
) -> list[ResourceDescriptor]:
    resources: list[ResourceDescriptor] = []
    for path in sorted(package_root.rglob("*")):
        relative = path.relative_to(package_root)
        logical_path = relative.as_posix()
        if logical_path == CANONICAL_MANIFEST_FILENAME:
            continue
        _validate_root_entry(relative, findings)
        stat_result = path.lstat()
        if path.is_symlink():
            findings.append(
                ValidationFinding(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.STRUCTURE,
                    code="symlink_not_allowed",
                    message="symlinks are not allowed in skill packages",
                    location=logical_path,
                )
            )
            continue
        if stat.S_ISSOCK(stat_result.st_mode) or stat.S_ISFIFO(stat_result.st_mode):
            findings.append(
                ValidationFinding(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.RESOURCE,
                    code="special_file_not_allowed",
                    message="sockets and fifos are not allowed in skill packages",
                    location=logical_path,
                )
            )
            continue
        if stat.S_ISCHR(stat_result.st_mode) or stat.S_ISBLK(stat_result.st_mode):
            findings.append(
                ValidationFinding(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.RESOURCE,
                    code="device_file_not_allowed",
                    message="device files are not allowed in skill packages",
                    location=logical_path,
                )
            )
            continue
        is_hidden = _validate_hidden_path(relative, findings)
        if path.is_dir():
            continue
        if is_hidden:
            continue
        if stat_result.st_nlink > 1:
            findings.append(
                ValidationFinding(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.RESOURCE,
                    code="hardlink_not_allowed",
                    message="hard links are not allowed in skill packages",
                    location=logical_path,
                )
            )
            continue
        descriptor = _build_resource_descriptor(path, relative, findings, indicators, unsupported)
        if descriptor is not None:
            resources.append(descriptor)
    return resources


def _load_manifest(
    manifest_path: Path,
    findings: list[ValidationFinding],
) -> SkillManifest | None:
    if not manifest_path.exists():
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="manifest_missing",
                message="manifest.json is required",
                location=str(manifest_path),
            )
        )
        return None
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.MANIFEST,
                code="manifest_invalid_json",
                message=f"manifest.json is not valid JSON: {exc.msg}",
                location=CANONICAL_MANIFEST_FILENAME,
            )
        )
        return None
    try:
        return SkillManifest.model_validate(payload)
    except Exception as exc:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.MANIFEST,
                code="manifest_validation_failed",
                message=str(exc),
                location=CANONICAL_MANIFEST_FILENAME,
            )
        )
        return None


def _validate_declared_resources(
    manifest: SkillManifest,
    resources: list[ResourceDescriptor],
    findings: list[ValidationFinding],
) -> None:
    resource_map = {resource.logical_path: resource for resource in resources}
    if manifest.instructions_path not in resource_map:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="instructions_missing",
                message="SKILL.md must exist at the canonical root path",
                location=manifest.instructions_path,
            )
        )


def _validate_known_tool_ids(
    manifest: SkillManifest,
    known_tool_ids: set[str] | None,
    findings: list[ValidationFinding],
    indicators: list[ObservedIndicator],
) -> None:
    if not manifest.allowed_tools:
        return
    if known_tool_ids is None:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.WARNING,
                category=ValidationCategory.COMPATIBILITY,
                code="tool_registry_context_missing",
                message="tool reference validation requires known_tool_ids context",
                location=CANONICAL_MANIFEST_FILENAME,
            )
        )
        for tool_id in manifest.allowed_tools:
            indicators.append(
                ObservedIndicator(
                    indicator_type=ObservedIndicatorType.UNKNOWN_TOOL_REFERENCE,
                    message=f"tool reference requires registry validation: {tool_id}",
                    location=CANONICAL_MANIFEST_FILENAME,
                )
            )
        return
    unknown = sorted(tool_id for tool_id in manifest.allowed_tools if tool_id not in known_tool_ids)
    for tool_id in unknown:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.COMPATIBILITY,
                code="unknown_tool_reference",
                message=f"unknown tool reference: {tool_id}",
                location=CANONICAL_MANIFEST_FILENAME,
            )
        )
        indicators.append(
            ObservedIndicator(
                indicator_type=ObservedIndicatorType.UNKNOWN_TOOL_REFERENCE,
                message=f"unknown tool reference declared: {tool_id}",
                location=CANONICAL_MANIFEST_FILENAME,
            )
        )


def _build_resource_descriptor(
    path: Path,
    relative: Path,
    findings: list[ValidationFinding],
    indicators: list[ObservedIndicator],
    unsupported: list[UnsupportedContent],
) -> ResourceDescriptor | None:
    logical_path = normalize_logical_path(relative.as_posix())
    content = path.read_bytes()
    lower_path = logical_path.lower()
    if any(lower_path.endswith(suffix) for suffix in ARCHIVE_SUFFIXES):
        unsupported.append(
            UnsupportedContent(
                logical_path=logical_path,
                reason="nested archives are unsupported in V1",
            )
        )
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.RESOURCE,
                code="archive_not_allowed",
                message="nested archives are unsupported in V1",
                location=logical_path,
            )
        )
        indicators.append(
            ObservedIndicator(
                indicator_type=ObservedIndicatorType.ARCHIVE,
                message="archive content detected",
                location=logical_path,
            )
        )
        return None
    suffix = path.suffix.lower()
    if suffix in UNSUPPORTED_SUFFIXES or _has_unsupported_binary_signature(content):
        unsupported.append(
            UnsupportedContent(
                logical_path=logical_path,
                reason="unsupported executable or compiled content",
            )
        )
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.RESOURCE,
                code="unsupported_executable_content",
                message="native binaries, shared libraries, and compiled bytecode are unsupported",
                location=logical_path,
            )
        )
        return None
    if path.name in LOCKFILE_NAMES and _contains_embedded_credentials(content):
        unsupported.append(
            UnsupportedContent(
                logical_path=logical_path,
                reason="lockfile appears to contain embedded credentials",
            )
        )
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.SECURITY,
                code="lockfile_credentials_detected",
                message="package-manager lockfiles containing embedded credentials are unsupported",
                location=logical_path,
            )
        )
        return None
    content_type, _ = mimetypes.guess_type(path.name)
    resolved_content_type = content_type or "application/octet-stream"
    executable_indicator = bool(path.stat().st_mode & stat.S_IXUSR)
    if executable_indicator:
        indicators.append(
            ObservedIndicator(
                indicator_type=ObservedIndicatorType.EXECUTABLE_BIT,
                message="resource has executable bit set",
                location=logical_path,
            )
        )
    if content.startswith(b"#!"):
        executable_indicator = True
        indicators.append(
            ObservedIndicator(
                indicator_type=ObservedIndicatorType.SHEBANG,
                message="resource declares a shebang but remains inert package data",
                location=logical_path,
            )
        )
    if suffix in ACTIVE_MARKUP_SUFFIXES and b"<script" in content.lower():
        indicators.append(
            ObservedIndicator(
                indicator_type=ObservedIndicatorType.ACTIVE_MARKUP,
                message="active markup detected; review required",
                location=logical_path,
            )
        )
    resource_kind = _classify_resource_kind(relative)
    if resolved_content_type == "application/octet-stream" and suffix not in SCRIPT_SUFFIXES:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.WARNING,
                category=ValidationCategory.REVIEW,
                code="unknown_binary_like_content_type",
                message="resource content type is unknown and requires review",
                location=logical_path,
            )
        )
    return ResourceDescriptor(
        logical_path=logical_path,
        content_type=resolved_content_type,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        resource_kind=resource_kind,
        executable_indicator=executable_indicator,
        required=logical_path == CANONICAL_INSTRUCTIONS_FILENAME,
        description=None,
    )


def _classify_resource_kind(relative: Path) -> ResourceKind:
    logical_path = relative.as_posix()
    if logical_path == CANONICAL_INSTRUCTIONS_FILENAME:
        return ResourceKind.INSTRUCTION
    top_level = relative.parts[0]
    if top_level == "references":
        return ResourceKind.REFERENCE
    if top_level == "templates":
        return ResourceKind.TEMPLATE
    if top_level == "scripts":
        return ResourceKind.SCRIPT
    if top_level == "tests":
        return ResourceKind.TEST_FIXTURE
    if top_level == "resources":
        if relative.suffix.lower() in {".json", ".schema"}:
            return ResourceKind.SCHEMA
        return ResourceKind.EXAMPLE
    return ResourceKind.REFERENCE


def _validate_root_entry(relative: Path, findings: list[ValidationFinding]) -> None:
    root_name = relative.parts[0]
    if root_name not in ROOT_ALLOWED_ENTRIES and root_name not in SAFE_METADATA_FILENAMES:
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="unexpected_root_entry",
                message="package contains a non-canonical root entry",
                location=relative.as_posix(),
            )
        )


def _validate_hidden_path(relative: Path, findings: list[ValidationFinding]) -> bool:
    parts = relative.parts
    if parts and parts[-1] in SAFE_METADATA_FILENAMES:
        return False
    if any(part.startswith(".") for part in parts):
        findings.append(
            ValidationFinding(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.STRUCTURE,
                code="hidden_path_not_allowed",
                message="hidden files are not allowed except documented safe metadata files",
                location=relative.as_posix(),
            )
        )
        return True
    return False


def _has_unsupported_binary_signature(content: bytes) -> bool:
    return any(
        (
            content.startswith(b"\x7fELF"),
            content.startswith(b"MZ"),
            content.startswith(b"\xfe\xed\xfa\xce"),
            content.startswith(b"\xce\xfa\xed\xfe"),
            content.startswith(b"\xfe\xed\xfa\xcf"),
            content.startswith(b"\xcf\xfa\xed\xfe"),
        )
    )


def _contains_embedded_credentials(content: bytes) -> bool:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return False
    lowered = text.lower()
    return "://" in lowered and "@" in lowered or "_auth" in lowered or "token" in lowered


def _build_report(
    findings: list[ValidationFinding],
    indicators: list[ObservedIndicator],
    unsupported: list[UnsupportedContent],
    *,
    requested_permissions: dict[str, Any],
) -> SkillPackageValidationReport:
    errors = [finding for finding in findings if finding.severity is ValidationSeverity.ERROR]
    warnings = [finding for finding in findings if finding.severity is ValidationSeverity.WARNING]
    review_required = bool(warnings or indicators or unsupported)
    return SkillPackageValidationReport(
        errors=errors,
        warnings=warnings,
        findings=findings,
        requested_permissions=requested_permissions,
        observed_indicators=indicators,
        unsupported_content=unsupported,
        review_required=review_required,
    )
