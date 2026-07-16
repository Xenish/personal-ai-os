import json
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HETZNER_DIR = REPO_ROOT / "deploy" / "hetzner"


def _render_compose_config() -> dict[str, object]:
    env_contents = "\n".join(
        [
            "PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env",
            "PERSONAL_AI_PROJECT_NAME=personal-ai-staging",
            "HOST_ARTIFACTS_DIR=/srv/personal-ai/artifacts",
            "CORE_API_IMAGE=personal-ai-os/core-api:test-sha",
            "MAINTENANCE_AGENT_IMAGE=personal-ai-os/maintenance-agent:test-sha",
            "MIGRATION_IMAGE=personal-ai-os/migration-job:test-sha",
            "POSTGRES_DB=personal_ai_os",
            "POSTGRES_USER=personal_ai_os",
            "POSTGRES_PASSWORD=replace-with-strong-db-password",
            "CORE_API_LOOPBACK_HOST=127.0.0.1",
            "CORE_API_LOOPBACK_PORT=8000",
        ]
    )
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        handle.write(env_contents)
        env_file = Path(handle.name)

    try:
        output = subprocess.run(
            [
                "docker",
                "compose",
                "--profile",
                "migration",
                "--env-file",
                str(env_file),
                "-f",
                str(HETZNER_DIR / "compose.yml"),
                "config",
                "--format",
                "json",
                "--no-env-resolution",
            ],
            check=True,
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        return json.loads(output.stdout)
    finally:
        env_file.unlink(missing_ok=True)


def test_hetzner_compose_topology_contract() -> None:
    config = _render_compose_config()
    services = config["services"]

    assert set(services) == {"postgres", "migration", "core-api", "maintenance-agent"}

    core_api = services["core-api"]
    assert core_api["ports"] == [
        {
            "mode": "ingress",
            "host_ip": "127.0.0.1",
            "target": 8000,
            "published": "8000",
            "protocol": "tcp",
        }
    ]

    assert "ports" not in services["postgres"]
    assert "ports" not in services["maintenance-agent"]
    assert services["migration"]["restart"] == "no"

    core_api_sources = {volume["source"] for volume in core_api["volumes"]}
    assert "/srv/personal-ai/artifacts" in core_api_sources

    postgres_volumes = services["postgres"]["volumes"]
    assert any(
        volume["type"] == "volume" and volume["source"] == "postgres_data"
        for volume in postgres_volumes
    )

    for service in services.values():
        assert service.get("privileged") is not True
        assert service.get("network_mode") != "host"
        for volume in service.get("volumes", []):
            assert volume.get("source") != "/var/run/docker.sock"
            assert volume.get("target") != "/var/run/docker.sock"

    assert services["core-api"]["read_only"] is True
    assert services["maintenance-agent"]["read_only"] is True
    assert services["migration"]["read_only"] is True

    logging_options = services["core-api"]["logging"]["options"]
    assert logging_options["max-size"] == "10m"
    assert logging_options["max-file"] == "3"


def test_hetzner_env_template_contains_only_placeholders() -> None:
    contents = (HETZNER_DIR / "env.example").read_text(encoding="utf-8")

    assert "TS_AUTHKEY" not in contents
    assert "ghp_" not in contents
    assert "docker.io/library" not in contents
    assert "tailnet-name.ts.net" in contents
    assert "replace-with-long-random-admin-token" in contents
    assert "replace-with-strong-db-password" in contents
    assert "ALLOWED_HOSTS=personal-ai-core.tailnet-name.ts.net,127.0.0.1,localhost" in contents


def test_deployment_scripts_enforce_sha_locking_and_safe_rollback() -> None:
    deploy_script = (HETZNER_DIR / "deploy.sh").read_text(encoding="utf-8")
    rollback_script = (HETZNER_DIR / "rollback.sh").read_text(encoding="utf-8")
    backup_script = (HETZNER_DIR / "backup.sh").read_text(encoding="utf-8")
    tailscale_script = (HETZNER_DIR / "tailscale-serve.sh").read_text(encoding="utf-8")

    assert "flock" in deploy_script
    assert "git_sha_for_ref" in deploy_script
    assert "core_api_image_for_sha" in deploy_script
    assert "latest" not in deploy_script
    assert "alembic downgrade" not in rollback_script
    assert "pg_dump" in backup_script
    assert "wait_for_postgres_ready" in backup_script
    assert 'mv "${tmp_dir}" "${final_dir}"' in backup_script
    assert "TS_AUTHKEY" not in tailscale_script
    assert "tailscale serve reset" in tailscale_script
    assert "tailscale serve --bg" in tailscale_script


def test_bootstrap_script_installs_runtime_prerequisites() -> None:
    bootstrap_script = (HETZNER_DIR / "bootstrap.sh").read_text(encoding="utf-8")

    assert "postgresql-client" in bootstrap_script
    assert "docker-buildx" in bootstrap_script
    assert "APP_RUNTIME_UID" in bootstrap_script
    assert "APP_RUNTIME_GID" in bootstrap_script
    assert 'usermod -aG "${APP_RUNTIME_GROUP}" "${DEPLOY_USER}"' in bootstrap_script
    assert (
        'install -d -m 2770 -o "${APP_RUNTIME_UID}" -g "${APP_RUNTIME_GID}" '
        "/srv/personal-ai/artifacts" in bootstrap_script
    )


def test_operator_smoke_and_sandbox_build_scripts_exist() -> None:
    smoke_script = (REPO_ROOT / "scripts" / "staging_smoke.sh").read_text(encoding="utf-8")
    sandbox_script = (REPO_ROOT / "scripts" / "build_python_sandbox_image.sh").read_text(
        encoding="utf-8"
    )
    dockerfile = (REPO_ROOT / "deploy" / "docker" / "Dockerfile").read_text(encoding="utf-8")

    assert "STAGING_ADMIN_API_TOKEN" in smoke_script
    assert "X-Admin-Token" in smoke_script
    assert "/api/v1/operator/workers/" in smoke_script
    assert "/api/v1/operator/artifacts/" in smoke_script
    assert "shasum -a 256" in smoke_script
    assert "docker buildx build" in sandbox_script
    assert "SANDBOX_IMAGE_REFERENCE=" in sandbox_script
    assert "docker image inspect --format '{{.Id}}'" in sandbox_script
    assert "FROM python:3.12-slim-bookworm AS python-safe-offline-sandbox" in dockerfile


def test_backup_timer_uses_daily_persistent_schedule() -> None:
    timer_contents = (HETZNER_DIR / "systemd" / "personal-ai-backup.timer").read_text(
        encoding="utf-8"
    )
    service_contents = (HETZNER_DIR / "systemd" / "personal-ai-backup.service").read_text(
        encoding="utf-8"
    )

    assert "OnCalendar=daily" in timer_contents
    assert "Persistent=true" in timer_contents
    assert "PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env" in service_contents
