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

# A failed Git command must not look like an empty change set.
manifest="$(mktemp "${TMPDIR:-/tmp}/clara-files.XXXXXX")"
trap 'rm -f "$manifest"' EXIT
check_invariants() {
  if [[ "$mode" == "--changed" ]]; then
    git diff --no-renames --name-only --diff-filter=d -z HEAD -- >"$manifest"
    git ls-files -z --others --exclude-standard >>"$manifest"
  else
    git ls-files -z >"$manifest"
  fi

  local code_files=() f
  while IFS= read -r -d '' f; do
    case "$f" in
      .omp/*|.dexter/*|scripts/*|docs/*|.omp-sessions/*|data/*|artifacts/*|*/node_modules/*|*/.venv/*|*/dist/*|*/build/*) continue ;;
      *.ts|*.tsx|*.js|*.jsx|*.py) code_files+=("$f") ;;
    esac
  done <"$manifest"
  ((${#code_files[@]})) || return 0

  local inv_regex='parseFloat[[:space:]]*\(|\bfloat[[:space:]]*\([^)]*(amount|valor|fine|multa|interest|juros|total|price|cent|boleto)|\.toFixed[[:space:]]*\(|\b(datetime\.(now|today|utcnow)|date\.today)[[:space:]]*\([[:space:]]*\)|\bnew[[:space:]]+Date[[:space:]]*\([[:space:]]*\)|\bassert[[:space:]]+True\b|expect[[:space:]]*\([[:space:]]*true[[:space:]]*\)[[:space:]]*\.toBe[[:space:]]*\([[:space:]]*true[[:space:]]*\)|toBeCloseTo[[:space:]]*\('
  if grep -nHE "$inv_regex" -- "${code_files[@]}" >&2; then
    echo "FAIL financial invariants" >&2
    return 1
  else
    # Only 1 means no matches; unreadable inputs are errors.
    [[ $? == 1 ]]
  fi
}

check_invariants
.venv/bin/ruff check payables tests
.venv/bin/ruff format --check payables tests
for file in payables/static/*.js; do node --check "$file"; done

export TZ=UTC CI=true
ran=0

run_js_checks() {
  local dir="$1"
  [[ -f "$dir/package.json" ]] || return 0
  if [[ -f "$dir/tsconfig.json" ]] && command -v bun >/dev/null 2>&1 && [[ -d "$dir/node_modules" || -d "node_modules" ]]; then
    (cd "$dir" && bun x tsc --noEmit)
    ran=1
  fi
  if grep -q '"test"' "$dir/package.json"; then
    if command -v bun >/dev/null 2>&1; then
      (cd "$dir" && bun test)
    else
      (cd "$dir" && npm test --silent)
    fi
    ran=1
  fi
}

run_py_checks() {
  local dir="$1"
  [[ -f "$dir/pyproject.toml" || -d "$dir/tests" ]] || return 0
  if find "$dir" -maxdepth 3 \( -path '*/.venv*' -o -path '*/node_modules*' \) -prune -o -type f \( -name 'test_*.py' -o -name '*_test.py' \) -print -quit | grep -q .; then
    if [[ -x "$dir/.venv/bin/pytest" ]]; then
      (cd "$dir" && .venv/bin/pytest -q)
      ran=1
    elif [[ -x ".venv/bin/pytest" ]]; then
      (cd "$dir" && "$OLDPWD/.venv/bin/pytest" -q)
      ran=1
    elif command -v pytest >/dev/null 2>&1; then
      (cd "$dir" && pytest -q)
      ran=1
    fi
  fi
}

# Only the application can satisfy this check, not an unrelated subproject.
if [[ "$mode" == "--changed" ]]; then
  PYTEST_ADDOPTS="${PYTEST_ADDOPTS:-} -m preflight" run_py_checks .
else
  # A later subproject must not overwrite the application JUnit report.
  PYTEST_ADDOPTS="${PYTEST_ADDOPTS:-} ${PAYABLES_PYTEST_ADDOPTS:-}" run_py_checks .
fi
if ((ran == 0)); then
  echo "FAIL: application tests unavailable; run uv sync --locked --python 3.12" >&2
  exit 1
fi

candidate_dirs=(".")
for sub in backend frontend web api app server client apps/* packages/*; do
  [[ -d "$sub" ]] && candidate_dirs+=("$sub")
done

for d in "${candidate_dirs[@]}"; do
  run_js_checks "$d"
  if [[ "$d" != "." ]]; then run_py_checks "$d"; fi
done

echo "PASS ($mode)"
