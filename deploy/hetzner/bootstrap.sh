#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/hetzner/_common.sh
. "${SCRIPT_DIR}/_common.sh"

[ "$(id -u)" -eq 0 ] || die "bootstrap.sh must run as root"

DEPLOY_USER="${DEPLOY_USER:-personalai}"
DEPLOY_GROUP="${DEPLOY_GROUP:-personalai}"
APP_RUNTIME_UID="${APP_RUNTIME_UID:-10001}"
APP_RUNTIME_GID="${APP_RUNTIME_GID:-10001}"
APP_RUNTIME_GROUP="${APP_RUNTIME_GROUP:-personalai-runtime}"
TS_LIST_FILE="/etc/apt/sources.list.d/tailscale.list"
DOCKER_LOGROTATE="/etc/logrotate.d/personal-ai-docker"

install_apt_packages() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    docker-buildx \
    git \
    gnupg \
    jq \
    logrotate \
    openssl \
    postgresql-client \
    python3 \
    rsync \
    tar \
    unattended-upgrades \
    docker.io \
    docker-compose-v2
}

ensure_deploy_user() {
  if ! id -u "${DEPLOY_USER}" >/dev/null 2>&1; then
    adduser --disabled-password --gecos "" "${DEPLOY_USER}"
  fi
  usermod -aG docker "${DEPLOY_USER}"
}

ensure_runtime_group() {
  if getent group "${APP_RUNTIME_GROUP}" >/dev/null 2>&1; then
    groupmod -o -g "${APP_RUNTIME_GID}" "${APP_RUNTIME_GROUP}"
  elif getent group "${APP_RUNTIME_GID}" >/dev/null 2>&1; then
    APP_RUNTIME_GROUP="$(getent group "${APP_RUNTIME_GID}" | cut -d: -f1)"
  else
    groupadd --system --gid "${APP_RUNTIME_GID}" "${APP_RUNTIME_GROUP}"
  fi
  usermod -aG "${APP_RUNTIME_GROUP}" "${DEPLOY_USER}"
}

ensure_application_directories() {
  install -d -m 0755 -o "${DEPLOY_USER}" -g "${DEPLOY_GROUP}" /opt/personal-ai
  install -d -m 0755 -o "${DEPLOY_USER}" -g "${DEPLOY_GROUP}" /opt/personal-ai/repository
  install -d -m 0755 -o "${DEPLOY_USER}" -g "${DEPLOY_GROUP}" /opt/personal-ai/releases
  install -d -m 0755 -o "${DEPLOY_USER}" -g "${DEPLOY_GROUP}" /srv/personal-ai
  install -d -m 2770 -o "${APP_RUNTIME_UID}" -g "${APP_RUNTIME_GID}" /srv/personal-ai/artifacts
  install -d -m 0750 -o "${DEPLOY_USER}" -g "${DEPLOY_GROUP}" /srv/personal-ai/backups
  install -d -m 0750 -o "${DEPLOY_USER}" -g "${DEPLOY_GROUP}" /srv/personal-ai/restore-rehearsals
  install -d -m 0750 -o root -g "${DEPLOY_GROUP}" /etc/personal-ai
}

ensure_secure_shell_defaults() {
  if [ -f /etc/ssh/sshd_config ]; then
    if grep -qE '^[#[:space:]]*PasswordAuthentication' /etc/ssh/sshd_config; then
      sed -i 's/^[#[:space:]]*PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
    else
      printf '\nPasswordAuthentication no\n' >> /etc/ssh/sshd_config
    fi
  fi
}

ensure_tailscale_repo() {
  if [ ! -f "${TS_LIST_FILE}" ]; then
    curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg \
      | tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
    curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/noble.tailscale-keyring.list \
      | tee "${TS_LIST_FILE}" >/dev/null
    apt-get update
  fi
  apt-get install -y --no-install-recommends tailscale
}

ensure_unattended_upgrades() {
  dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true
  systemctl enable --now unattended-upgrades.service
}

ensure_docker_logging_rotation() {
  cat > "${DOCKER_LOGROTATE}" <<'EOF'
/var/lib/docker/containers/*/*.log {
  rotate 7
  daily
  compress
  missingok
  copytruncate
}
EOF
}

install_backup_timer() {
  install -d -m 0755 /etc/systemd/system
  install -m 0644 "${SCRIPT_DIR}/systemd/personal-ai-backup.service" /etc/systemd/system/personal-ai-backup.service
  install -m 0644 "${SCRIPT_DIR}/systemd/personal-ai-backup.timer" /etc/systemd/system/personal-ai-backup.timer
  systemctl daemon-reload
}

main() {
  require_command apt-get
  require_command curl
  install_apt_packages
  ensure_deploy_user
  ensure_runtime_group
  ensure_application_directories
  ensure_secure_shell_defaults
  ensure_tailscale_repo
  ensure_unattended_upgrades
  ensure_docker_logging_rotation
  install_backup_timer
  systemctl enable --now docker.service

  log "Bootstrap completed."
  log "Next manual steps:"
  log "1. Verify SSH key login for ${DEPLOY_USER} and Tailscale connectivity before tightening public SSH."
  log "2. Create /etc/personal-ai/staging.env with restrictive permissions."
  log "3. Run tailscale up manually with a scoped auth key and tag."
  log "4. Configure tailscale serve with deploy/hetzner/tailscale-serve.sh."
}

main "$@"
