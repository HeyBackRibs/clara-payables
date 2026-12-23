#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

mode="--changed"
while (($#)); do
  case "$1" in
    --changed|--full) mode="$1" ;;
    *) echo "Usage: ./scripts/verify.sh [--changed | --full]" >&2; exit 2 ;;
  esac
  shift
done

# 1) Fast deterministic static invariants check (< 0.5s)
check_invariants() {
  local targets=()
  if [[ "$mode" == "--changed" ]] && git rev-parse --verify HEAD >/dev/null 2>&1; then
    while IFS= read -r -d '' f; do
      [[ -f "$f" ]] && targets+=("$f")
    done < <(
      git diff --no-renames --name-only -z HEAD --
      git ls-files -z --others --exclude-standard
    )
  else
    while IFS= read -r -d '' f; do
      targets+=("$f")
    done < <(git ls-files -z)
  fi

  local code_files=()
  for f in "${targets[@]:-}"; do
    [[ -z "$f" ]] && continue
    case "$f" in
      .omp/*|scripts/verify.sh|docs/*|.omp-sessions/*|data/*) continue ;;
      *.ts|*.tsx|*.js|*.jsx|*.py) code_files+=("$f") ;;
    esac
  done

  if ((${#code_files[@]} == 0)); then
    return 0
  fi

  local failed=0
  for f in "${code_files[@]}"; do
    if grep -nE 'parseFloat\s*\(|datetime\.(now|today)\s*\(\s*\)|\bassert\s+True\b|expect\s*\(\s*true\s*\)\s*\.toBe\s*\(\s*true\s*\)|toBeCloseTo\s*\(' "$f" >/tmp/clara-inv.out 2>/dev/null; then
      echo "FAIL invariants in $f:" >&2
      cat /tmp/clara-inv.out >&2
      failed=1
    fi
  done
  rm -f /tmp/clara-inv.out
  return "$failed"
}

check_invariants

# 2) Auto-detect and run fast project checks once code exists
ran=0

if [[ -f "package.json" ]]; then
  if [[ -f "tsconfig.json" ]] && command -v bun >/dev/null 2>&1 && [[ -d "node_modules" ]]; then
    bun x tsc --noEmit
    ran=1
  fi
  if grep -q '"test"' package.json; then
    if command -v bun >/dev/null 2>&1; then
      bun test
    else
      npm test --silent
    fi
    ran=1
  fi
fi

if [[ -f "pyproject.toml" || -d "tests" ]] && find . -maxdepth 3 -name 'test_*.py' -o -name '*_test.py' | grep -q .; then
  if command -v pytest >/dev/null 2>&1; then
    pytest -q
    ran=1
  elif [[ -x ".venv/bin/pytest" ]]; then
    .venv/bin/pytest -q
    ran=1
  fi
fi

if ((ran == 0)); then
  echo "PASS (invariants ok; no test suite configured yet)"
else
  echo "PASS ($mode)"
fi
