#!/bin/bash
set -e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

cleanup() {
  echo "Stopping all processes..."
  jobs -p | xargs -r kill 2>/dev/null || true
  wait 2>/dev/null || true
}

trap cleanup EXIT INT TERM

mkdir -p logs

temporal server start-dev > logs/temporal.log 2>&1 &
sleep 2

uv run python -m backend.temporal_app.worker > logs/worker.log 2>&1 &

uv run uvicorn backend.main:app --reload > logs/api.log 2>&1 &

cd frontend
bun dev > ../logs/frontend.log 2>&1 &

wait
