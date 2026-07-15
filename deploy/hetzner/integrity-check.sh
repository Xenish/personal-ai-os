#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  integrity-check.sh --artifact-root <dir> --manifest <file>
  integrity-check.sh --backup-dir <dir>
EOF
}

artifact_root=""
manifest_path=""
backup_dir=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --artifact-root)
      artifact_root="$2"
      shift 2
      ;;
    --manifest)
      manifest_path="$2"
      shift 2
      ;;
    --backup-dir)
      backup_dir="$2"
      shift 2
      ;;
    *)
      usage
      exit 1
      ;;
  esac
done

if [ -n "${backup_dir}" ]; then
  sha256sum -c "${backup_dir}/checksums.sha256"
  artifact_root="${backup_dir}/artifacts"
  manifest_path="${backup_dir}/artifacts.manifest.tsv"
fi

[ -n "${artifact_root}" ] || { usage; exit 1; }
[ -n "${manifest_path}" ] || { usage; exit 1; }

while IFS=$'\t' read -r sha256 size_bytes relative_path; do
  [ -n "${relative_path}" ] || continue
  target_path="${artifact_root}/${relative_path}"
  [ -f "${target_path}" ] || { echo "missing artifact: ${relative_path}" >&2; exit 1; }
  [ "$(stat -c '%s' "${target_path}")" = "${size_bytes}" ] || {
    echo "size mismatch: ${relative_path}" >&2
    exit 1
  }
  [ "$(sha256sum "${target_path}" | awk '{print $1}')" = "${sha256}" ] || {
    echo "sha256 mismatch: ${relative_path}" >&2
    exit 1
  }
done < "${manifest_path}"
