#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p "$ROOT/.omp-sessions"
exec omp --config "$ROOT/.omp/live.yml" --thinking medium --session-dir "$ROOT/.omp-sessions" "$@"
