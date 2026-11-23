#!/usr/bin/env bash
# Local demo backend with the real model.
#
# The backend never reads .env on its own (docs/BACKEND.md). This script loads ./.env explicitly,
# fills local defaults under artifacts/demo (git-ignored), checks what the A pipeline needs, and starts
# the API on 127.0.0.1:8000 for `npm run dev` in apps/web. Values are never printed.
#
#   scripts/dev_local.sh            # check, then serve
#   scripts/dev_local.sh --check    # check only
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

# .env.example used to name the key LLM_API_KEY; the model client reads DEEPSEEK_API_KEY.
if [ -z "${DEEPSEEK_API_KEY:-}" ] && [ -n "${LLM_API_KEY:-}" ]; then
  export DEEPSEEK_API_KEY="$LLM_API_KEY"
  echo "note: using LLM_API_KEY as DEEPSEEK_API_KEY (rename it in .env to silence this)"
fi

export OPTIDOCU_STORAGE_ROOT="${OPTIDOCU_STORAGE_ROOT:-$PWD/artifacts/demo}"
export OPTIDOCU_A_DIRECTORY="${OPTIDOCU_A_DIRECTORY:-$OPTIDOCU_STORAGE_ROOT/directory.json}"
export OPTIDOCU_E5_DIR="${OPTIDOCU_E5_DIR:-$PWD/artifacts/models/multilingual-e5-small}"
export OPTIDOCU_API_TOKEN="${OPTIDOCU_API_TOKEN-web}"      # local demo only; set it empty in .env for no token
PYTHON="${PYTHON:-.venv/bin/python}"

problems=0
check() {      # check <label> <test...>
  local label=$1
  shift
  if "$@"; then echo "  ok      $label"; else echo "  missing $label"; problems=$((problems + 1)); fi
}
echo "A pipeline local setup (storage: $OPTIDOCU_STORAGE_ROOT)"
check "DEEPSEEK_API_KEY" test -n "${DEEPSEEK_API_KEY:-}"
check "organization file ($OPTIDOCU_A_DIRECTORY)" test -f "$OPTIDOCU_A_DIRECTORY"
check "E5 model ($OPTIDOCU_E5_DIR)" test -f "$OPTIDOCU_E5_DIR/model_quantized.onnx" -a -f "$OPTIDOCU_E5_DIR/tokenizer.json"
check "history index ($OPTIDOCU_STORAGE_ROOT/a-history.sqlite3)" test -f "$OPTIDOCU_STORAGE_ROOT/a-history.sqlite3"
if [ "$problems" -gt 0 ]; then
  cat <<EOF
Register the dataset history once (about 20 s) after the E5 model is in place:
  OPTIDOCU_STORAGE_ROOT="$OPTIDOCU_STORAGE_ROOT" OPTIDOCU_E5_DIR="$OPTIDOCU_E5_DIR" \\
    $PYTHON -m optidocu.a_pipeline register-history --company A --division 금속부품 --dataset-root datasets/automotive-rfq
EOF
  exit 1
fi
[ "${1:-}" = "--check" ] && exit 0
exec "$PYTHON" -m optidocu.backend serve
