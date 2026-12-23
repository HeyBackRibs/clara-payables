#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p "$ROOT/.omp-sessions"
exec omp --session-dir "$ROOT/.omp-sessions" "$@"
