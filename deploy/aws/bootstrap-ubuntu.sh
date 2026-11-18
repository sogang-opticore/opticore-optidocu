#!/usr/bin/env bash
# Run on a fresh Ubuntu 24.04 amd64 EC2 host: sudo bash bootstrap-ubuntu.sh
# Official installation reference: https://docs.docker.com/engine/install/ubuntu/
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo on the EC2 host." >&2
  exit 1
fi
. /etc/os-release
if [[ "${ID}" != ubuntu || "${VERSION_ID}" != 24.04 || "$(dpkg --print-architecture)" != amd64 ]]; then
  echo "This bootstrap supports Ubuntu 24.04 amd64 only." >&2
  exit 1
fi

# AWS Ubuntu AMIs normally include one SSM Agent. Preserve its existing package
# type; do not install a second agent or create IAM credentials/permissions.
DEPLOY_SSM_SNAP=snap.amazon-ssm-agent.amazon-ssm-agent.service
if systemctl cat "${DEPLOY_SSM_SNAP}" >/dev/null 2>&1; then
  if systemctl cat amazon-ssm-agent.service >/dev/null 2>&1; then
    echo "Both Snap and deb SSM agents are installed. Review the host first." >&2
    exit 1
  fi
  systemctl enable --now "${DEPLOY_SSM_SNAP}"
  systemctl is-active --quiet "${DEPLOY_SSM_SNAP}"
elif systemctl cat amazon-ssm-agent.service >/dev/null 2>&1; then
  systemctl enable --now amazon-ssm-agent.service
  systemctl is-active --quiet amazon-ssm-agent.service
else
  echo "No preinstalled SSM Agent found. Select an AWS Ubuntu AMI with SSM Agent, or review the official Snap installation first." >&2
  exit 1
fi

# Do not remove another installation or its data automatically.
for package in docker.io docker-compose docker-compose-v2 docker-doc docker-buildx podman-docker containerd runc; do
  if dpkg-query -W -f='${Status}' "${package}" 2>/dev/null | grep -q '^install ok installed$'; then
    echo "Conflicting package installed: ${package}. Review the host before continuing." >&2
    exit 1
  fi
done

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl git openssl python3 python3-venv rsync
install -m 0755 -d /etc/apt/keyrings
curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
  https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
cat > /etc/apt/sources.list.d/docker.sources <<'DOCKER_APT'
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docker.asc
DOCKER_APT
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
systemctl is-active --quiet docker
docker version --format '{{.Server.Version}}'
docker compose version
install -d -m 0755 /opt/optidocu
install -d -m 0700 /etc/optidocu
echo "Docker is ready. No application, firewall rule, IAM role, or model has been created by this script."
