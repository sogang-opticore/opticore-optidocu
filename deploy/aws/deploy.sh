#!/usr/bin/env bash
# Deploy the reviewed source tree already present on the EC2 host.
# Secrets stay outside the repository; existing values are never regenerated.
set -euo pipefail
if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo on the EC2 host." >&2
  exit 1
fi
DEPLOY_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_ENV_FILE="${OPTIDOCU_DEPLOY_ENV_FILE:-/etc/optidocu/backend.env}"
export OPTIDOCU_DEPLOY_ENV_FILE="${DEPLOY_ENV_FILE}"
if [[ -L "${DEPLOY_ENV_FILE}" ]]; then
  echo "The deployment environment file must not be a symlink." >&2
  exit 1
fi
if [[ ! -e "${DEPLOY_ENV_FILE}" ]]; then
  install -d -m 0700 "$(dirname -- "${DEPLOY_ENV_FILE}")"
  python3 - "${DEPLOY_ENV_FILE}" <<'PY'
import os
from pathlib import Path
import secrets
import sys

target = Path(sys.argv[1])
descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(descriptor, "w") as stream:
    stream.write("OPTIDOCU_POSTGRES_PASSWORD=" + secrets.token_hex(32) + "\n")
    stream.write("OPTIDOCU_API_TOKEN=" + secrets.token_hex(32) + "\n")
PY
  echo "Created restricted deployment secrets file; values are not printed."
fi
if [[ "$(stat -c '%u:%a' "${DEPLOY_ENV_FILE}")" != 0:600 ]]; then
  echo "The deployment environment file must be owned by root with mode 600." >&2
  exit 1
fi

compose() { bash "${DEPLOY_SCRIPT_DIR}/compose.sh" "$@"; }
# Quiet validation does not print interpolated secrets.
compose config --quiet
compose build api worker
compose up -d --wait --wait-timeout 120 db
# Stop active application processes before applying a schema upgrade.
compose stop --timeout 60 worker api
compose run --rm --no-deps api python -m optidocu.backend migrate
compose up -d --wait --wait-timeout 180 api worker
compose exec -T api python /app/deploy/aws/smoke.py --run
compose ps
echo "Deployment verified on 127.0.0.1:8000. Use an approved SSH/SSM tunnel for access."
