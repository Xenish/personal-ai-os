from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HETZNER_DIR = REPO_ROOT / "deploy" / "hetzner"


def _write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(0o755)


def _build_fake_bin(tmp_path: Path) -> Path:
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()

    _write_executable(
        fake_bin / "docker",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail

            log_file="${FAKE_LOG_FILE:?}"
            if [ "$1" = "build" ]; then
              tag=""
              while [ "$#" -gt 0 ]; do
                if [ "$1" = "-t" ]; then
                  tag="$2"
                  shift 2
                  continue
                fi
                shift
              done
              printf 'docker-build:%s\\n' "${tag}" >> "${log_file}"
              exit 0
            fi
            if [ "$1" = "buildx" ]; then
              shift
              if [ "$1" != "build" ]; then
                echo "unsupported docker buildx invocation" >&2
                exit 96
              fi
              shift
              tag=""
              while [ "$#" -gt 0 ]; do
                if [ "$1" = "--tag" ]; then
                  tag="$2"
                  shift 2
                  continue
                fi
                shift
              done
              printf 'docker-buildx-build:%s\\n' "${tag}" >> "${log_file}"
              exit 0
            fi
            if [ "$1" = "image" ] && [ "${2:-}" = "inspect" ]; then
              printf 'docker-image-inspect:%s\\n' "${4:-}" >> "${log_file}"
              printf 'sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\\n'
              exit 0
            fi

            if [ "$1" != "compose" ]; then
              echo "unsupported docker invocation" >&2
              exit 99
            fi
            shift

            while [ "$#" -gt 0 ]; do
              case "$1" in
                --env-file|--file|--project-name|--profile)
                  shift 2
                  ;;
                *)
                  break
                  ;;
              esac
            done

            subcommand="$1"
            shift

            case "${subcommand}" in
              up)
                if [ "$1" = "-d" ]; then
                  shift
                fi
                printf 'compose-up:%s\\n' "$*" >> "${log_file}"
                exit 0
                ;;
              run)
                while [ "$#" -gt 0 ]; do
                  case "$1" in
                    --rm)
                      shift
                      ;;
                    *)
                      break
                      ;;
                  esac
                done
                printf 'compose-run:%s\\n' "$*" >> "${log_file}"
                exit 0
                ;;
              exec)
                if [ "$1" = "-T" ]; then
                  shift
                fi
                service="$1"
                shift
                if [ "${service}" != "postgres" ] || [ "$1" != "sh" ] || [ "$2" != "-c" ]; then
                  echo "unsupported compose exec" >&2
                  exit 98
                fi
                shift 2
                printf 'compose-exec:%s\\n' "$1" >> "${log_file}"
                /bin/sh -c "$1"
                ;;
              *)
                echo "unsupported compose subcommand: ${subcommand}" >&2
                exit 97
                ;;
            esac
            """
        ),
    )
    _write_executable(
        fake_bin / "flock",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            exit 0
            """
        ),
    )
    _write_executable(
        fake_bin / "pg_dump",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            printf 'pg_dump\\n' >> "${FAKE_LOG_FILE:?}"
            if [ "${FAKE_PGDUMP_MODE:-ok}" = "fail" ]; then
              echo "pg_dump failure" >&2
              exit 12
            fi
            printf 'fake-custom-dump'
            """
        ),
    )
    _write_executable(
        fake_bin / "pg_restore",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            printf 'pg_restore:%s\\n' "$*" >> "${FAKE_LOG_FILE:?}"
            if [ "${FAKE_PGRESTORE_MODE:-ok}" = "fail" ]; then
              echo "pg_restore failure" >&2
              exit 13
            fi
            exit 0
            """
        ),
    )
    _write_executable(
        fake_bin / "psql",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            query="${*: -1}"
            printf 'psql:%s\\n' "${query}" >> "${FAKE_LOG_FILE:?}"
            case "${FAKE_PSQL_MODE:-ok}" in
              fail)
                echo "psql failure" >&2
                exit 14
                ;;
              not-ready)
                if [[ "${query}" == *"to_regclass('public.alembic_version') IS NOT NULL"* ]] || \
                   [[ "${query}" == *"SELECT version_num FROM alembic_version LIMIT 1"* ]]; then
                  :
                else
                  echo "psql not ready" >&2
                  exit 14
                fi
                ;;
              *)
                ;;
            esac
            if [[ "${query}" == *"to_regclass('public.alembic_version') IS NOT NULL"* ]]; then
              if [ "${FAKE_ALEMBIC_STATE:-initialized}" = "initialized" ]; then
                printf 't\\n'
              else
                printf 'f\\n'
              fi
              exit 0
            fi
            if [[ "${query}" == *"SELECT version_num FROM alembic_version LIMIT 1"* ]]; then
              printf '%s\\n' "${FAKE_ALEMBIC_REVISION:-0007_operator_control_api_v1}"
              exit 0
            fi
            echo "unexpected query: ${query}" >&2
            exit 15
            """
        ),
    )
    _write_executable(
        fake_bin / "pg_isready",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            printf 'pg_isready\\n' >> "${FAKE_LOG_FILE:?}"
            if [ "${FAKE_PG_ISREADY_MODE:-ready}" = "flaky" ]; then
              state_file="${FAKE_PG_ISREADY_STATE_FILE:?}"
              count=0
              if [ -f "${state_file}" ]; then
                count="$(cat "${state_file}")"
              fi
              count="$((count + 1))"
              printf '%s' "${count}" > "${state_file}"
              if [ "${count}" -lt 3 ]; then
                exit 1
              fi
            fi
            exit 0
            """
        ),
    )
    _write_executable(
        fake_bin / "sha256sum",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            /usr/bin/shasum -a 256 "$@"
            """
        ),
    )
    _write_executable(
        fake_bin / "stat",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            if [ "$1" != "-c" ] || [ "$2" != "%s" ]; then
              echo "unsupported stat invocation" >&2
              exit 16
            fi
            /bin/ls -ln "$3" | /usr/bin/awk '{print $5}'
            """
        ),
    )
    _write_executable(
        fake_bin / "tar",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            printf 'tar:%s\\n' "$*" >> "${FAKE_LOG_FILE:?}"
            if [ "${FAKE_TAR_MODE:-ok}" = "fail" ]; then
              echo "tar failure" >&2
              exit 19
            fi
            exec /usr/bin/tar "$@"
            """
        ),
    )
    _write_executable(
        fake_bin / "date",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            if [ "$#" -ge 2 ] && [ "$1" = "-u" ] && [ "$2" = "+%Y%m%dT%H%M%SZ" ]; then
              printf '20260715T120000Z\\n'
              exit 0
            fi
            /bin/date "$@"
            """
        ),
    )
    _write_executable(
        fake_bin / "python3",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            if [ "${1:-}" = "-" ]; then
              cat >/dev/null
              printf '200\\n'
              exit 0
            fi
            exec /usr/bin/python3 "$@"
            """
        ),
    )
    _write_executable(
        fake_bin / "git",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            if [ "$1" = "-C" ]; then
              shift 2
            fi
            if [ "$1" = "rev-parse" ]; then
              printf '%s\\n' "${FAKE_GIT_SHA:-deadbeefdeadbeefdeadbeefdeadbeefdeadbeef}"
              exit 0
            fi
            if [ "$1" = "archive" ]; then
              exit 0
            fi
            echo "unsupported git invocation" >&2
            exit 17
            """
        ),
    )
    _write_executable(
        fake_bin / "find",
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            import sys
            from pathlib import Path

            args = sys.argv[1:]
            root = Path(args[0])
            if "-print0" in args:
                files = sorted(path for path in root.rglob("*") if path.is_file())
                sys.stdout.buffer.write(b"".join(f"{path}\\0".encode() for path in files))
                raise SystemExit(0)
            if "-printf" in args:
                files = sorted(path for path in root.rglob("*") if path.is_file())
                for path in files:
                    print(path.stat().st_size)
                raise SystemExit(0)
            if "-exec" in args and "-mtime" in args:
                raise SystemExit(0)
            if "-type" in args and "f" in args:
                files = sorted(path for path in root.rglob("*") if path.is_file())
                for path in files:
                    print(path)
                raise SystemExit(0)
            print("unsupported find invocation", file=sys.stderr)
            raise SystemExit(18)
            """
        ),
    )
    return fake_bin


def _build_env_file(tmp_path: Path) -> Path:
    root = tmp_path / "server-root"
    root.mkdir()
    backups = tmp_path / "backups"
    backups.mkdir()
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "example.txt").write_text("artifact", encoding="utf-8")
    restores = tmp_path / "restore-rehearsals"
    restores.mkdir()
    repository = tmp_path / "repository"
    repository.mkdir()
    releases = tmp_path / "releases"
    releases.mkdir()
    current_link = tmp_path / "current"
    env_file = tmp_path / "staging.env"
    env_file.write_text(
        textwrap.dedent(
            f"""\
            PERSONAL_AI_ROOT={root}
            PERSONAL_AI_REPOSITORY_DIR={repository}
            PERSONAL_AI_RELEASES_DIR={releases}
            PERSONAL_AI_CURRENT_LINK={current_link}
            HOST_ARTIFACTS_DIR={artifacts}
            HOST_BACKUPS_DIR={backups}
            HOST_RESTORE_REHEARSALS_DIR={restores}
            PERSONAL_AI_PROJECT_NAME=personal-ai-staging
            DOCKER_IMAGE_NAMESPACE=personal-ai-os
            DEPLOY_LOCK_FILE={tmp_path / "deploy.lock"}
            BACKUP_LOCK_FILE={tmp_path / "backup.lock"}
            MIN_ARTIFACT_FREE_SPACE_BYTES=1
            MIN_BACKUP_FREE_SPACE_BYTES=1
            CORE_API_LOOPBACK_HOST=127.0.0.1
            CORE_API_LOOPBACK_PORT=8000
            POSTGRES_DB=personal_ai_os
            POSTGRES_USER=personal_ai_os
            POSTGRES_PASSWORD=super-secret-password
            """
        ),
        encoding="utf-8",
    )
    return env_file


def _run_script(
    script_path: Path,
    *,
    env_file: Path,
    fake_bin: Path,
    tmp_path: Path,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["PERSONAL_AI_ENV_FILE"] = str(env_file)
    env["FAKE_LOG_FILE"] = str(tmp_path / "operations.log")
    env["FAKE_GIT_SHA"] = "1111111111111111111111111111111111111111"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [str(script_path)],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
    )


def test_backup_records_uninitialized_for_fresh_database(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)

    result = _run_script(
        HETZNER_DIR / "backup.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={"FAKE_ALEMBIC_STATE": "uninitialized"},
    )

    assert result.returncode == 0, result.stderr
    backup_dir = tmp_path / "backups" / "20260715T120000Z"
    assert (backup_dir / "alembic_revision.txt").read_text(encoding="utf-8") == "uninitialized\n"
    checksums = (backup_dir / "checksums.sha256").read_text(encoding="utf-8")
    assert "alembic_revision.txt" in checksums
    assert not list((tmp_path / "backups").glob(".tmp-*"))


def test_backup_records_exact_revision_for_initialized_database(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)

    result = _run_script(
        HETZNER_DIR / "backup.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={
            "FAKE_ALEMBIC_STATE": "initialized",
            "FAKE_ALEMBIC_REVISION": "0007_operator_control_api_v1",
        },
    )

    assert result.returncode == 0, result.stderr
    backup_dir = tmp_path / "backups" / "20260715T120000Z"
    assert (backup_dir / "alembic_revision.txt").read_text(
        encoding="utf-8"
    ) == "0007_operator_control_api_v1"


def test_backup_fails_when_postgresql_query_fails(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)

    result = _run_script(
        HETZNER_DIR / "backup.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={"FAKE_PSQL_MODE": "fail"},
    )

    assert result.returncode != 0
    assert "psql failure" in result.stderr


def test_backup_fails_when_pg_dump_fails(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)

    result = _run_script(
        HETZNER_DIR / "backup.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={"FAKE_PGDUMP_MODE": "fail"},
    )

    assert result.returncode != 0
    assert "pg_dump failure" in result.stderr


def test_backup_waits_for_postgresql_readiness_before_pg_dump(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)

    result = _run_script(
        HETZNER_DIR / "backup.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={
            "FAKE_PG_ISREADY_MODE": "flaky",
            "FAKE_PG_ISREADY_STATE_FILE": str(tmp_path / "pg-isready-count"),
        },
    )

    assert result.returncode == 0, result.stderr
    operations = (tmp_path / "operations.log").read_text(encoding="utf-8").splitlines()
    assert operations.count("pg_isready") >= 3
    assert operations.index("pg_isready") < operations.index("pg_dump")


def test_backup_cleanup_trap_does_not_mask_early_failures(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)
    script = (
        "set -euo pipefail\n"
        "source ./deploy/hetzner/_common.sh\n"
        "tmp_dir=''\n"
        'trap \'[ -n "${tmp_dir}" ] && rm -rf "${tmp_dir}"\' EXIT\n'
        "false\n"
    )

    result = subprocess.run(
        ["bash", "-lc", script],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "PERSONAL_AI_ENV_FILE": str(env_file),
        },
        text=True,
        capture_output=True,
    )

    assert result.returncode != 0
    assert "tmp_dir: unbound variable" not in result.stderr


def test_backup_cleanup_is_safe_when_tar_fails_early(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)

    result = _run_script(
        HETZNER_DIR / "backup.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={"FAKE_TAR_MODE": "fail"},
    )

    assert result.returncode != 0
    assert "tar failure" in result.stderr
    assert "tmp_dir: unbound variable" not in result.stderr
    assert not list((tmp_path / "backups").glob(".tmp-*"))


def test_deploy_sequence_remains_backup_then_migration_then_services(tmp_path: Path) -> None:
    fake_bin = _build_fake_bin(tmp_path)
    env_file = _build_env_file(tmp_path)
    release_dir = tmp_path / "releases" / "1111111111111111111111111111111111111111"
    release_dir.mkdir(parents=True)

    result = _run_script(
        HETZNER_DIR / "deploy.sh",
        env_file=env_file,
        fake_bin=fake_bin,
        tmp_path=tmp_path,
        extra_env={"FAKE_ALEMBIC_STATE": "uninitialized"},
    )

    assert result.returncode == 0, result.stderr
    operations = (tmp_path / "operations.log").read_text(encoding="utf-8").splitlines()

    backup_index = operations.index("pg_dump")
    migration_index = operations.index("compose-run:migration")
    services_index = operations.index("compose-up:core-api maintenance-agent")

    assert backup_index < migration_index < services_index
