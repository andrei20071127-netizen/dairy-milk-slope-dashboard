#!/usr/bin/env bash
set -euo pipefail
exec uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-10000}" --proxy-headers
