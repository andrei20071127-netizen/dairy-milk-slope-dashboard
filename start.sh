#!/bin/sh
set -eu

cd "$(dirname "$0")"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"

if [ ! -x ".venv-2/bin/uvicorn" ]; then
  echo "找不到 .venv-2/bin/uvicorn；請先建立並安裝專案執行環境。" >&2
  exit 1
fi

if ! command -v lsof >/dev/null 2>&1; then
  echo "找不到 lsof，無法確認連接埠 $PORT 是否可用。" >&2
  exit 1
fi

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "連接埠 $PORT 已被使用；請先停止該服務後再執行本腳本。" >&2
  exit 1
fi

exec .venv-2/bin/uvicorn backend.main:app \
  --host "$HOST" \
  --port "$PORT" \
  --proxy-headers
