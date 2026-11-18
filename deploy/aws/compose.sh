#!/usr/bin/env bash
# Stable project name keeps persistent volume names independent of release paths.
set -euo pipefail
DEPLOY_REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
DEPLOY_ENV_FILE="${OPTIDOCU_DEPLOY_ENV_FILE:-/etc/optidocu/backend.env}"
if [[ ! -f "${DEPLOY_ENV_FILE}" ]]; then
  echo "Missing deployment environment file: ${DEPLOY_ENV_FILE}. Run deploy.sh first." >&2
  exit 1
fi
exec docker compose --project-name optidocu \
  --project-directory "${DEPLOY_REPO_ROOT}" \
  --env-file "${DEPLOY_ENV_FILE}" \
  -f "${DEPLOY_REPO_ROOT}/compose.yaml" \
  -f "${DEPLOY_REPO_ROOT}/deploy/aws/compose.production.yaml" "$@"
