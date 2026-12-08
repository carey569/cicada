#!/usr/bin/env bash
# 本地端到端测试用的后端：重建测试库、迁移、设置密码，然后启动 worker 和 API。
# 全部模型角色用 fake（config/models.fake.yaml），不需要任何密钥。
# 由 frontend/playwright.config.ts 启动；也可以手动运行后在浏览器里试用。
set -euo pipefail
cd "$(dirname "$0")/.."

export CICADA_ENV=dev
export CICADA_DATABASE_URL="${CICADA_E2E_DATABASE_URL:-postgresql+asyncpg://cicada:cicada@localhost:55432/cicada_e2e}"
export CICADA_PUBLIC_ORIGIN="${CICADA_E2E_PUBLIC_ORIGIN:-http://localhost:5173}"
export CICADA_COOKIE_SECURE=false
export CICADA_VAPID_SUBJECT="mailto:e2e@example.invalid"
export CICADA_JWT_SECRET="e2e-only-secret-0123456789-abcdefghijklmnop"
export CICADA_MODELS_CONFIG="${CICADA_E2E_MODELS_CONFIG:-config/models.fake.yaml}"
export CICADA_LLM_STARTUP_CHECK=false
export CICADA_DATA_DIR="${CICADA_E2E_DATA_DIR:-/tmp/cicada-e2e-data}"
export CICADA_LOG_FORMAT=console
PASSWORD="${CICADA_E2E_PASSWORD:-e2e correct horse battery}"
PORT="${CICADA_E2E_API_PORT:-8000}"

rm -rf "$CICADA_DATA_DIR"
mkdir -p "$CICADA_DATA_DIR"
uv run python scripts/reset_database.py "$CICADA_DATABASE_URL"
uv run cicada migrate
printf '%s\n' "$PASSWORD" | uv run cicada set-password --stdin

uv run cicada worker &
WORKER_PID=$!
trap 'kill "$WORKER_PID" 2>/dev/null || true' EXIT INT TERM

uv run cicada serve --host 127.0.0.1 --port "$PORT"
